"""Tests for AIService HTTP adapters (OpenAI-compatible, Ollama, and Gemini)."""

from __future__ import annotations

import json

import httpx
import pytest

from telebot.config import Settings
from telebot.services.ai import AIError, AIService, ChatMessage


async def test_openai_compatible_completion() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["auth"] = request.headers.get("Authorization")
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={"choices": [{"message": {"content": "Hello from OpenAI"}}]},
        )

    settings = Settings(
        api_id=1,
        api_hash="hash",
        ai_provider="openai",
        ai_api_key="sk-test",
        ai_model="gpt-4o-mini",
    )
    ai = AIService(settings, transport=httpx.MockTransport(handler))
    try:
        result = await ai.complete(
            "Say hi",
            system_prompt="Be concise",
            history=[ChatMessage(role="user", content="Previous")],
        )
        assert result == "Hello from OpenAI"
        assert captured["url"] == "https://api.openai.com/v1/chat/completions"
        assert captured["auth"] == "Bearer sk-test"
        body = captured["body"]
        assert body["messages"][0] == {"role": "system", "content": "Be concise"}
        assert body["messages"][1] == {"role": "user", "content": "Previous"}
        assert body["messages"][2] == {"role": "user", "content": "Say hi"}
    finally:
        await ai.close()


async def test_gemini_completion() -> None:
    captured: dict[str, object] = {}

    def handler(request: httpx.Request) -> httpx.Response:
        captured["url"] = str(request.url)
        captured["key"] = request.headers.get("x-goog-api-key")
        captured["body"] = json.loads(request.content.decode())
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Hello Gemini"}]}}]},
        )

    settings = Settings(
        api_id=1,
        api_hash="hash",
        ai_provider="gemini",
        ai_api_key="gem-key",
        ai_base_url="https://generativelanguage.googleapis.com/v1beta",
        ai_model="gemini-2.5-flash",
    )
    ai = AIService(settings, transport=httpx.MockTransport(handler))
    try:
        result = await ai.complete(
            "Summarize",
            history=[ChatMessage(role="assistant", content="Earlier reply")],
        )
        assert result == "Hello Gemini"
        assert captured["key"] == "gem-key"
        assert str(captured["url"]).endswith("/models/gemini-2.5-flash:generateContent")
        body = captured["body"]
        assert body["contents"][0]["role"] == "model"
    finally:
        await ai.close()


async def test_ollama_allowed_without_api_key_and_errors_mapped() -> None:
    def err_handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "Invalid key"}})

    no_key_openai = Settings(api_id=1, api_hash="hash", ai_provider="openai", ai_api_key="")
    ai_missing = AIService(no_key_openai)
    assert ai_missing.is_configured is False
    with pytest.raises(AIError, match="AI_API_KEY"):
        await ai_missing.complete("hi")
    await ai_missing.close()

    ollama_cfg = Settings(
        api_id=1,
        api_hash="hash",
        ai_provider="ollama",
        ai_base_url="http://localhost:11434/v1",
        ai_model="llama3.2",
    )
    ai_ollama = AIService(ollama_cfg, transport=httpx.MockTransport(err_handler))
    assert ai_ollama.is_configured is True
    with pytest.raises(AIError, match="HTTP 401"):
        await ai_ollama.complete("hi")
    await ai_ollama.close()

