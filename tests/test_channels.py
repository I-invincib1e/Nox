"""Tests for .logc (log channel) and .gactive (active group) commands."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

from telethon import events
from telethon.tl.types import Channel, Chat, ChatPhotoEmpty, User

from telebot.agent.core import AgentCore
from telebot.commands import BotContext, CommandRegistry
from telebot.config import Settings
from telebot.plugins_loader import load_plugins
from telebot.services.ai import AIService
from telebot.storage import Storage


@dataclass
class FakeChannelMsg:
    id: int
    chat_id: int
    sender_id: int | None
    raw_text: str = ""
    out: bool = False
    is_private: bool = False
    is_group: bool = False
    is_channel: bool = False
    sender: object | None = None
    chat: object | None = None
    edited: list[str] = field(default_factory=list)
    replied: list[str] = field(default_factory=list)
    responded: list[str] = field(default_factory=list)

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


class FakeTelegram:
    def __init__(self, me: User, entities: dict[int | str, object]) -> None:
        self.me = me
        self.entities = entities
        self.handlers: list[tuple[object, object]] = []
        self.sent: list[tuple[int, str]] = []
        self.fail_send_for: set[int] = set()

    def add_event_handler(self, handler, builder) -> None:
        self.handlers.append((handler, builder))

    async def get_me(self) -> User:
        return self.me

    async def get_entity(self, lookup: int | str):
        if lookup in self.entities:
            return self.entities[lookup]
        raise KeyError(f"Unknown entity {lookup!r}")

    async def send_message(self, target: int, text: str) -> None:
        if target in self.fail_send_for:
            raise PermissionError("ChatWriteForbidden")
        self.sent.append((target, text))

    async def emit(self, event: FakeChannelMsg) -> None:
        for handler, _ in self.handlers:
            await handler(event)


def _setup_ctx(tmp_path: Path):
    now = datetime.now(UTC)
    me = User(id=100, first_name="Owner", username="owner", bot=False)
    alice = User(id=200, first_name="Alice", username="alice", bot=False)
    log_chan = Channel(
        id=9001, title="NØX Logs", photo=ChatPhotoEmpty(), date=now, username="noxlogs", creator=True
    )
    readonly_chan = Channel(id=9002, title="ReadOnly", photo=ChatPhotoEmpty(), date=now, username="readonly")
    dev_group = Chat(id=777, title="Dev Group", photo=None, date=now, participants_count=4, version=1)

    env_file = tmp_path / ".env"
    env_file.write_text(
        "API_ID=123\n"
        "API_HASH=abc\n"
        f"DATABASE_PATH={tmp_path / 'bot.db'}\n"
        f"MEMORY_DATABASE_PATH={tmp_path / 'memory.db'}\n",
        encoding="utf-8",
    )
    settings = Settings.from_env(env_file)
    entities: dict[int | str, object] = {
        100: me,
        200: alice,
        -1000000009001: log_chan,
        "@noxlogs": log_chan,
        -1000000009002: readonly_chan,
        -777: dev_group,
    }
    client = FakeTelegram(me, entities)
    client.fail_send_for.add(-1000000009002)
    storage = Storage(settings.database_path)
    ai = AIService(settings)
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
    agent._log_callback = ctx.emit_log

    async def _dispatch(ev) -> None:
        await registry.dispatch(ctx, ev)

    ctx.add_listener(_dispatch, events.NewMessage())
    load_plugins(ctx)
    return ctx, client, me, alice, log_chan, dev_group, env_file


async def test_logc_set_status_error_and_off(tmp_path: Path) -> None:
    ctx, client, me, alice, log_chan, _, _ = _setup_ctx(tmp_path)
    try:
        # Initially unset
        status_ev = FakeChannelMsg(
            id=1, chat_id=100, sender_id=100, raw_text=".logc", out=True, is_private=True, chat=me
        )
        await client.emit(status_ev)
        assert "No log channel configured" in status_ev.edited[-1]

        # Non-owner cannot set log channel
        unauth_ev = FakeChannelMsg(
            id=2,
            chat_id=200,
            sender_id=200,
            raw_text=".logc -1000000009001",
            out=False,
            is_private=True,
            sender=alice,
        )
        await client.emit(unauth_ev)
        assert ctx.storage.get_log_chat() is None

        # Read-only channel rejected and not persisted
        bad_ev = FakeChannelMsg(
            id=3,
            chat_id=100,
            sender_id=100,
            raw_text=".logc -1000000009002",
            out=True,
            is_private=True,
            chat=me,
        )
        await client.emit(bad_ev)
        assert "Cannot post" in bad_ev.edited[-1]
        assert ctx.storage.get_log_chat() is None

        # Valid log channel persisted & receives test ping + subsequent logs
        ok_ev = FakeChannelMsg(
            id=4,
            chat_id=100,
            sender_id=100,
            raw_text=".logc -1000000009001",
            out=True,
            is_private=True,
            chat=me,
        )
        await client.emit(ok_ev)
        assert "Log channel set to" in ok_ev.edited[-1]
        assert ctx.storage.get_log_chat() == (-1000000009001, "NØX Logs")
        assert any(cid == -1000000009001 and "Log channel linked" in msg for cid, msg in client.sent)

        # /auto on logs to log channel
        auto_on = FakeChannelMsg(
            id=5, chat_id=100, sender_id=100, raw_text="/auto on", out=True, is_private=True, chat=me
        )
        await client.emit(auto_on)
        assert any(cid == -1000000009001 and "Autonomy ON" in msg for cid, msg in client.sent)

        # Disable log channel
        off_ev = FakeChannelMsg(
            id=6, chat_id=100, sender_id=100, raw_text=".logc off", out=True, is_private=True, chat=me
        )
        await client.emit(off_ev)
        assert "Cleared log channel" in off_ev.edited[-1]
        assert ctx.storage.get_log_chat() is None
    finally:
        await ctx.agent.shutdown()
        await ctx.ai.close()
        ctx.storage.close()


async def test_gactive_enable_participants_off_clear_and_list(tmp_path: Path) -> None:
    ctx, client, me, _, _, dev_group, env_file = _setup_ctx(tmp_path)
    try:
        # Reject non-group user ID
        bad_id = FakeChannelMsg(
            id=1, chat_id=100, sender_id=100, raw_text=".gactive 200", out=True, is_private=True, chat=me
        )
        await client.emit(bad_id)
        assert "not a group/supergroup" in bad_id.edited[-1]

        # Enable group by ID without participant IDs -> unrestricted participants
        no_users = FakeChannelMsg(
            id=2, chat_id=100, sender_id=100, raw_text=".gactive -777", out=True, is_private=True, chat=me
        )
        await client.emit(no_users)
        assert "Active group enabled" in no_users.edited[-1]
        assert "unrestricted" in no_users.edited[-1]
        assert ctx.agent.controller.get_group(-777).enabled is True

        # Enable group with participant user IDs -> persists AUTO_AI_AUTHORIZED_PARTICIPANTS
        with_users = FakeChannelMsg(
            id=3,
            chat_id=100,
            sender_id=100,
            raw_text=".gactive -777 200,201",
            out=True,
            is_private=True,
            chat=me,
        )
        await client.emit(with_users)
        assert "Authorized participants in group:** `2`" in with_users.edited[-1]
        assert (-777, 200) in ctx.settings.auto_ai_authorized_participants
        assert (-777, 201) in ctx.settings.auto_ai_authorized_participants
        env_text = env_file.read_text(encoding="utf-8")
        assert "-777:200,-777:201" in env_text

        # List shows active group and participant count
        list_ev = FakeChannelMsg(
            id=4, chat_id=100, sender_id=100, raw_text=".gactive list", out=True, is_private=True, chat=me
        )
        await client.emit(list_ev)
        assert "Dev Group" in list_ev.edited[-1]
        assert "authorized participants: `2`" in list_ev.edited[-1]

        # .gactive here off inside group disables group
        here_off = FakeChannelMsg(
            id=5,
            chat_id=-777,
            sender_id=100,
            raw_text=".gactive here off",
            out=True,
            is_group=True,
            chat=dev_group,
        )
        await client.emit(here_off)
        assert "set to **OFF**" in here_off.edited[-1]
        assert ctx.agent.controller.get_group(-777).enabled is False

        # .gactive clear -777 clears authorized participant pairs from settings & .env
        clear_ev = FakeChannelMsg(
            id=6,
            chat_id=100,
            sender_id=100,
            raw_text=".gactive clear -777",
            out=True,
            is_private=True,
            chat=me,
        )
        await client.emit(clear_ev)
        assert "cleared `2` authorized participant(s)" in clear_ev.edited[-1]
        assert ctx.settings.auto_ai_authorized_participants == frozenset()
    finally:
        await ctx.agent.shutdown()
        await ctx.ai.close()
        ctx.storage.close()


async def test_commands_work_directly_inside_owned_log_channel(tmp_path: Path) -> None:
    ctx, client, me, _, log_chan, _, _ = _setup_ctx(tmp_path)
    try:
        # `.logc here` inside an owned broadcast channel (even out=False, sender_id=None) links it.
        link_here = FakeChannelMsg(
            id=10,
            chat_id=-1000000009001,
            sender_id=None,
            raw_text=".logc here",
            out=False,
            is_channel=True,
            is_group=False,
            chat=log_chan,
        )
        await client.emit(link_here)
        assert ctx.storage.get_log_chat() == (-1000000009001, "NØX Logs")
        assert "Log channel set to" in link_here.replied[-1]

        # Subsequent control commands (like /health static and /model) work inside that log channel too
        health_ev = FakeChannelMsg(
            id=11,
            chat_id=-1000000009001,
            sender_id=None,
            raw_text="/health static",
            out=False,
            is_channel=True,
            is_group=False,
            chat=log_chan,
        )
        await client.emit(health_ev)
        assert "NØX // VITAL SIGNS" in health_ev.replied[-1]

        model_ev = FakeChannelMsg(
            id=12,
            chat_id=-1000000009001,
            sender_id=None,
            raw_text="/model",
            out=True,
            is_channel=True,
            is_group=False,
            chat=log_chan,
        )
        await client.emit(model_ev)
        assert "AI Model Configuration" in model_ev.edited[-1]
    finally:
        await ctx.agent.shutdown()
        await ctx.ai.close()
        ctx.storage.close()


async def test_anonymous_admin_supergroup_log_channel(tmp_path: Path) -> None:
    ctx, client, me, _, _, _, _ = _setup_ctx(tmp_path)
    anon_group = Channel(
        id=2077003632,
        title="KINETIC HERE",
        photo=ChatPhotoEmpty(),
        date=datetime.now(UTC),
        megagroup=True,
        creator=True,
    )
    group_peer_id = -1002077003632
    client.entities[group_peer_id] = anon_group
    try:
        # Anonymous admin runs `.logc here` inside supergroup (sender_id == group_peer_id, out=False)
        ev = FakeChannelMsg(
            id=20,
            chat_id=group_peer_id,
            sender_id=group_peer_id,
            raw_text=".logc here",
            out=False,
            is_channel=True,
            is_group=True,
            chat=anon_group,
        )
        await client.emit(ev)
        assert ctx.storage.get_log_chat() == (group_peer_id, "KINETIC HERE")
        assert "Log channel set to" in ev.replied[-1]

        # Subsequent `.ping` and `/health static` as anonymous admin work inside that log group
        ping_ev = FakeChannelMsg(
            id=21,
            chat_id=group_peer_id,
            sender_id=group_peer_id,
            raw_text=".ping",
            out=True,
            is_channel=True,
            is_group=True,
            chat=anon_group,
        )
        await client.emit(ping_ev)
        assert "Pong!" in ping_ev.edited[-1]

        health_ev = FakeChannelMsg(
            id=22,
            chat_id=group_peer_id,
            sender_id=group_peer_id,
            raw_text="/health static",
            out=False,
            is_channel=True,
            is_group=True,
            chat=anon_group,
        )
        await client.emit(health_ev)
        assert "NØX // VITAL SIGNS" in health_ev.replied[-1]
    finally:
        await ctx.agent.shutdown()
        await ctx.ai.close()
        ctx.storage.close()
