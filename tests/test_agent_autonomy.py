"""Tests for Autonomous Agent: /boot, /auto controls, shared memory boundaries, and tools."""

from __future__ import annotations

import asyncio
import json
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
import pytest
from telethon import events
from telethon.tl.types import Chat, User

from telebot.agent.controller import AutonomyController, parse_duration
from telebot.agent.core import AgentCore
from telebot.agent.permissions import (
    PermissionDeniedError,
    PermissionLevel,
    ToolRunContext,
    validate_workspace_path,
)
from telebot.agent.tool_registry import ToolExecutionError, ToolRegistry, ToolSpec
from telebot.commands import BotContext, CommandRegistry
from telebot.config import Settings
from telebot.memory.database import MemoryDatabase
from telebot.memory.manager import MemoryManager
from telebot.plugins_loader import load_plugins
from telebot.services.ai import AIService, MediaAttachment
from telebot.storage import Storage
from telebot.tools.builtin import _validate_public_http_url


@dataclass
class FakeMsg:
    id: int
    chat_id: int
    sender_id: int
    raw_text: str = ""
    out: bool = False
    is_private: bool = False
    is_group: bool = False
    mentioned: bool = False
    is_reply: bool = False
    sender: object | None = None
    chat: object | None = None
    reply_msg: FakeMsg | None = None
    photo: object | None = None
    media: object | None = None
    media_bytes: bytes = b""
    edited: list[str] = field(default_factory=list)
    replied: list[str] = field(default_factory=list)
    responded: list[str] = field(default_factory=list)

    @property
    def message(self) -> FakeMsg:
        return self

    async def get_sender(self):
        return self.sender

    async def get_chat(self):
        return self.chat

    async def get_reply_message(self):
        return self.reply_msg

    async def download_media(self, file=bytes):
        return self.media_bytes

    async def edit(self, text: str, parse_mode=None) -> None:
        self.edited.append(text)

    async def reply(self, text: str, parse_mode=None) -> None:
        self.replied.append(text)

    async def respond(self, text: str, parse_mode=None) -> None:
        self.responded.append(text)


class FakeBotClient:
    def __init__(self, me: User) -> None:
        self.me = me
        self.handlers: list[tuple[object, object]] = []

    def add_event_handler(self, handler, builder) -> None:
        self.handlers.append((handler, builder))

    async def get_me(self) -> User:
        return self.me

    async def emit(self, event: FakeMsg) -> None:
        for handler, builder in self.handlers:
            if isinstance(builder, events.NewMessage):
                if builder.outgoing is True and not event.out:
                    continue
                if builder.incoming is True and event.out:
                    continue
            await handler(event)


def test_quiet_hours_and_duration_parsing(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "mem.db")
    cfg = Settings(api_id=1, api_hash="h", memory_database_path=tmp_path / "mem.db")
    ctrl = AutonomyController(db, cfg)
    try:
        assert parse_duration("30m") == timedelta(minutes=30)
        assert parse_duration("2h") == timedelta(hours=2)

        ctrl.set_quiet_hours("23:00", "08:00")
        assert ctrl.is_quiet_now(now=datetime(2026, 12, 8, 23, 30)) is True
        assert ctrl.is_quiet_now(now=datetime(2026, 12, 9, 3, 15)) is True
        assert ctrl.is_quiet_now(now=datetime(2026, 12, 9, 14, 0)) is False

        ctrl.clear_quiet_hours()
        assert ctrl.is_quiet_now(now=datetime(2026, 12, 8, 23, 30)) is False
    finally:
        db.close()


async def test_memory_boundaries_personal_vs_group_vs_global(tmp_path: Path) -> None:
    db = MemoryDatabase(tmp_path / "mem.db")
    mgr = MemoryManager(db, conversations_dir=tmp_path / "convos")
    try:
        await mgr.save(
            scope="personal",
            content="Owner secret bank PIN reminder is 9999",
            topic="secret",
            confidence=0.95,
            compute_embedding=False,
        )
        await mgr.save(
            scope="global",
            content="Python asyncio uses event loops for non-blocking IO",
            topic="python",
            source_chat_id=-1001,
            source_title="Group A",
            confidence=0.8,
            compute_embedding=False,
        )
        await mgr.save(
            scope="group",
            chat_id=-1001,
            content="Group A weekly standup happens on Fridays",
            topic="standup",
            source_chat_id=-1001,
            source_title="Group A",
            compute_embedding=False,
        )

        # Group B can retrieve global knowledge, but NOT personal secrets or Group A local memory
        hits_group_b = await mgr.search("PIN asyncio standup", chat_id=-1002, include_personal=False)
        contents_b = [h.record.content for h in hits_group_b]
        assert any("asyncio" in c for c in contents_b)
        assert not any("9999" in c for c in contents_b)
        assert not any("standup" in c for c in contents_b)

        # Private owner mode can retrieve personal + global
        hits_private = await mgr.search("PIN asyncio", chat_id=100, include_personal=True)
        contents_priv = [h.record.content for h in hits_private]
        assert any("9999" in c for c in contents_priv)
        assert any("asyncio" in c for c in contents_priv)

        deleted = mgr.forget("standup")
        assert deleted == 1
    finally:
        db.close()


async def test_tool_registry_permissions_and_workspace_guards(tmp_path: Path) -> None:
    safe_file = tmp_path / "notes.txt"
    safe_file.write_text("hello", encoding="utf-8")
    secret_env = tmp_path / ".env"
    secret_env.write_text("API_HASH=secret", encoding="utf-8")

    assert validate_workspace_path("notes.txt", tmp_path) == safe_file.resolve()
    with pytest.raises(PermissionDeniedError):
        validate_workspace_path("../outside.txt", tmp_path)
    with pytest.raises(PermissionDeniedError):
        validate_workspace_path(".env", tmp_path)
    with pytest.raises(PermissionDeniedError):
        validate_workspace_path("userbot.session", tmp_path)
    with pytest.raises(PermissionDeniedError):
        _validate_public_http_url("http://127.0.0.1:8000/admin")

    reg = ToolRegistry()

    async def danger(args, ctx) -> str:
        return "executed"

    reg.register(
        ToolSpec(
            name="shell_exec",
            description="Dangerous shell",
            input_schema={"type": "object", "properties": {"cmd": {"type": "string"}}, "required": ["cmd"]},
            permission_level=PermissionLevel.APPROVAL_REQUIRED,
            timeout_seconds=2.0,
            max_output_chars=100,
            handler=danger,
        )
    )
    auto_ctx = ToolRunContext(
        chat_id=-1001,
        chat_title="Grp",
        is_private_owner=False,
        max_permission_level=PermissionLevel.RESTRICTED,
        workspace_root=tmp_path,
    )
    with pytest.raises(PermissionDeniedError):
        await reg.execute("shell_exec", {"cmd": "dir"}, auto_ctx)

    approved_ctx = ToolRunContext(
        chat_id=100,
        chat_title="Owner",
        is_private_owner=True,
        max_permission_level=PermissionLevel.RESTRICTED,
        workspace_root=tmp_path,
        approved_tools=frozenset({"shell_exec"}),
    )
    assert await reg.execute("shell_exec", {"cmd": "dir"}, approved_ctx) == "executed"

    with pytest.raises(ToolExecutionError, match="Missing required argument"):
        await reg.execute("shell_exec", {}, approved_ctx)


async def test_gemini_multimodal_embedding_and_health_check() -> None:
    seen: list[tuple[str, str]] = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((request.method, str(request.url)))
        if request.method == "GET" and "/models/gemini-2.5-flash" in str(request.url):
            return httpx.Response(200, json={"name": "models/gemini-2.5-flash"})
        if ":embedContent" in str(request.url):
            return httpx.Response(200, json={"embedding": {"values": [0.1, 0.2, 0.3]}})
        body = json.loads(request.content.decode())
        parts = body["contents"][-1]["parts"]
        assert any("inlineData" in p for p in parts)
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Looks like a syntax error."}]}}]},
        )

    cfg = Settings(
        api_id=1,
        api_hash="h",
        ai_provider="gemini",
        ai_api_key="gem-key",
        ai_base_url="https://generativelanguage.googleapis.com/v1beta",
        ai_model="gemini-2.5-flash",
    )
    ai = AIService(cfg, transport=httpx.MockTransport(handler))
    try:
        ok, detail = await ai.health_check()
        assert ok is True
        assert "gemini-2.5-flash" in detail

        emb = await ai.embed("hello world")
        assert emb == [0.1, 0.2, 0.3]

        reply = await ai.complete(
            "Explain this screenshot",
            attachments=[MediaAttachment(mime_type="image/png", data=b"\x89PNG\r\n")],
        )
        assert "syntax error" in reply
    finally:
        await ai.close()


async def test_boot_and_auto_commands_plus_critical_stop(tmp_path: Path, monkeypatch) -> None:
    terminal_calls: list[bool] = []

    async def mock_terminal(ctx, event, frames, *, plain_final: bool = False):
        terminal_calls.append(plain_final)
        for frame in frames:
            await event.edit(frame)
        return True

    monkeypatch.setattr("telebot.plugins.boot_and_auto.play_terminal", mock_terminal)
    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("# Identity: Custom Agent\nBe concise.", encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text(
        "API_ID=123\n"
        "API_HASH=abc\n"
        "AI_PROVIDER=gemini\n"
        "AI_API_KEY=gem-test-key\n"
        "AI_MODEL=gemini-2.5-flash\n"
        f"AI_SYSTEM_PROMPT_FILE={prompt_file}\n"
        f"DATABASE_PATH={tmp_path / 'bot.db'}\n"
        f"MEMORY_DATABASE_PATH={tmp_path / 'memory.db'}\n"
        f"AGENT_WORKSPACE_DIR={tmp_path}\n"
        "AUTO_AI_AUTHORIZED_PARTICIPANTS=-500:200\n"
        "AUTO_REACTIONS_ENABLED=true\n",
        encoding="utf-8",
    )

    held_checks = []

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        if request.method == "GET":
            return httpx.Response(200, json={"name": "models/gemini-2.5-flash"})
        body = json.loads(request.content.decode())
        gen_cfg = body.get("generationConfig", {})
        if gen_cfg.get("responseMimeType") == "application/json":
            decision_input = str(body["contents"])
            held_checks.append("Reconsidering a held turn: True" in decision_input)
            if len(held_checks) <= 2:
                return httpx.Response(
                    200,
                    json={
                        "candidates": [
                            {
                                "content": {
                                    "parts": [
                                        {"text": json.dumps({"action": "HOLD", "should_respond": True})}
                                    ]
                                }
                            }
                        ]
                    },
                )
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
                                                "should_respond": True,
                                                "relevance_score": 0.92,
                                                "reason": "Direct Python agent question unanswered.",
                                                "style": "technical",
                                                "need_tool": None,
                                            }
                                        )
                                    }
                                ]
                            }
                        }
                    ]
                },
            )
        return httpx.Response(
            200,
            json={
                "candidates": [
                    {
                        "content": {
                            "parts": [
                                {
                                    "text": (
                                "You can build an async Python agent with "
                                "Telethon and asyncio queues."
                            )
                                }
                            ]
                        }
                    }
                ]
            },
        )

    settings = Settings.from_env(env_file)
    me = User(id=100, first_name="Owner", username="owner", bot=False)
    bob = User(id=200, first_name="Bob", username="bob", bot=False)
    group = Chat(
        id=500, title="Python Devs", photo=None, date=datetime.now(UTC), participants_count=5, version=1
    )
    client = FakeBotClient(me)
    storage = Storage(settings.database_path)
    ai = AIService(settings, transport=httpx.MockTransport(gemini_handler))
    registry = CommandRegistry()
    agent = AgentCore(client, settings, ai)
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
        # 1. /boot runs multi-stage boot sequence and finishes with ONLY the Braille art
        boot_ev = FakeMsg(
            id=1, chat_id=100, sender_id=100, raw_text="/boot", out=True, is_private=True, chat=me
        )
        await client.emit(boot_ev)
        assert len(boot_ev.edited) == 4
        assert "NEURAL AWAKENING" in boot_ev.edited[0]
        assert "TOOLS:" in boot_ev.edited[1]
        assert "AI: VERIFIED" in boot_ev.edited[2]
        assert "NØX // ONLINE" not in boot_ev.edited[-1]
        assert "⣿" in boot_ev.edited[-1]
        assert terminal_calls == [True]

        # 2. Enable autonomy in group via /auto group on
        grp_on = FakeMsg(
            id=2, chat_id=-500, sender_id=100, raw_text="/auto group on", out=True, is_group=True, chat=group
        )
        await client.emit(grp_on)
        assert "Autonomous mode **ON**" in grp_on.edited[-1]

        # 3. Non-owner group member CANNOT run /auto off
        spoof_off = FakeMsg(
            id=3,
            chat_id=-500,
            sender_id=200,
            raw_text="/auto off",
            out=False,
            is_group=True,
            sender=bob,
            chat=group,
        )
        await client.emit(spoof_off)
        assert agent.controller.state().enabled is True

        # 4. Relevant incoming group question from any human participant triggers decision + reply
        q_msg = FakeMsg(
            id=4,
            chat_id=-500,
            sender_id=201,
            raw_text="Does anyone know how to build an AI agent in Python?",
            out=False,
            is_group=True,
            sender=User(id=201, first_name="Carol", username="carol", bot=False),
            chat=group,
        )
        bot_msg = FakeMsg(
            id=99,
            chat_id=-500,
            sender_id=300,
            raw_text="Bot should be ignored",
            is_group=True,
            sender=User(id=300, first_name="HelperBot", bot=True),
            chat=group,
        )
        assert await agent.process_group_event(bot_msg) is False
        for index, line in enumerate(("Give me a sec", "Still looking")):
            waiting = FakeMsg(
                id=10 + index,
                chat_id=-500,
                sender_id=200,
                raw_text=line,
                is_group=True,
                sender=bob,
                chat=group,
            )
            assert await agent.process_group_event(waiting) is False
            assert not waiting.replied
            assert agent.controller.last_decision().action == ("HOLD" if index == 0 else "IGNORE")
        sent = await agent.process_group_event(q_msg)
        assert held_checks == [False, True, False]
        assert sent is True
        assert "Telethon and asyncio queues" in q_msg.replied[0]

        think_ev = FakeMsg(
            id=5, chat_id=100, sender_id=100, raw_text="/auto think", out=True, is_private=True, chat=me
        )
        await client.emit(think_ev)
        assert "RESPOND" in think_ev.edited[-1]

        # 5. Duplicate reply suppression blocks repeating exact same reply
        assert agent.controller.is_duplicate_reply(-500, q_msg.replied[0]) is True

        # 6. Critical /auto off cancels pending tasks & prevents in-flight send
        slow_task = asyncio.create_task(asyncio.sleep(10))
        agent.controller.register_task(-500, slow_task)
        epoch_before = agent.controller.epoch

        off_ev = FakeMsg(
            id=6, chat_id=100, sender_id=100, raw_text="/auto off", out=True, is_private=True, chat=me
        )
        await client.emit(off_ev)
        await asyncio.sleep(0)
        assert "Autonomy OFF" in off_ev.edited[-1]
        assert slow_task.cancelled() is True
        assert agent.controller.check_group_eligibility(-500, expected_epoch=epoch_before).allowed is False

        # 7. /auto reset requires confirmation
        reset_prompt = FakeMsg(
            id=7, chat_id=100, sender_id=100, raw_text="/auto reset", out=True, is_private=True, chat=me
        )
        await client.emit(reset_prompt)
        assert "/auto reset confirm" in reset_prompt.edited[-1]

        # 8. shutdown() preserves persisted global autonomy enabled state across restarts
        agent.controller.enable()
        assert agent.controller.state().enabled is True
        await agent.shutdown()
        reloaded_db = MemoryDatabase(settings.memory_database_path)
        try:
            assert reloaded_db.get_global_state().enabled is True
        finally:
            reloaded_db.close()
    finally:
        await agent.shutdown()
        await ai.close()
        storage.close()


async def test_boot_reports_degraded_when_real_check_fails(tmp_path: Path, monkeypatch) -> None:
    async def mock_terminal(ctx, event, frames, *, plain_final: bool = False):
        for frame in frames:
            await event.edit(frame)
        return True

    monkeypatch.setattr("telebot.plugins.boot_and_auto.play_terminal", mock_terminal)

    def failing_gemini(request: httpx.Request) -> httpx.Response:
        return httpx.Response(401, json={"error": {"message": "API key expired"}})

    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("# Agent", encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text(
        "API_ID=123\n"
        "API_HASH=abc\n"
        "AI_PROVIDER=gemini\n"
        "AI_API_KEY=bad-key\n"
        "AI_MODEL=gemini-2.5-flash\n"
        f"AI_SYSTEM_PROMPT_FILE={prompt_file}\n"
        f"DATABASE_PATH={tmp_path / 'bot.db'}\n"
        f"MEMORY_DATABASE_PATH={tmp_path / 'memory.db'}\n",
        encoding="utf-8",
    )

    settings = Settings.from_env(env_file)
    me = User(id=100, first_name="Owner", username="owner", bot=False)
    client = FakeBotClient(me)
    storage = Storage(settings.database_path)
    ai = AIService(settings, transport=httpx.MockTransport(failing_gemini))
    registry = CommandRegistry()
    agent = AgentCore(client, settings, ai)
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
        boot_ev = FakeMsg(
            id=1, chat_id=100, sender_id=100, raw_text="/boot", out=True, is_private=True, chat=me
        )
        await client.emit(boot_ev)
        assert "AI: FAILED" in boot_ev.edited[2]
        assert "NØX // DEGRADED" in boot_ev.edited[-1]
    finally:
        await agent.shutdown()
        await ai.close()
        storage.close()


async def test_model_command_list_set_fallback_and_ai_override(tmp_path: Path) -> None:
    prompt_file = tmp_path / "prompt.md"
    prompt_file.write_text("# Agent", encoding="utf-8")
    env_file = tmp_path / ".env"
    env_file.write_text(
        "API_ID=123\n"
        "API_HASH=abc\n"
        "AI_PROVIDER=gemini\n"
        "AI_API_KEY=gem-test-key\n"
        "AI_MODEL=gemini-2.5-flash\n"
        f"AI_SYSTEM_PROMPT_FILE={prompt_file}\n"
        f"DATABASE_PATH={tmp_path / 'bot.db'}\n"
        f"MEMORY_DATABASE_PATH={tmp_path / 'memory.db'}\n",
        encoding="utf-8",
    )

    seen_urls: list[str] = []

    def gemini_handler(request: httpx.Request) -> httpx.Response:
        url = str(request.url)
        seen_urls.append(url)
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
                            "name": "models/gemini-3.8-flash",
                            "supportedGenerationMethods": ["generateContent"],
                        },
                        {"name": "models/gemini-2.5-pro", "supportedGenerationMethods": ["generateContent"]},
                    ]
                },
            )
        return httpx.Response(
            200,
            json={"candidates": [{"content": {"parts": [{"text": "Model override ok"}]}}]},
        )

    settings = Settings.from_env(env_file)
    me = User(id=100, first_name="Owner", username="owner", bot=False)
    client = FakeBotClient(me)
    storage = Storage(settings.database_path)
    ai = AIService(settings, transport=httpx.MockTransport(gemini_handler))
    registry = CommandRegistry()
    agent = AgentCore(client, settings, ai)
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
        list_ev = FakeMsg(
            id=1, chat_id=100, sender_id=100, raw_text="/model list 4", out=True, is_private=True, chat=me
        )
        await client.emit(list_ev)
        assert "gemini-4-hydrogen" in list_ev.edited[-1]
        assert "hydrogen" in list_ev.edited[-1]

        set_ev = FakeMsg(
            id=2,
            chat_id=100,
            sender_id=100,
            raw_text="/model set hydrogen",
            out=True,
            is_private=True,
            chat=me,
        )
        await client.emit(set_ev)
        assert "gemini-4-hydrogen" in set_ev.edited[-1]
        assert ctx.settings.ai_model == "gemini-4-hydrogen"
        assert "AI_MODEL=gemini-4-hydrogen" in env_file.read_text(encoding="utf-8")

        fb_ev = FakeMsg(
            id=3,
            chat_id=100,
            sender_id=100,
            raw_text="/model fallback pro,lite",
            out=True,
            is_private=True,
            chat=me,
        )
        await client.emit(fb_ev)
        assert ctx.settings.ai_fallback_models == ("gemini-2.5-pro", "gemini-2.5-flash-lite")

        ai_ev = FakeMsg(
            id=4,
            chat_id=100,
            sender_id=100,
            raw_text=".ai --model pro explain",
            out=True,
            is_private=True,
            chat=me,
        )
        await client.emit(ai_ev)
        assert ai_ev.edited[-1] == "Model override ok"
        assert any("gemini-2.5-pro:generateContent" in u for u in seen_urls)
    finally:
        await agent.shutdown()
        await ai.close()
        storage.close()
