"""Tests for AIService HTTP adapters (OpenAI-compatible, Ollama, and Gemini)."""

from __future__ import annotations

import json

import httpx
import pytest

from telebot.config import Settings
from telebot.services.ai import AIError, AIService, AIUsageRecord, ChatMessage, estimate_cost_usd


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


async def test_gemini_fallback_on_rate_limit_and_list_models() -> None:
    calls: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if request.method == "GET" and "/models?" in url:
            return httpx.Response(
                200,
                json={
                    "models": [
                        {
                            "name": "models/gemini-4-hydrogen",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {
                            "name": "models/gemini-embedding-001",
                            "supportedGenerationMethods": ["embedContent"],
                        },
                    ]
                },
            )
        calls.append(url)
        if "gemini-4-hydrogen:generateContent" in url:
            return httpx.Response(429, json={"error": {"message": "Rate limit"}})
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Fallback ok"}]}}]},
        )

    cfg = Settings(
        api_id=1,
        api_hash="hash",
        ai_provider="gemini",
        ai_api_key="gem-key",
        ai_base_url="https://generativelanguage.googleapis.com/v1beta",
        ai_model="gemini-4-hydrogen",
        ai_fallback_models=("gemini-3.8-flash",),
    )
    ai = AIService(cfg, transport=httpx.MockTransport(handler))
    try:
        models, live = await ai.list_models()
        assert live is True
        assert models == ["gemini-4-hydrogen"]

        reply = await ai.complete("Hi")
        assert reply == "Fallback ok"
        assert len(calls) == 2
        assert "gemini-4-hydrogen" in calls[0]
        assert "gemini-3.8-flash" in calls[1]
    finally:
        await ai.close()

    # Auth errors (401) must NOT retry fallback models
    auth_calls: list[str] = []

    def auth_err(request: httpx.Request) -> httpx.Response:
        auth_calls.append(str(request.url))
        return httpx.Response(401, json={"error": {"message": "Bad key"}})

    ai_auth = AIService(cfg, transport=httpx.MockTransport(auth_err))
    try:
        with pytest.raises(AIError, match="HTTP 401"):
            await ai_auth.complete("Hi")
        assert len(auth_calls) == 1
    finally:
        await ai_auth.close()


async def test_usage_accounting_gemini_openai_and_fallback() -> None:
    events: list[AIUsageRecord] = []

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if "gemini-3.5-flash-lite:generateContent" in url:
            return httpx.Response(429, json={"error": {"message": "Rate limit"}})
        if "gemini-3.5-flash:generateContent" in url:
            return httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": "Recovered"}]}}],
                    "usageMetadata": {
                        "promptTokenCount": 1000,
                        "candidatesTokenCount": 200,
                        "thoughtsTokenCount": 50,
                        "totalTokenCount": 1250,
                    },
                },
            )
        if url.endswith("/chat/completions"):
            return httpx.Response(
                200,
                json={
                    "choices": [{"message": {"content": "OpenAI reply"}}],
                    "usage": {
                        "prompt_tokens": 500,
                        "completion_tokens": 100,
                        "completion_tokens_details": {"reasoning_tokens": 20},
                        "total_tokens": 600,
                    },
                },
            )
        return httpx.Response(404)

    gem_cfg = Settings(
        api_id=1,
        api_hash="hash",
        ai_provider="gemini",
        ai_api_key="gem-key",
        ai_model="gemini-3.5-flash-lite",
        ai_fallback_models=("gemini-3.5-flash",),
    )
    gem = AIService(gem_cfg, transport=httpx.MockTransport(handler), usage_callback=events.append)
    try:
        reply = await gem.complete("hello", scope="group_reply", chat_id=-123)
        assert reply == "Recovered"
        assert gem.last_usage is not None
        assert gem.last_usage.requested_model == "gemini-3.5-flash-lite"
        assert gem.last_usage.model_used == "gemini-3.5-flash"
        assert gem.last_usage.fallback_used is True
        assert gem.last_usage.total_tokens == 1250
        assert gem.last_usage.thought_tokens == 50
        assert gem.last_usage.scope == "group_reply"
        assert gem.last_usage.chat_id == -123
        assert gem.last_usage.estimated_cost_usd == pytest.approx(
            (1000 * 0.30 + 250 * 2.50) / 1_000_000.0
        )
    finally:
        await gem.close()

    oai_cfg = Settings(
        api_id=1,
        api_hash="hash",
        ai_provider="openai",
        ai_api_key="sk-test",
        ai_model="gpt-4o-mini",
    )
    oai = AIService(oai_cfg, transport=httpx.MockTransport(handler), usage_callback=events.append)
    try:
        assert await oai.complete("hi", scope="owner_ai") == "OpenAI reply"
        assert oai.last_usage is not None
        assert oai.last_usage.fallback_used is False
        assert oai.last_usage.prompt_tokens == 500
        assert oai.last_usage.completion_tokens == 100
        assert oai.last_usage.thought_tokens == 20
        assert oai.last_usage.estimated_cost_usd is not None
    finally:
        await oai.close()

    assert len(events) == 2
    assert estimate_cost_usd("gemini", "gemini-4-hydrogen", 1000, 500) is None
    assert estimate_cost_usd("ollama", "llama3.2", 1000, 500) == 0.0

