"""Tests for calibrated gating, fallback drift guard, SQLite usage telemetry, /usage, and eval runner."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx
from telethon import events
from telethon.tl.types import Chat, User

from telebot.agent.core import AgentCore
from telebot.agent.decision_engine import DecisionEngine, extract_conversation_signals
from telebot.agent.tool_registry import ToolRegistry
from telebot.commands import BotContext, CommandRegistry
from telebot.config import Settings
from telebot.evals import run_full_eval
from telebot.memory.database import MemoryDatabase
from telebot.plugins_loader import load_plugins
from telebot.services.ai import AIService
from telebot.storage import Storage


@dataclass
class _FakeMsg:
    id: int
    chat_id: int
    sender_id: int
    raw_text: str = ""
    out: bool = False
    is_private: bool = False
    is_group: bool = False
    sender: object | None = None
    chat: object | None = None
    edited: list[str] = field(default_factory=list)
    replied: list[str] = field(default_factory=list)
    responded: list[str] = field(default_factory=list)

    @property
    def message(self) -> _FakeMsg:
        return self

    async def get_sender(self):
        return self.sender

    async def get_chat(self):
        return self.chat

    async def edit(self, text: str, parse_mode=None) -> None:
        self.edited.append(text)

    async def reply(self, text: str, parse_mode=None) -> None:
        self.replied.append(text)

    async def respond(self, text: str, parse_mode=None) -> None:
        self.responded.append(text)


class _FakeClient:
    def __init__(self, me: User) -> None:
        self.me = me
        self.handlers: list[tuple[object, object]] = []

    def add_event_handler(self, handler, builder) -> None:
        self.handlers.append((handler, builder))

    async def get_me(self) -> User:
        return self.me

    def is_connected(self) -> bool:
        return True

    async def emit(self, ev: _FakeMsg) -> None:
        for handler, builder in self.handlers:
            if isinstance(builder, events.NewMessage):
                await handler(ev)


def test_memory_db_usage_aggregation_and_reset() -> None:
    db = MemoryDatabase(":memory:")
    try:
        db.record_ai_usage(
            provider="gemini",
            operation="json",
            requested_model="gemini-3.5-flash-lite",
            model_used="gemini-3.5-flash-lite",
            fallback_used=False,
            prompt_tokens=400,
            completion_tokens=60,
            thought_tokens=0,
            total_tokens=460,
            estimated_cost_usd=0.000064,
            latency_ms=420.0,
            scope="group_eval",
            chat_id=-500,
            success=True,
        )
        db.record_ai_usage(
            provider="gemini",
            operation="completion",
            requested_model="gemini-3.5-flash-lite",
            model_used="gemini-4-hydrogen",
            fallback_used=True,
            prompt_tokens=900,
            completion_tokens=150,
            thought_tokens=30,
            total_tokens=1080,
            estimated_cost_usd=None,
            latency_ms=800.0,
            scope="owner_ai",
            chat_id=100,
            success=True,
        )

        summary = db.get_ai_usage_summary()
        assert summary.calls == 2
        assert summary.failed_calls == 0
        assert summary.fallback_calls == 1
        assert summary.total_tokens == 1540
        assert summary.thought_tokens == 30
        assert summary.unpriced_calls == 1
        assert summary.estimated_cost_usd == 0.000064
        assert len(summary.by_model) == 2
        assert summary.by_model[0].model_used == "gemini-4-hydrogen"
        assert summary.by_scope[0].scope == "owner_ai"

        deleted = db.reset_ai_usage()
        assert deleted == 2
        assert db.get_ai_usage_summary().calls == 0
    finally:
        db.close()


async def test_usage_and_health_commands_with_control_chat_guard(tmp_path: Path) -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        if str(request.url).endswith(":generateContent"):
            return httpx.Response(
                200,
                json={
                    "candidates": [{"content": {"parts": [{"text": "Concise private answer"}]}}],
                    "usageMetadata": {
                        "promptTokenCount": 300,
                        "candidatesTokenCount": 50,
                        "thoughtsTokenCount": 10,
                        "totalTokenCount": 360,
                    },
                },
            )
        return httpx.Response(200, json={})

    settings = Settings(
        api_id=1,
        api_hash="hash_value_1234",
        database_path=tmp_path / "bot.db",
        memory_database_path=tmp_path / "memory.db",
        ai_provider="gemini",
        ai_api_key="test-key-12345678",
        ai_model="gemini-3.5-flash-lite",
    )
    me = User(id=100, first_name="Owner", username="owner", bot=False)
    bob = User(id=200, first_name="Bob", username="bob", bot=False)
    group = Chat(id=500, title="Devs", photo=None, date=datetime.now(UTC), participants_count=3, version=1)
    client = _FakeClient(me)
    storage = Storage(settings.database_path)
    ai = AIService(settings, transport=httpx.MockTransport(handler))
    agent = AgentCore(client, settings, ai)
    registry = CommandRegistry()
    ctx = BotContext(
        client=client,
        settings=settings,
        storage=storage,
        registry=registry,
        ai=ai,
        owner_id=me.id,
        agent=agent,
    )

    async def _dispatch(ev) -> None:
        await registry.dispatch(ctx, ev)

    ctx.add_listener(_dispatch, events.NewMessage())
    load_plugins(ctx)

    try:
        ai_ev = _FakeMsg(
            id=1, chat_id=100, sender_id=100, raw_text="/ai explain", out=True, is_private=True, chat=me
        )
        await client.emit(ai_ev)
        assert ai_ev.edited[-1] == "Concise private answer"

        usage_ev = _FakeMsg(
            id=2, chat_id=100, sender_id=100, raw_text="/usage", out=True, is_private=True, chat=me
        )
        await client.emit(usage_ev)
        out = usage_ev.edited[-1]
        assert "AI Telemetry (Last 24h)" in out
        assert "360" in out
        assert "gemini-3.5-flash-lite" in out

        # Non-owner or group cannot access /usage
        grp_usage = _FakeMsg(
            id=3,
            chat_id=-500,
            sender_id=200,
            raw_text="/usage",
            out=False,
            is_group=True,
            sender=bob,
            chat=group,
        )
        await client.emit(grp_usage)
        assert not grp_usage.replied and not grp_usage.edited

        owner_grp_usage = _FakeMsg(
            id=4, chat_id=-500, sender_id=100, raw_text="/usage", out=True, is_group=True, chat=group
        )
        await client.emit(owner_grp_usage)
        assert "available only in Saved Messages" in owner_grp_usage.edited[-1]

        health_ev = _FakeMsg(
            id=5, chat_id=100, sender_id=100, raw_text="/health static", out=True, is_private=True, chat=me
        )
        await client.emit(health_ev)
        assert "AI usage (24h)" in health_ev.edited[-1]
        assert "360 tok" in health_ev.edited[-1]

        reset_ev = _FakeMsg(
            id=6, chat_id=100, sender_id=100, raw_text="/usage reset", out=True, is_private=True, chat=me
        )
        await client.emit(reset_ev)
        assert "Cleared `1`" in reset_ev.edited[-1]
    finally:
        await agent.shutdown()
        await ai.close()
        storage.close()


async def test_calibrated_gating_and_fallback_drift_guard() -> None:
    signals = extract_conversation_signals(
        latest_text="bhai lol 😂",
        recent_messages=["Me (AI): Earlier point", "Yash: bhai lol 😂"],
        is_mentioned=False,
        is_reply_to_me=False,
    )
    assert signals.looks_like_banter is True
    assert signals.turns_since_bot == 0
    assert signals.is_question is False

    mode = {"scenario": "primary_medium"}

    def handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        if mode["scenario"] == "fallback_medium":
            if "gemini-3.5-flash-lite" in url:
                return httpx.Response(429, json={"error": {"message": "Rate limited"}})
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "action": "REPLY",
                                                "signal_tier": "MEDIUM",
                                                "social_state": "discussion",
                                                "addressed_to": "open_floor",
                                                "reason": "Fallback chatter wants to jump in.",
                                                "style": "casual",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 120,
                        "candidatesTokenCount": 30,
                        "totalTokenCount": 150,
                    },
                },
            )
        if mode["scenario"] == "primary_medium":
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "action": "REPLY",
                                                "signal_tier": "MEDIUM",
                                                "social_state": "discussion",
                                                "addressed_to": "open_floor",
                                                "reason": "Primary sees solid opening.",
                                                "style": "technical",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ],
                    "usageMetadata": {
                        "promptTokenCount": 120,
                        "candidatesTokenCount": 30,
                        "totalTokenCount": 150,
                    },
                },
            )
        if mode["scenario"] == "sensitive":
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "action": "REACT",
                                                "reaction": "❤",
                                                "signal_tier": "MEDIUM",
                                                "social_state": "distress",
                                                "addressed_to": "open_floor",
                                                "reason": "Supportive heart.",
                                                "style": "casual",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ],
                },
            )
        if mode["scenario"] == "storytelling":
            return httpx.Response(
                200,
                json={
                    "candidates": [
                        {
                            "content": {
                                "parts": [
                                    {
                                        "text": json.dumps(
                                            {
                                                "action": "REPLY",
                                                "signal_tier": "MEDIUM",
                                                "social_state": "storytelling",
                                                "addressed_to": "open_floor",
                                                "reason": "Responding mid-story.",
                                                "style": "casual",
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ],
                },
            )
        return httpx.Response(503, json={"error": {"message": "All models down"}})

    cfg = Settings(
        api_id=1,
        api_hash="hash",
        ai_provider="gemini",
        ai_api_key="gem-key",
        ai_model="gemini-3.5-flash-lite",
        ai_fallback_models=("gemini-3.5-flash",),
    )
    ai = AIService(cfg, transport=httpx.MockTransport(handler))
    engine = DecisionEngine(ai, ToolRegistry())
    try:
        # 1. Primary model allows MEDIUM open-floor discussion
        ev1, tr1 = await engine.evaluate_group_message(
            chat_id=-1,
            chat_title="Guild",
            recent_messages=["Alex: Thinking about event sourcing vs CDC logs"],
            latest_sender="Alex",
            latest_text="Thinking about event sourcing vs CDC logs",
            is_mentioned=False,
            is_reply_to_me=False,
            memories=(),
            has_attachments=False,
        )
        assert ev1.action.value == "REPLY"
        assert tr1.fallback_used is False
        assert tr1.model_used == "gemini-3.5-flash-lite"

        # 2. Same MEDIUM output on fallback model is deterministically blocked by fallback drift guard
        mode["scenario"] = "fallback_medium"
        ev2, tr2 = await engine.evaluate_group_message(
            chat_id=-1,
            chat_title="Guild",
            recent_messages=["Alex: Thinking about event sourcing vs CDC logs"],
            latest_sender="Alex",
            latest_text="Thinking about event sourcing vs CDC logs",
            is_mentioned=False,
            is_reply_to_me=False,
            memories=(),
            has_attachments=False,
        )
        assert ev2.action.value == "IGNORE"
        assert tr2.fallback_used is True
        assert tr2.model_used == "gemini-3.5-flash"
        assert tr2.gate_reason == "fallback_uninvited_guard"

        # 3. Uninvited distress/conflict suppresses even REACT
        mode["scenario"] = "sensitive"
        ev3, tr3 = await engine.evaluate_group_message(
            chat_id=-1,
            chat_title="Friends",
            recent_messages=["Riya: My grandfather passed away this morning"],
            latest_sender="Riya",
            latest_text="My grandfather passed away this morning",
            is_mentioned=False,
            is_reply_to_me=False,
            memories=(),
            has_attachments=False,
        )
        assert ev3.action.value == "IGNORE"
        assert tr3.gate_reason == "sensitive_or_conflict_guard"

        # 4. Storytelling converts premature REPLY into HOLD on first pass
        mode["scenario"] = "storytelling"
        ev4, tr4 = await engine.evaluate_group_message(
            chat_id=-1,
            chat_title="Story",
            recent_messages=["Zaid: So yesterday's call started normal and then..."],
            latest_sender="Zaid",
            latest_text="So yesterday's call started normal and then...",
            is_mentioned=False,
            is_reply_to_me=False,
            memories=(),
            has_attachments=False,
        )
        assert ev4.action.value == "HOLD"
        assert tr4.gate_reason == "storytelling_wait"

        # 5. Total AI failure fails closed to IGNORE even when mentioned
        mode["scenario"] = "down"
        ev5, tr5 = await engine.evaluate_group_message(
            chat_id=-1,
            chat_title="Story",
            recent_messages=["Zaid: @nox thoughts?"],
            latest_sender="Zaid",
            latest_text="@nox thoughts?",
            is_mentioned=True,
            is_reply_to_me=False,
            memories=(),
            has_attachments=False,
        )
        assert ev5.action.value == "IGNORE"
        assert tr5.gate_reason == "provider_unavailable_fail_closed"
    finally:
        await ai.close()


async def test_eval_runner_offline_end_to_end() -> None:
    def handler(request: httpx.Request) -> httpx.Response:
        body = json.loads(request.content.decode())
        text = str(body["contents"])
        if "Reconsidering a held turn: True" in text:
            payload = {
                "action": "IGNORE",
                "signal_tier": "NONE",
                "social_state": "resolution",
                "addressed_to": "open_floor",
                "reason": "Resolved",
                "style": "casual",
            }
        elif "mentioned=True" in text or "reply_to_me=True" in text or "question_cue=True" in text:
            payload = {
                "action": "REPLY",
                "signal_tier": "HIGH",
                "social_state": "question",
                "addressed_to": "self" if "mentioned=True" in text else "open_floor",
                "reason": "Clear question",
                "style": "technical",
            }
        elif "Give me a second" in text or "Wait let me type" in text:
            payload = {
                "action": "HOLD",
                "signal_tier": "LOW",
                "social_state": "storytelling",
                "addressed_to": "other",
                "reason": "Someone typing",
                "style": "casual",
            }
        elif "shipped v2.0" in text:
            payload = {
                "action": "REACT",
                "reaction": "🎉",
                "signal_tier": "LOW",
                "social_state": "discussion",
                "addressed_to": "open_floor",
                "reason": "Celebrate",
                "style": "casual",
            }
        else:
            payload = {
                "action": "IGNORE",
                "signal_tier": "NONE",
                "social_state": "banter",
                "addressed_to": "other",
                "reason": "Stay quiet",
                "style": "casual",
            }

        return httpx.Response(
            200,
            json={
                "candidates": [{"content": {"parts": [{"text": json.dumps(payload)}]}}],
                "usageMetadata": {
                    "promptTokenCount": 200,
                    "candidatesTokenCount": 40,
                    "totalTokenCount": 240,
                },
            },
        )

    cfg = Settings(
        api_id=1,
        api_hash="hash",
        ai_provider="gemini",
        ai_api_key="gem-key",
        ai_model="gemini-3.5-flash-lite",
    )
    ai = AIService(cfg, transport=httpx.MockTransport(handler))
    try:
        report = await run_full_eval(cfg, ai=ai, lexical_only=True, delay_ms=0)
        assert report.decisions is not None
        assert report.decisions.total == 24
        assert report.decisions.acceptable_accuracy >= 0.90
        assert report.retrieval is not None
        assert report.retrieval.total_queries == 8
        assert report.retrieval.isolation_violations == 0
        assert report.retrieval.recall_at_3 == 1.0
        assert report.usage.calls == 24
        assert report.usage.total_tokens == 24 * 240
    finally:
        await ai.close()
