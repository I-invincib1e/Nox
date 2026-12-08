"""Async AI provider service supporting Google Gemini (multimodal/embeddings) and OpenAI-compatible APIs."""

from __future__ import annotations

import base64
import json
from dataclasses import dataclass
from typing import Any, Sequence

import httpx

from telebot.config import Settings


class AIError(RuntimeError):
    """Raised when an AI completion request fails or cannot be parsed."""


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
            return False, f"AI_API_KEY missing for provider {self._settings.ai_provider}"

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
            return True, f"{self._settings.ai_provider} ({self._settings.ai_model}) ready"
        except httpx.TimeoutException:
            return False, f"Timed out checking {self._settings.ai_provider}"
        except httpx.HTTPStatusError as exc:
            detail = _extract_error_detail(exc.response)
            return False, f"HTTP {exc.response.status_code}: {detail}"
        except httpx.HTTPError as exc:
            return False, f"Connection failed: {exc}"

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
    ) -> str:
        """Generate a completion from the configured provider."""
        if not self.is_configured:
            raise AIError(
                f"AI_API_KEY is not configured for provider {self._settings.ai_provider!r}."
            )

        sys_text = system_prompt if system_prompt is not None else self._settings.ai_system_prompt
        tokens = max_tokens or self._settings.ai_max_tokens
        temp = self._settings.ai_temperature if temperature is None else temperature

        if self._settings.ai_provider == "gemini":
            return await self._complete_gemini(
                prompt,
                system_prompt=sys_text,
                history=history,
                attachments=attachments,
                max_tokens=tokens,
                temperature=temp,
                json_mode=json_mode,
            )
        return await self._complete_openai(
            prompt,
            system_prompt=sys_text,
            history=history,
            attachments=attachments,
            max_tokens=tokens,
            temperature=temp,
            json_mode=json_mode,
        )

    async def complete_json(
        self,
        prompt: str,
        *,
        system_prompt: str | None = None,
        history: Sequence[ChatMessage] = (),
        attachments: Sequence[MediaAttachment] = (),
        max_tokens: int | None = None,
        temperature: float = 0.2,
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
        )
        cleaned = _strip_json_fences(raw)
        try:
            parsed = json.loads(cleaned)
        except json.JSONDecodeError as exc:
            raise AIError(f"Model returned invalid JSON: {exc}") from exc
        if not isinstance(parsed, dict):
            raise AIError("Expected JSON object from model.")
        return parsed

    async def embed(self, text: str, *, model: str = "text-embedding-004") -> list[float] | None:
        """Generate a dense embedding vector when supported, returning None on fallback."""
        cleaned = text.strip()
        if not cleaned or not self.is_configured:
            return None
        try:
            if self._settings.ai_provider == "gemini":
                url = f"{self._settings.ai_base_url}/models/{model}:embedContent"
                headers = {
                    "Content-Type": "application/json",
                    "x-goog-api-key": self._settings.ai_api_key,
                }
                payload = {"content": {"parts": [{"text": cleaned[:8000]}]}}
                data = await self._post_json(url, headers=headers, payload=payload)
                values = data.get("embedding", {}).get("values")  # type: ignore[union-attr]
                return [float(v) for v in values] if isinstance(values, list) else None
        except Exception:
            return None
        return None

    async def _complete_openai(
        self,
        prompt: str,
        *,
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
            "model": self._settings.ai_model,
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
            f"{self._settings.ai_model}:generateContent"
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
                f"AI request timed out after {self._settings.ai_timeout_seconds:g}s."
            ) from exc
        except httpx.HTTPStatusError as exc:
            detail = _extract_error_detail(exc.response)
            raise AIError(
                f"AI API error (HTTP {exc.response.status_code}): {detail}"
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
