"""Async AI provider service supporting Google Gemini (multimodal/embeddings) and OpenAI-compatible APIs."""

from __future__ import annotations

import base64
import json
import logging
import time
from collections.abc import Callable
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


@dataclass(frozen=True, slots=True)
class AIUsageRecord:
    """Per-call token, latency, fallback, and estimated cost telemetry."""

    provider: str
    operation: str
    requested_model: str
    model_used: str
    fallback_used: bool
    prompt_tokens: int
    completion_tokens: int
    thought_tokens: int
    total_tokens: int
    estimated_cost_usd: float | None
    latency_ms: float
    scope: str = ""
    chat_id: int | None = None
    success: bool = True
    error: str = ""


# Reference public list rates (USD per 1M input / output tokens).
# Preview/experimental or unrecognised models intentionally return None instead
# of guessing unverified pricing.
_MODEL_PRICING_PER_1M: tuple[tuple[str, tuple[float, float]], ...] = (
    ("gemini-3.5-flash-lite", (0.10, 0.40)),
    ("gemini-3.1-flash-lite", (0.10, 0.40)),
    ("gemini-2.5-flash-lite", (0.10, 0.40)),
    ("gemini-flash-lite-latest", (0.10, 0.40)),
    ("gemini-3.8-flash", (0.30, 2.50)),
    ("gemini-3.7-flash", (0.30, 2.50)),
    ("gemini-3.6-flash", (0.30, 2.50)),
    ("gemini-3.5-flash", (0.30, 2.50)),
    ("gemini-3-flash-preview", (0.30, 2.50)),
    ("gemini-2.5-flash", (0.30, 2.50)),
    ("gemini-flash-latest", (0.30, 2.50)),
    ("gemini-3.1-pro-preview", (1.25, 10.00)),
    ("gemini-2.5-pro", (1.25, 10.00)),
    ("gemini-pro-latest", (1.25, 10.00)),
    ("gemini-embedding-001", (0.15, 0.00)),
    ("gpt-4o-mini", (0.15, 0.60)),
    ("gpt-4o", (2.50, 10.00)),
    ("gpt-4.1-mini", (0.40, 1.60)),
    ("gpt-4.1-nano", (0.10, 0.40)),
    ("gpt-4.1", (2.00, 8.00)),
)


def estimate_cost_usd(
    provider: str,
    model: str,
    prompt_tokens: int,
    completion_tokens: int,
    thought_tokens: int = 0,
) -> float | None:
    """Estimate call cost in USD from reference public pricing, or None if unknown."""
    if provider == "ollama":
        return 0.0
    lowered = model.strip().lower()
    if not lowered:
        return None
    for prefix, (in_rate, out_rate) in _MODEL_PRICING_PER_1M:
        if lowered == prefix or lowered.startswith(prefix + "-"):
            billed_output = max(0, completion_tokens) + max(0, thought_tokens)
            cost = (max(0, prompt_tokens) * in_rate + billed_output * out_rate) / 1_000_000.0
            return round(cost, 8)
    return None


def _safe_nonneg_int(value: Any) -> int:
    try:
        return max(0, int(value or 0))
    except (TypeError, ValueError):
        return 0


def _extract_gemini_usage(data: dict[str, Any]) -> tuple[int, int, int, int]:
    meta = data.get("usageMetadata")
    if not isinstance(meta, dict):
        return 0, 0, 0, 0
    prompt_t = _safe_nonneg_int(meta.get("promptTokenCount"))
    comp_t = _safe_nonneg_int(meta.get("candidatesTokenCount"))
    thought_t = _safe_nonneg_int(meta.get("thoughtsTokenCount"))
    total_t = _safe_nonneg_int(meta.get("totalTokenCount")) or (prompt_t + comp_t + thought_t)
    return prompt_t, comp_t, thought_t, total_t


def _extract_openai_usage(data: dict[str, Any]) -> tuple[int, int, int, int]:
    usage = data.get("usage")
    if not isinstance(usage, dict):
        return 0, 0, 0, 0
    prompt_t = _safe_nonneg_int(usage.get("prompt_tokens"))
    comp_t = _safe_nonneg_int(usage.get("completion_tokens"))
    details = usage.get("completion_tokens_details")
    thought_t = (
        _safe_nonneg_int(details.get("reasoning_tokens"))
        if isinstance(details, dict)
        else 0
    )
    total_t = _safe_nonneg_int(usage.get("total_tokens")) or (prompt_t + comp_t)
    return prompt_t, comp_t, thought_t, total_t


class AIService:
    """Provider-agnostic async LLM client built on httpx."""

    def __init__(
        self,
        settings: Settings,
        *,
        client: httpx.AsyncClient | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        usage_callback: Callable[[AIUsageRecord], None] | None = None,
    ) -> None:
        self._settings = settings
        self._owns_client = client is None
        self._client = client or httpx.AsyncClient(
            timeout=settings.ai_timeout_seconds,
            transport=transport,
        )
        self._usage_callback = usage_callback
        self._last_usage: AIUsageRecord | None = None

    @property
    def last_usage(self) -> AIUsageRecord | None:
        """Return telemetry for the most recently completed AI request."""
        return self._last_usage

    def set_usage_callback(self, callback: Callable[[AIUsageRecord], None] | None) -> None:
        """Register or clear a synchronous callback invoked after each AI API attempt."""
        self._usage_callback = callback

    def _emit_usage(self, record: AIUsageRecord) -> None:
        self._last_usage = record
        if self._usage_callback is not None:
            try:
                self._usage_callback(record)
            except Exception as exc:
                logger.debug("Usage callback failed: %s", exc)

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
        scope: str = "",
        chat_id: int | None = None,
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

        operation = "json" if json_mode else "completion"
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
                    result, usage_counts = await self._complete_gemini(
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
                    result, usage_counts = await self._complete_openai(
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
                prompt_t, comp_t, thought_t, total_t = usage_counts
                cost_usd = (
                    estimate_cost_usd(
                        self._settings.ai_provider,
                        candidate,
                        prompt_t,
                        comp_t,
                        thought_t,
                    )
                    if total_t > 0
                    else None
                )
                usage_rec = AIUsageRecord(
                    provider=self._settings.ai_provider,
                    operation=operation,
                    requested_model=primary,
                    model_used=candidate,
                    fallback_used=idx > 0,
                    prompt_tokens=prompt_t,
                    completion_tokens=comp_t,
                    thought_tokens=thought_t,
                    total_tokens=total_t,
                    estimated_cost_usd=cost_usd,
                    latency_ms=elapsed_ms,
                    scope=scope,
                    chat_id=chat_id,
                    success=True,
                )
                self._emit_usage(usage_rec)
                cost_str = f"${cost_usd:.6f}" if cost_usd is not None else "n/a"
                logger.info(
                    "AI completion ok | provider=%s | model=%s | fallback=%s | tokens=%d (in=%d, out=%d, think=%d) | cost=%s | elapsed=%.0fms",
                    self._settings.ai_provider,
                    candidate,
                    idx > 0,
                    total_t,
                    prompt_t,
                    comp_t,
                    thought_t,
                    cost_str,
                    elapsed_ms,
                )
                return result
            except AIError as exc:
                last_err = exc
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                is_terminal = not exc.retryable or idx == len(candidates) - 1
                if is_terminal:
                    self._emit_usage(
                        AIUsageRecord(
                            provider=self._settings.ai_provider,
                            operation=operation,
                            requested_model=primary,
                            model_used=candidate,
                            fallback_used=idx > 0,
                            prompt_tokens=0,
                            completion_tokens=0,
                            thought_tokens=0,
                            total_tokens=0,
                            estimated_cost_usd=None,
                            latency_ms=elapsed_ms,
                            scope=scope,
                            chat_id=chat_id,
                            success=False,
                            error=str(exc)[:240],
                        )
                    )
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
        scope: str = "",
        chat_id: int | None = None,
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
            scope=scope,
            chat_id=chat_id,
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

    async def embed(
        self,
        text: str,
        *,
        model: str | None = None,
        scope: str = "memory_embed",
        chat_id: int | None = None,
    ) -> list[float] | None:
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
                elapsed_ms = (time.perf_counter() - t0) * 1000.0
                prompt_t, comp_t, thought_t, total_t = _extract_gemini_usage(data)
                cost_usd = (
                    estimate_cost_usd("gemini", embed_model, prompt_t, comp_t, thought_t)
                    if total_t > 0
                    else None
                )
                self._emit_usage(
                    AIUsageRecord(
                        provider=self._settings.ai_provider,
                        operation="embedding",
                        requested_model=embed_model,
                        model_used=embed_model,
                        fallback_used=False,
                        prompt_tokens=prompt_t,
                        completion_tokens=comp_t,
                        thought_tokens=thought_t,
                        total_tokens=total_t,
                        estimated_cost_usd=cost_usd,
                        latency_ms=elapsed_ms,
                        scope=scope,
                        chat_id=chat_id,
                        success=True,
                    )
                )
                values = data.get("embedding", {}).get("values")  # type: ignore[union-attr]
                dims = len(values) if isinstance(values, list) else 0
                logger.debug(
                    "AI embed ok | model=%s | chars=%d | dims=%d | elapsed=%.0fms",
                    embed_model,
                    len(cleaned),
                    dims,
                    elapsed_ms,
                )
                return [float(v) for v in values] if isinstance(values, list) else None
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self._emit_usage(
                AIUsageRecord(
                    provider=self._settings.ai_provider,
                    operation="embedding",
                    requested_model=embed_model,
                    model_used=embed_model,
                    fallback_used=False,
                    prompt_tokens=0,
                    completion_tokens=0,
                    thought_tokens=0,
                    total_tokens=0,
                    estimated_cost_usd=None,
                    latency_ms=elapsed_ms,
                    scope=scope,
                    chat_id=chat_id,
                    success=False,
                    error=str(exc)[:240],
                )
            )
            logger.warning(
                "AI embed fallback to lexical | model=%s | elapsed=%.0fms | err=%s",
                embed_model,
                elapsed_ms,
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
    ) -> tuple[str, tuple[int, int, int, int]]:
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
        return text.strip(), _extract_openai_usage(data)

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
    ) -> tuple[str, tuple[int, int, int, int]]:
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
        return text.strip(), _extract_gemini_usage(data)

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
