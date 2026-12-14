"""Regression tests for Normal Bot mode (`BOT_TOKEN`) and security/reliability audit fixes."""

from __future__ import annotations

import asyncio
import json
import socket
from collections.abc import AsyncIterator
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
import pytest
from telethon import events
from telethon.errors import ChatForwardsRestrictedError, FloodWaitError, RPCError
from telethon.tl.functions.bots import SetBotCommandsRequest
from telethon.tl.types import BotCommandScopeDefault, BotCommandScopePeer, Channel, Chat, User

from telebot.agent.core import AgentCore
from telebot.agent.permissions import PermissionDeniedError
from telebot.agent.tool_registry import ToolRegistry
from telebot.client import _sync_bot_commands, run_userbot
from telebot.commands import BotContext, CommandRegistry, CommandSpec
from telebot.config import ConfigError, Settings
from telebot.logging_setup import clear_registered_secrets, redact_secrets, register_settings_secrets
from telebot.memory.database import MemoryDatabase
from telebot.memory.manager import MemoryManager
from telebot.plugins import ai_assistant, channels, core, forwarding, monitor
from telebot.services.ai import AIService
from telebot.storage import Storage
from telebot.tools.builtin import register_builtin_tools
from telebot.utils.telegram import resolve_chat


@dataclass
class _Msg:
    id: int
    chat_id: int
    sender_id: int | None
    raw_text: str = ""
    out: bool = False
    is_private: bool = False
    is_group: bool = False
    is_channel: bool = False
    fwd_from: object | None = None
    sender: object | None = None
    chat: object | None = None
    edited: list[str] = field(default_factory=list)
    replied: list[str] = field(default_factory=list)
    responded: list[str] = field(default_factory=list)
    deleted: bool = False

    @property
    def message(self) -> _Msg:
        return self

    async def get_sender(self):
        return self.sender

    async def get_chat(self):
        return self.chat

    async def get_reply_message(self):
        return None

    async def edit(self, text: str, parse_mode=None) -> None:
        self.edited.append(text)

    async def reply(self, text: str, parse_mode=None) -> None:
        self.replied.append(text)

    async def respond(self, text: str, parse_mode=None) -> None:
        self.responded.append(text)

    async def delete(self) -> None:
        self.deleted = True


class _FakeClient:
    def __init__(self, me: User, entities: dict[int | str, object] | None = None) -> None:
        self.me = me
        self.entities: dict[int | str, object] = entities or {}
        self.handlers: list[tuple[object, object]] = []
        self.sent: list[tuple[object, str]] = []
        self.forwarded: list[tuple[object, int]] = []
        self.restrict_chats: set[int] = set()
        self.requests: list[object] = []
        self.dialogs_called = 0
        self.history_items: dict[int, list[_Msg]] = {}
        self.iter_raises_rpc = False
        self.raise_flood_once = False
        self.echo_on_send = False
        self._next_id = 9000

    def add_event_handler(self, handler, builder) -> None:
        self.handlers.append((handler, builder))

    async def get_me(self) -> User:
        return self.me

    async def get_entity(self, lookup: int | str):
        if lookup in self.entities:
            return self.entities[lookup]
        raise KeyError(f"Unknown entity {lookup!r}")

    async def get_input_entity(self, lookup: int | str):
        return SimpleNamespace(peer_id=lookup)

    async def get_dialogs(self, limit: int = 200):
        self.dialogs_called += 1
        return []

    async def forward_messages(self, target: int, msg: _Msg):
        if msg.chat_id in self.restrict_chats:
            raise ChatForwardsRestrictedError(request=None)
        self._next_id += 1
        self.forwarded.append((target, msg.id))
        return SimpleNamespace(id=self._next_id, chat_id=target)

    async def send_message(self, target: object, text: str):
        if self.raise_flood_once:
            self.raise_flood_once = False
            raise FloodWaitError(request=None, capture=1)
        self._next_id += 1
        msg_id = self._next_id
        self.sent.append((target, text))
        if self.echo_on_send and isinstance(target, int):
            echo = _Msg(
                id=msg_id,
                chat_id=target,
                sender_id=self.me.id,
                raw_text=text,
                out=True,
                sender=self.me,
                chat=self.entities.get(target),
            )
            await self.emit(echo)
        return SimpleNamespace(id=msg_id, chat_id=target)

    async def iter_messages(self, chat_id: int, limit: int = 30) -> AsyncIterator[_Msg]:
        if self.iter_raises_rpc:
            raise RPCError(request=None, message="BOT_METHOD_INVALID")
        for item in self.history_items.get(chat_id, [])[:limit]:
            yield item

    async def __call__(self, req: object) -> bool:
        self.requests.append(req)
        return True

    async def emit(self, ev: _Msg) -> None:
        for handler, builder in self.handlers:
            if isinstance(builder, events.NewMessage):
                if builder.outgoing is True and not ev.out:
                    continue
                if builder.incoming is True and ev.out:
                    continue
            await handler(ev)


def test_config_bot_mode_validation_and_session_suffix() -> None:
    base = {"API_ID": "12345", "API_HASH": "hash_val"}

    with pytest.raises(ConfigError, match="BOT_TOKEN"):
        Settings.from_env(env_path=None, environ={**base, "BOT_MODE": "bot", "OWNER_IDS": "999"})

    with pytest.raises(ConfigError, match="OWNER_IDS"):
        Settings.from_env(
            env_path=None,
            environ={**base, "BOT_MODE": "bot", "BOT_TOKEN": "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345"},
        )

    with pytest.raises(ConfigError, match="BOT_MODE"):
        Settings.from_env(env_path=None, environ={**base, "BOT_MODE": "invalid"})

    bot_cfg = Settings.from_env(
        env_path=None,
        environ={
            **base,
            "BOT_MODE": "auto",
            "BOT_TOKEN": "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345",
            "OWNER_IDS": "999",
        },
    )
    assert bot_cfg.is_bot_mode is True
    assert bot_cfg.session_path == Path("data/userbot_bot")

    user_cfg = Settings.from_env(
        env_path=None,
        environ={
            **base,
            "BOT_MODE": "userbot",
            "BOT_TOKEN": "123456789:ABCDEFGHIJKLMNOPQRSTUVWXYZ12345",
        },
    )
    assert user_cfg.is_bot_mode is False
    assert user_cfg.session_path == Path("data/userbot")


def test_redact_secrets_masks_telegram_bot_token() -> None:
    clear_registered_secrets()
    try:
        tok = "987654321:AAHExampleSecretBotTokenValue_123456"
        redacted = redact_secrets(f"Using BOT_TOKEN={tok} to connect")
        assert tok not in redacted
        assert "[REDACTED]" in redacted

        cfg = Settings(api_id=1, api_hash="secret_hash_val", bot_token=tok, owner_ids=(999,))
        register_settings_secrets(cfg)
        assert tok not in redact_secrets(tok)
    finally:
        clear_registered_secrets()


def test_command_registry_bot_mode_permissions() -> None:
    bot_id = 777000
    owners = (999,)
    log_cid = -1009001

    assert not CommandRegistry.is_authorized(
        SimpleNamespace(out=True, sender_id=999, chat_id=-500, is_group=True),
        owners,
        authenticated_owner_id=bot_id,
        bot_mode=True,
    )
    assert not CommandRegistry.is_authorized(
        SimpleNamespace(out=False, sender_id=bot_id, chat_id=-500, is_group=True),
        owners,
        authenticated_owner_id=bot_id,
        bot_mode=True,
    )
    assert not CommandRegistry.is_authorized(
        SimpleNamespace(out=False, sender_id=999, chat_id=999, is_private=True, fwd_from="someone"),
        owners,
        authenticated_owner_id=bot_id,
        bot_mode=True,
    )
    assert CommandRegistry.is_authorized(
        SimpleNamespace(out=False, sender_id=999, chat_id=-500, is_group=True),
        owners,
        authenticated_owner_id=bot_id,
        bot_mode=True,
    )
    assert not CommandRegistry.is_private_control_chat(
        SimpleNamespace(out=False, sender_id=999, chat_id=-500, is_group=True, is_private=False),
        owners,
        bot_id,
        log_chat_id=log_cid,
        bot_mode=True,
    )
    assert CommandRegistry.is_private_control_chat(
        SimpleNamespace(out=False, sender_id=999, chat_id=999, is_private=True),
        owners,
        bot_id,
        log_chat_id=log_cid,
        bot_mode=True,
    )
    assert CommandRegistry.is_private_control_chat(
        SimpleNamespace(out=False, sender_id=999, chat_id=log_cid, is_channel=True),
        owners,
        bot_id,
        log_chat_id=log_cid,
        bot_mode=True,
    )


async def test_resolve_chat_bot_me_and_collect_transcript_fallback(tmp_path: Path) -> None:
    bot_me = User(id=888, first_name="NoxBot", username="nox_test_bot", bot=True)
    owner = User(id=999, first_name="Rex", username="rex", bot=False)
    client = _FakeClient(bot_me, entities={999: owner})

    with pytest.raises(ValueError, match="OWNER_IDS"):
        await resolve_chat(client, "me", owner_ids=())

    pid, title = await resolve_chat(client, "me", owner_ids=(999,))
    assert pid == 999
    assert "Rex" in title
    assert client.dialogs_called == 0

    cfg = Settings(
        api_id=1,
        api_hash="hash",
        bot_mode="bot",
        bot_token="123456789:AAExampleBotTokenForTestingValue1234",
        owner_ids=(999,),
        database_path=tmp_path / "u.db",
        memory_database_path=tmp_path / "m.db",
    )
    storage = Storage(cfg.database_path)
    ai = AIService(cfg)
    agent = AgentCore(client, cfg, ai)
    ctx = BotContext(
        client=client,
        settings=cfg,
        storage=storage,
        registry=CommandRegistry(),
        ai=ai,
        agent=agent,
        owner_id=bot_me.id,
        is_bot=True,
    )
    try:
        agent.memory.conversations_dir = tmp_path / "convos"
        # Persist a turn to JSONL (with empty live buffer) and verify bot fallback reads JSONL
        agent.memory.record_turn(
            chat_id=-500,
            chat_title="Devs",
            sender_name="Alice",
            text="Remember the deploy slot",
            is_private=False,
            outgoing=False,
        )
        transcript = await ai_assistant.collect_chat_transcript(ctx, -500, 10)
        assert any("Remember the deploy slot" in line for line in transcript)

        # Even if live buffer exists, it is preferred directly without RPC
        agent._buffers[-500].append("Bob: Live buffer line")
        live_transcript = await ai_assistant.collect_chat_transcript(ctx, -500, 10)
        assert live_transcript == ["Bob: Live buffer line"]

        # In userbot mode, RPCError on iter_messages also falls back cleanly to buffer
        ctx.is_bot = False
        client.iter_raises_rpc = True
        rpc_fallback = await ai_assistant.collect_chat_transcript(ctx, -500, 10)
        assert rpc_fallback == ["Bob: Live buffer line"]
    finally:
        await agent.shutdown()
        await ai.close()
        storage.close()


async def test_sync_bot_commands_and_run_userbot_bot_mode(tmp_path: Path, monkeypatch) -> None:
    bot_me = User(id=888, first_name="NoxBot", username="nox_test_bot", bot=True)
    reg = CommandRegistry()

    async def _noop(ctx, ev, args):
        pass

    reg.register(CommandSpec(name="ping", handler=_noop, description="Check latency"))
    reg.register(CommandSpec(name="auto", handler=_noop, description="Autonomy controls", owner_only=True))

    client = _FakeClient(bot_me)
    await _sync_bot_commands(client, reg, owner_ids=(999,))
    reqs = [r for r in client.requests if isinstance(r, SetBotCommandsRequest)]
    assert len(reqs) == 2
    assert isinstance(reqs[0].scope, BotCommandScopeDefault)
    assert [c.command for c in reqs[0].commands] == ["ping"]
    assert isinstance(reqs[1].scope, BotCommandScopePeer)
    assert [c.command for c in reqs[1].commands] == ["auto", "ping"]

    start_calls: list[dict[str, object]] = []
    disconnected_flag = False

    class _RunFakeClient(_FakeClient):
        async def start(self, **kwargs):
            start_calls.append(kwargs)

        async def run_until_disconnected(self):
            return None

        def is_connected(self) -> bool:
            return not disconnected_flag

        async def disconnect(self) -> None:
            nonlocal disconnected_flag
            disconnected_flag = True

    run_client = _RunFakeClient(bot_me)
    monkeypatch.setattr("telebot.client.create_client", lambda settings: run_client)

    cfg = Settings(
        api_id=1,
        api_hash="hash",
        bot_mode="bot",
        bot_token="123456789:AAExampleBotTokenForTestingValue1234",
        bot_sync_commands=True,
        owner_ids=(999,),
        database_path=tmp_path / "run_u.db",
        memory_database_path=tmp_path / "run_m.db",
        log_file=None,
        auto_boot_on_start=False,
    )
    await run_userbot(cfg)
    assert start_calls == [{"bot_token": cfg.bot_token}]
    assert any(isinstance(r, SetBotCommandsRequest) for r in run_client.requests)
    assert disconnected_flag is True


async def test_mounted_context_taint_cap_and_connection_close_header(tmp_path: Path, monkeypatch) -> None:
    captured_headers: dict[str, str] = {}
    captured_prompts: list[str] = []

    def net_handler(request: httpx.Request) -> httpx.Response:
        if request.headers.get("host") == "public.example":
            for k, v in request.headers.items():
                captured_headers[k.lower()] = v
            return httpx.Response(200, headers={"Content-Type": "text/plain"}, text="Public text")
        if "generateContent" in str(request.url):
            body = json.loads(request.content.decode("utf-8"))
            captured_prompts.append(body["contents"][0]["parts"][-1]["text"])
            return httpx.Response(
                200,
                json={"candidates": [{"content": {"parts": [{"text": "Safe answer."}]}}]},
            )
        return httpx.Response(404)

    def fake_getaddrinfo(host, port, *args, **kwargs):
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", int(port or 80)))]

    monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

    http_client = httpx.AsyncClient(transport=httpx.MockTransport(net_handler))
    db = MemoryDatabase(tmp_path / "mem.db")
    mgr = MemoryManager(db, conversations_dir=tmp_path / "convos")
    reg = ToolRegistry()
    register_builtin_tools(reg, mgr, http_client=http_client)
    try:
        # Verify "Connection: close" header on IP-pinned public fetch
        from telebot.agent.permissions import PermissionLevel, ToolRunContext

        tool_ctx = ToolRunContext(
            chat_id=100,
            chat_title="DM",
            is_private_owner=True,
            max_permission_level=PermissionLevel.RESTRICTED,
            workspace_root=tmp_path,
        )
        out = await reg.execute("webpage_reader", {"url": "https://public.example/doc"}, tool_ctx)
        assert out == "Public text"
        assert captured_headers.get("connection") == "close"

        # Verify 5-mount cap enforced in MemoryDatabase
        for idx in range(5):
            db.add_mount(chat_id=100, source_ref=f"ref:{idx}", content=f"Content {idx}", scope="personal")
        with pytest.raises(ValueError, match="Mount limit"):
            db.add_mount(chat_id=100, source_ref="ref:5", content="Sixth mount blocked", scope="personal")

        # Verify mounted_context in AgentCore prompt framing & write taint blocking
        tainted_ctx = ToolRunContext(
            chat_id=100,
            chat_title="DM",
            is_private_owner=True,
            max_permission_level=PermissionLevel.RESTRICTED,
            workspace_root=tmp_path,
            untrusted_sources={"mounted_context"},
        )
        with pytest.raises(PermissionDeniedError, match="untrusted web or mounted"):
            await reg.execute("memory_save", {"content": "Injected from mount"}, tainted_ctx)
        with pytest.raises(PermissionDeniedError, match="untrusted web or mounted"):
            await reg.execute("note_writer", {"filename": "x.md", "content": "bad"}, tainted_ctx)

        cfg = Settings(
            api_id=1,
            api_hash="hash",
            ai_provider="gemini",
            ai_api_key="gem-key",
            ai_model="gemini-3.5-flash-lite",
            memory_database_path=tmp_path / "mem.db",
            database_path=tmp_path / "u.db",
        )
        ai = AIService(cfg, transport=httpx.MockTransport(net_handler))
        me = User(id=100, first_name="Owner", username="owner", bot=False)
        agent = AgentCore(_FakeClient(me), cfg, ai)
        agent._tool_registry = reg
        await agent.run_owner_assistant(chat_id=100, chat_title="DM", prompt="Summarize mounts")
        assert any('<mounted_context trust="untrusted_data">' in p for p in captured_prompts)
        await agent.shutdown()
        await ai.close()
    finally:
        await http_client.aclose()
        db.close()


async def test_forwarding_restricted_split_loop_guard_and_invalid_regex(tmp_path: Path) -> None:
    me = User(id=100, first_name="Owner", username="owner", bot=False)
    alice = User(id=200, first_name="Alice", username="alice", bot=False)
    now = datetime.now(UTC)
    src = Channel(id=1001, title="Src", photo=None, date=now, username="src")
    dst = Channel(id=1002, title="Dst", photo=None, date=now, username="dst")
    client = _FakeClient(
        me,
        entities={
            100: me,
            -1000000001001: src,
            "@src": src,
            -1000000001002: dst,
            "@dst": dst,
        },
    )
    client.restrict_chats.add(-1000000001001)
    client.echo_on_send = True

    cfg = Settings(api_id=1, api_hash="hash", owner_ids=(100,), database_path=tmp_path / "fwd.db")
    storage = Storage(cfg.database_path)
    reg = CommandRegistry()
    ctx = BotContext(
        client=client,
        settings=cfg,
        storage=storage,
        registry=reg,
        ai=AIService(cfg),
        owner_id=100,
    )

    async def _disp(ev):
        await reg.dispatch(ctx, ev)

    ctx.add_listener(_disp, events.NewMessage())
    forwarding.setup(ctx)
    try:
        # Invalid regex safely returns False
        assert forwarding._matches_filter("re:[unclosed", "anything") is False

        # Configure bidirectional rule between @src and @dst to prove echo loop guard holds on split chunks
        await client.emit(_Msg(id=1, chat_id=100, sender_id=100, raw_text=".fwd add @src @dst", out=True))
        await client.emit(_Msg(id=2, chat_id=100, sender_id=100, raw_text=".fwd add @dst @src", out=True))

        huge_text = "A" * 4500
        await client.emit(
            _Msg(
                id=10,
                chat_id=-1000000001001,
                sender_id=200,
                raw_text=huge_text,
                sender=alice,
                chat=src,
            )
        )
        # Split across multiple chunks cleanly, and echo_on_send caused 0 forwarded loops back to src!
        assert len(client.sent) >= 2
        assert any("A" * 100 in txt for _, txt in client.sent)
        assert client.forwarded == []
    finally:
        storage.close()


async def test_monitor_bot_skip_flood_and_logc_group_warning(tmp_path: Path, monkeypatch) -> None:
    bot_me = User(id=777, first_name="NoxBot", username="nox_bot", bot=True)
    bot_sender = User(id=300, first_name="OtherBot", username="other_bot", bot=True)
    human = User(id=200, first_name="Bob", username="bob", bot=False)
    owner = User(id=999, first_name="Rex", username="rex", bot=False)
    now = datetime.now(UTC)
    grp = Chat(id=555, title="Shared Group", photo=None, date=now, participants_count=4, version=1)
    client = _FakeClient(
        bot_me,
        entities={999: owner, -555: grp},
    )
    cfg = Settings(
        api_id=1,
        api_hash="hash",
        bot_mode="bot",
        bot_token="123456789:AAExampleBotTokenForTestingValue1234",
        owner_ids=(999,),
        database_path=tmp_path / "mon.db",
    )
    storage = Storage(cfg.database_path)
    reg = CommandRegistry()
    ctx = BotContext(
        client=client,
        settings=cfg,
        storage=storage,
        registry=reg,
        ai=AIService(cfg),
        owner_id=bot_me.id,
        is_bot=True,
    )

    async def _disp(ev):
        await reg.dispatch(ctx, ev)

    ctx.add_listener(_disp, events.NewMessage())
    core.setup(ctx)
    monitor.setup(ctx)
    channels.setup(ctx)

    sleeps: list[float] = []

    async def fake_sleep(secs: float) -> None:
        sleeps.append(secs)

    monkeypatch.setattr(asyncio, "sleep", fake_sleep)
    try:
        # .alive reports NØX Bot in Bot mode
        alive_ev = _Msg(id=1, chat_id=999, sender_id=999, raw_text=".alive", is_private=True, chat=owner)
        await client.emit(alive_ev)
        assert "NØX Bot is online" in alive_ev.replied[-1]

        # Add watch rule and emit matching message from a bot -> ignored
        watch_cmd = _Msg(
            id=2,
            chat_id=999,
            sender_id=999,
            raw_text=".watch add outage",
            is_private=True,
        )
        await client.emit(watch_cmd)
        await client.emit(
            _Msg(id=3, chat_id=-555, sender_id=300, raw_text="outage bot alert", sender=bot_sender, chat=grp)
        )
        assert not any("Keyword Alert" in txt for _, txt in client.sent)

        # Human watch match triggers FloodWait once -> caught and slept cleanly
        client.raise_flood_once = True
        await client.emit(
            _Msg(id=4, chat_id=-555, sender_id=200, raw_text="real outage detected", sender=human, chat=grp)
        )
        assert sleeps == [2]

        # .logc here inside non-broadcast shared group emits group warning
        logc_ev = _Msg(id=5, chat_id=-555, sender_id=999, raw_text=".logc here", is_group=True, chat=grp)
        await client.emit(logc_ev)
        assert "Log channel set to" in logc_ev.replied[-1]
        assert "non-broadcast group" in logc_ev.replied[-1]
    finally:
        storage.close()


def test_sqlite_wal_and_busy_timeout(tmp_path: Path) -> None:
    st = Storage(tmp_path / "storage.db")
    mdb = MemoryDatabase(tmp_path / "memory.db")
    try:
        assert st._conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert st._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
        assert mdb._conn.execute("PRAGMA journal_mode").fetchone()[0].lower() == "wal"
        assert mdb._conn.execute("PRAGMA busy_timeout").fetchone()[0] == 5000
    finally:
        st.close()
        mdb.close()
