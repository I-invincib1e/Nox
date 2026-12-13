"""Async AI provider service supporting Google Gemini (multimodal/embeddings) and OpenAI-compatible APIs."""

from __future__ import annotations

import base64
import json
import logging
import time
from dataclasses import dataclass
from typing import Any, Sequence

import httpx

from telebot.config import GEMINI_CURATED_MODELS, Settings, resolve_model_name

logger = logging.getLogger(__name__)
_RETRYABLE_STATUS_CODES = frozenset({404, 429, 500, 502, 503, 504})


class AIError(RuntimeError):
    """Raised when an AI completion request fails or cannot be parsed."""

    def __init__(
        self,
        message: str,
        *,
        status_code: int | None = None,
        retryable: bool = False,
    ) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.retryable = retryable


@dataclass(frozen=True, slots=True)
class ChatMessage:
    """Single message turn in an AI conversation."""

    role: str
    content: str


@dataclass(frozen=True, slots=True)
class MediaAttachment:
    """Binary attachment (image, PDF, audio, or document) passed to multimodal models."""

    mime_type: str
    data: bytes
    filename: str = ""


class AIService:
    """Provider-agnostic async LLM client built on httpx."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        self._settings = settings
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=settings.ai_timeout_seconds,
            transport=transport,
        )

    @property
    def settings(self) -> Settings:
        return self._settings

    def update_settings(self, settings: Settings) -> None:
        """Hot-reload AI configuration without tearing down the HTTP pool."""
        self._settings = settings
        self._client.timeout = httpx.Timeout(settings.ai_timeout_seconds)

    @property
    def is_configured(self) -> bool:
        """Return True if the active AI provider has required credentials or uses a local endpoint."""
        if self._settings.ai_api_key:
            return True
        if self._settings.ai_provider == "ollama":
            return True
        return (
            self._settings.ai_provider == "openai"
            and "api.openai.com" not in self._settings.ai_base_url
        )

    async def close(self) -> None:
        """Close the owned HTTP client."""
        if self._owns_client:
            await self._client.aclose()

    async def health_check(self) -> tuple[bool, str]:
        """Verify provider configuration and reachability without exposing credentials."""
        if not self.is_configured:
            detail = f"AI_API_KEY missing for provider {self._settings.ai_provider}"
            logger.warning("AI health check failed | %s", detail)
            return False, detail

        t0 = time.perf_counter()
        try:
            if self._settings.ai_provider == "gemini":
                url = f"{self._settings.ai_base_url}/models/{self._settings.ai_model}"
                resp = await self._client.get(
                    url,
                    headers={"x-goog-api-key": self._settings.ai_api_key},
                )
            else:
                headers = {}
                if self._settings.ai_api_key:
                    headers["Authorization"] = f"Bearer {self._settings.ai_api_key}"
                resp = await self._client.get(f"{self._settings.ai_base_url}/models", headers=headers)
            resp.raise_for_status()
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            detail = f"{self._settings.ai_provider} ({self._settings.ai_model}) ready"
            logger.info("AI health check ok | %s | elapsed=%.0fms", detail, elapsed_ms)
            return True, detail
        except httpx.TimeoutException:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            detail = f"Timed out checking {self._settings.ai_provider}"
            logger.warning("AI health check timeout | %s | elapsed=%.0fms", detail, elapsed_ms)
            return False, detail
        except httpx.HTTPStatusError as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            detail = _extract_error_detail(exc.response)
            msg = f"HTTP {exc.response.status_code}: {detail}"
            logger.warning("AI health check HTTP error | %s | elapsed=%.0fms", msg, elapsed_ms)
            return False, msg
        except httpx.HTTPError as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            msg = f"Connection failed: {exc}"
            logger.warning("AI health check connection error | %s | elapsed=%.0fms", msg, elapsed_ms)
            return False, msg

    async def list_models(self) -> tuple[list[str], bool]:
        """List available generation models from live API, falling back to curated catalog."""
        if not self.is_configured:
            if self._settings.ai_provider == "gemini":
                return list(GEMINI_CURATED_MODELS), False
            return [self._settings.ai_model], False

        t0 = time.perf_counter()
        try:
            if self._settings.ai_provider == "gemini":
                resp = await self._client.get(
                    f"{self._settings.ai_base_url}/models",
                    headers={"x-goog-api-key": self._settings.ai_api_key},
                    params={"pageSize": 100},
                )
                resp.raise_for_status()
                models: list[str] = []
                for entry in resp.json().get("models", []):
                    methods = entry.get("supportedGenerationMethods", [])
                    if "generateContent" in methods:
                        name = str(entry.get("name", "")).removeprefix("models/")
                        if name:
                            models.append(name)
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                logger.info(
                    "Listed AI models | provider=gemini | source=%s | count=%d | elapsed=%.0fms",
                    "live" if models else "curated",
                    len(models) if models else len(GEMINI_CURATED_MODELS),
                    elapsed_ms,
                )
                return (models or list(GEMINI_CURATED_MODELS)), bool(models)

            headers = {}
            if self._settings.ai_api_key:
                headers["Authorization"] = f"Bearer {self._settings.ai_api_key}"
            resp = await self._client.get(f"{self._settings.ai_base_url}/models", headers=headers)
            resp.raise_for_status()
            models = [
                str(entry.get("id"))
                for entry in resp.json().get("data", [])
                if isinstance(entry, dict) and entry.get("id")
            ]
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            logger.info(
                "Listed AI models | provider=%s | source=%s | count=%d | elapsed=%.0fms",
                self._settings.ai_provider,
                "live" if models else "default",
                len(models) if models else 1,
                elapsed_ms,
            )
            return (models or [self._settings.ai_model]), bool(models)
        except Exception as exc:
            logger.debug("Falling back to curated model list: %s", exc)
            if self._settings.ai_provider == "gemini":
                return list(GEMINI_CURATED_MODELS), False
            return [self._settings.ai_model], False

    async def complete(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        history: Sequence[ChatMessage] = (),
        attachments: Sequence[MediaAttachment] = (),
        max_tokens: int | None = None,
        temperature: float | None = None,
        json_mode: bool = False,
        model: str | None = None,
    ) -> str:
        """Generate a completion using primary model with automatic fallback on transient errors."""
        if not self.is_configured:
            raise AIError(
                f"AI_API_KEY is not configured for provider {self._settings.ai_provider!r}."
            )

        sys_text = system_prompt if system_prompt is not None else self._settings.ai_system_prompt
        tokens = max_tokens or self._settings.ai_max_tokens
        temp = self._settings.ai_temperature if temperature is None else temperature

        primary = (
            resolve_model_name(model, self._settings.ai_provider)
            if model
            else self._settings.ai_model
        )
        candidates = [primary]
        if not model:
            for fb in self._settings.ai_fallback_models:
                if fb and fb not in candidates:
                    candidates.append(fb)

        last_err: AIError | None = None
        for idx, candidate in enumerate(candidates):
            t0 = time.perf_counter()
            logger.debug(
                "AI completion start | provider=%s | model=%s | prompt_chars=%d | history=%d | attachments=%d | json=%s",
                self._settings.ai_provider,
                candidate,
                len(prompt),
                len(history),
                len(attachments),
                json_mode,
            )
            try:
                if self._settings.ai_provider == "gemini":
                    result = await self._complete_gemini(
                        prompt,
                        model=candidate,
                        system_prompt=sys_text,
                        history=history,
                        attachments=attachments,
                        max_tokens=tokens,
                        temperature=temp,
                        json_mode=json_mode,
                    )
                else:
                    result = await self._complete_openai(
                        prompt,
                        model=candidate,
                        system_prompt=sys_text,
                        history=history,
                        attachments=attachments,
                        max_tokens=tokens,
                        temperature=temp,
                        json_mode=json_mode,
                    )
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                logger.info(
                    "AI completion ok | provider=%s | model=%s | chars_in=%d | chars_out=%d | json=%s | elapsed=%.0fms",
                    self._settings.ai_provider,
                    candidate,
                    len(prompt),
                    len(result),
                    json_mode,
                    elapsed_ms,
                )
                return result
            except AIError as exc:
                last_err = exc
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                if not exc.retryable or idx == len(candidates) - 1:
                    logger.error(
                        "AI completion failed | provider=%s | model=%s | status=%s | retryable=%s | elapsed=%.0fms | err=%s",
                        self._settings.ai_provider,
                        candidate,
                        exc.status_code,
                        exc.retryable,
                        elapsed_ms,
                        exc,
                    )
                    raise
                logger.warning(
                    "Model %s failed (%s, %.0fms); falling back to %s.",
                    candidate,
                    exc,
                    elapsed_ms,
                    candidates[idx + 1],
                )
        assert last_err is not None
        raise last_err

    async def complete_json(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        history: Sequence[ChatMessage] = (),
        attachments: Sequence[MediaAttachment] = (),
        max_tokens: int | None = None,
        temperature: float = 0.2,
        model: str | None = None,
    ) -> dict[str, Any]:
        """Generate and parse a JSON object response from the configured model."""
        raw = await self.complete(
            prompt,
            system_prompt=system_prompt,
            history=history,
            attachments=attachments,
            max_tokens=max_tokens,
            temperature=temperature,
            json_mode=True,
            model=model,
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            logger.warning("AI JSON parse failed | chars=%d | err=%s", len(raw), exc)
            raise AIError(f"Model returned invalid JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            logger.warning("AI JSON response was %s instead of object.", type(parsed).__name__)
            raise AIError("Expected JSON object from model.")
        return parsed

    async def embed(self, text: str, *, model: str | None = None) -> list[float] | None:
        """Generate a dense embedding vector when supported, returning None on fallback."""
        cleaned = text.strip()
        if not cleaned or not self.is_configured:
            return None
        embed_model = model or self._settings.ai_embedding_model
        t0 = time.perf_counter()
        try:
            if self._settings.ai_provider == "gemini":
                url = f"{self._settings.ai_base_url}/models/{embed_model}:embedContent"
                headers = {
                    "Content-Type": "application/json",
                    "x-goog-api-key": self._settings.ai_api_key,
                }
                payload = {"content": {"parts": [{"text": cleaned[:8000]}]}}
                data = await self._post_json(url, headers=headers, payload=payload)
                values = data.get("embedding", {}).get("values")  # type: ignore[union-attr]
                dims = len(values) if isinstance(values, list) else 0
                logger.debug(
                    "AI embed ok | model=%s | chars=%d | dims=%d | elapsed=%.0fms",
                    embed_model,
                    len(cleaned),
                    dims,
                    (time.perf_counter() - t0) * 1000.0,
                )
                return [float(v) for v in values] if isinstance(values, list) else None
        except Exception as exc:
            logger.warning(
                "AI embed fallback to lexical | model=%s | elapsed=%.0fms | err=%s",
                embed_model,
                (time.perf_counter() - t0) * 1000.0,
                exc,
            )
            return None
        return None

    async def _complete_openai(
        self,
        prompt: str,
        *,
        model: str,
        system_prompt: str,
        history: Sequence[ChatMessage],
        attachments: Sequence[MediaAttachment],
        max_tokens: int,
        temperature: float,
        json_mode: bool,
    ) -> str:
        messages: list[dict[str, Any]] = []
        if system_prompt:
            messages.append({"role": "system", "content": system_prompt})
        for turn in history:
            messages.append({"role": turn.role, "content": turn.content})

        image_attachments = [a for a in attachments if a.mime_type.startswith("image/")]
        if image_attachments:
            content_parts: list[dict[str, Any]] = [{"type": "text", "text": prompt}]
            for att in image_attachments:
                b64 = base64.b64encode(att.data).decode("ascii")
                content_parts.append(
                    {"type": "image_url", "image_url": {"url": f"data:{att.mime_type};base64,{b64}"}}
                )
            messages.append({"role": "user", "content": content_parts})
        else:
            messages.append({"role": "user", "content": prompt})

        headers = {"Content-Type": "application/json"}
        if self._settings.ai_api_key:
            headers["Authorization"] = f"Bearer {self._settings.ai_api_key}"

        url = f"{self._settings.ai_base_url}/chat/completions"
        payload: dict[str, Any] = {
            "model": model,
            "messages": messages,
            "max_tokens": max_tokens,
            "temperature": temperature,
        }
        if json_mode:
            payload["response_format"] = {"type": "json_object"}

        data = await self._post_json(url, headers=headers, payload=payload)

        try:
            choices = data["choices"]
            text = choices[0]["message"]["content"]  # type: ignore[index]
        except (KeyError, IndexError, TypeError) as exc:
            raise AIError("Unexpected OpenAI-compatible response format.") from exc

        if not isinstance(text, str) or not text.strip():
            raise AIError("AI returned an empty response.")
        return text.strip()

    async def _complete_gemini(
        self,
        prompt: str,
        *,
        model: str,
        system_prompt: str,
        history: Sequence[ChatMessage],
        attachments: Sequence[MediaAttachment],
        max_tokens: int,
        temperature: float,
        json_mode: bool,
    ) -> str:
        contents: list[dict[str, object]] = []
        for turn in history:
            role = "model" if turn.role == "assistant" else "user"
            contents.append({"role": role, "parts": [{"text": turn.content}]})

        user_parts: list[dict[str, Any]] = [{"text": prompt}]
        for att in attachments:
            user_parts.append(
                {
                    "inlineData": {
                        "mimeType": att.mime_type,
                        "data": base64.b64encode(att.data).decode("ascii"),
                    }
                }
            )
        contents.append({"role": "user", "parts": user_parts})

        gen_config: dict[str, Any] = {
            "maxOutputTokens": max_tokens,
            "temperature": temperature,
        }
        if json_mode:
            gen_config["responseMimeType"] = "application/json"

        payload: dict[str, object] = {
            "contents": contents,
            "generationConfig": gen_config,
        }
        if system_prompt:
            payload["systemInstruction"] = {"parts": [{"text": system_prompt}]}

        url = (
            f"{self._settings.ai_base_url}/models/"
            f"{model}:generateContent"
        )
        headers = {
            "Content-Type": "application/json",
            "x-goog-api-key": self._settings.ai_api_key,
        }
        data = await self._post_json(url, headers=headers, payload=payload)

        try:
            parts = data["candidates"][0]["content"]["parts"]  # type: ignore[index]
            text = "".join(
                part.get("text", "") for part in parts if isinstance(part, dict)
            )
        except (KeyError, IndexError, TypeError) as exc:
            raise AIError("Unexpected Gemini response format.") from exc

        if not text.strip():
            raise AIError("Gemini returned an empty response.")
        return text.strip()

    async def _post_json(
        self,
        url: str,
        *,
        headers: dict[str, str],
        payload: dict[str, object],
    ) -> dict[str, object]:
        try:
            response = await self._client.post(url, headers=headers, json=payload)
            response.raise_for_status()
            data = response.json()
        except httpx.TimeoutException as exc:
            raise AIError(
                f"AI request timed out after {self._settings.ai_timeout_seconds:g}s.",
                retryable=True,
            ) from exc
        except httpx.HTTPStatusError as exc:
            detail = _extract_error_detail(exc.response)
            code = exc.response.status_code
            raise AIError(
                f"AI API error (HTTP {code}): {detail}",
                status_code=code,
                retryable=code in _RETRYABLE_STATUS_CODES,
            ) from exc
        except httpx.HTTPError as exc:
            raise AIError(f"AI connection error: {exc}") from exc
        except ValueError as exc:
            raise AIError("AI API returned invalid JSON.") from exc

        if not isinstance(data, dict):
            raise AIError("AI API returned a non-object JSON payload.")
        return data


def _strip_json_fences(raw: str) -> str:
    text = raw.strip()
    if text.startswith("```"):
        lines = text.splitlines()
        if lines and lines[0].startswith("```"):
            lines = lines[1:]
        if lines and lines[-1].strip() == "```":
            lines = lines[:-1]
        text = "\n".join(lines).strip()
    return text


def _extract_error_detail(response: httpx.Response) -> str:
    try:
        body = response.json()
        if isinstance(body, dict) and isinstance(body.get("error"), dict):
            msg = body["error"].get("message")
            if isinstance(msg, str) and msg.strip():
                return msg.strip()[:240]
    except ValueError:
        pass
    text = response.text.strip()
    return text[:240] if text else "request failed"
