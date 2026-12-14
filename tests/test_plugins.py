"""Integration tests for core, afk, forwarding, monitor, and ai_assistant plugins."""

from __future__ import annotations

from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path
from types import SimpleNamespace

import httpx
from telethon import events
from telethon.errors import ChatForwardsRestrictedError
from telethon.tl.types import Channel, ChatPhotoEmpty, User

from telebot.commands import BotContext, CommandRegistry
from telebot.config import Settings
from telebot.plugins_loader import load_plugins
from telebot.services.ai import AIService
from telebot.storage import Storage


@dataclass
class FakeMessage:
    id: int
    chat_id: int
    sender_id: int
    raw_text: str = ""
    out: bool = False
    is_private: bool = False
    is_group: bool = False
    is_channel: bool = False
    mentioned: bool = False
    is_reply: bool = False
    sender: object | None = None
    chat: object | None = None
    reply_msg: FakeMessage | None = None
    photo: object | None = None
    media: object | None = None
    edited: list[str] = field(default_factory=list)
    replied: list[str] = field(default_factory=list)
    responded: list[str] = field(default_factory=list)
    deleted: bool = False

    @property
    def message(self) -> FakeMessage:
        return self

    async def get_sender(self):
        return self.sender

    async def get_chat(self):
        return self.chat

    async def get_reply_message(self):
        return self.reply_msg

    async def edit(self, text: str, parse_mode=None) -> None:
        self.edited.append(text)

    async def reply(self, text: str, parse_mode=None) -> None:
        self.replied.append(text)

    async def respond(self, text: str, parse_mode=None) -> None:
        self.responded.append(text)

    async def delete(self) -> None:
        self.deleted = True


class FakeClient:
    def __init__(self, me: User, entities: dict[int | str, object]) -> None:
        self.me = me
        self.entities = entities
        self.handlers: list[tuple[object, object]] = []
        self.forwarded: list[tuple[int, int]] = []
        self.sent_messages: list[tuple[object, str]] = []
        self.iter_history: dict[int, list[FakeMessage]] = {}
        self.restrict_forwards_for: set[int] = set()
        self._next_id = 5000

    def add_event_handler(self, handler, event_builder) -> None:
        self.handlers.append((handler, event_builder))

    async def get_me(self) -> User:
        return self.me

    async def get_entity(self, lookup: int | str):
        if lookup in self.entities:
            return self.entities[lookup]
        raise KeyError(f"Unknown entity {lookup!r}")

    async def forward_messages(self, target: int, msg: FakeMessage):
        if msg.chat_id in self.restrict_forwards_for:
            raise ChatForwardsRestrictedError(request=None)
        self._next_id += 1
        self.forwarded.append((target, msg.id))
        return SimpleNamespace(id=self._next_id, chat_id=target)

    async def send_message(self, target: object, text: str):
        self._next_id += 1
        self.sent_messages.append((target, text))
        return SimpleNamespace(id=self._next_id, chat_id=target)

    async def iter_messages(self, chat_id: int, limit: int = 30):
        for msg in self.iter_history.get(chat_id, [])[:limit]:
            yield msg

    async def emit(self, event: FakeMessage) -> None:
        for handler, builder in self.handlers:
            if isinstance(builder, events.NewMessage):
                if builder.outgoing is True and not event.out:
                    continue
                if builder.incoming is True and event.out:
                    continue
            await handler(event)


def _build_env(tmp_path: Path, ai_reply: str = "Mock AI reply"):
    me = User(id=100, first_name="Owner", username="owner_user", bot=False)
    alice = User(id=200, first_name="Alice", username="alice", bot=False)
    bot_user = User(id=300, first_name="HelperBot", username="helper_bot", bot=True)
    now = datetime.now(UTC)
    source_chan = Channel(id=1001, title="Source News", photo=ChatPhotoEmpty(), date=now, username="srcnews")
    target_chan = Channel(
        id=1002, title="Target Archive", photo=ChatPhotoEmpty(), date=now, username="tgtarch"
    )

    entities: dict[int | str, object] = {
        100: me,
        200: alice,
        300: bot_user,
        -1000000001001: source_chan,
        "@srcnews": source_chan,
        -1000000001002: target_chan,
        "@tgtarch": target_chan,
    }
    client = FakeClient(me, entities)
    settings = Settings(
        api_id=1,
        api_hash="hash",
        database_path=tmp_path / "test.db",
        memory_database_path=tmp_path / "memory.db",
        workspace_root=tmp_path,
        afk_cooldown_seconds=300,
        ai_provider="openai",
        ai_api_key="sk-test",
        ai_autoreply_cooldown=60,
    )
    storage = Storage(settings.database_path)
    transport = httpx.MockTransport(
        lambda req: httpx.Response(200, json={"choices": [{"message": {"content": ai_reply}}]})
    )
    ai = AIService(settings, transport=transport)
    registry = CommandRegistry()
    ctx = BotContext(
        client=client, settings=settings, storage=storage, registry=registry, ai=ai, owner_id=me.id
    )

    async def _dispatcher(event) -> None:
        await registry.dispatch(ctx, event)

    ctx.add_listener(_dispatcher, events.NewMessage())
    loaded, failed = load_plugins(ctx)
    assert failed == {}
    assert len(loaded) >= 5
    return ctx, client, me, alice, bot_user, source_chan, target_chan


async def _close_env(ctx: BotContext) -> None:
    if ctx.agent is not None:
        await ctx.agent.shutdown()
    await ctx.ai.close()
    ctx.storage.close()


async def test_core_commands(tmp_path: Path) -> None:
    ctx, client, me, alice, _, _, _ = _build_env(tmp_path)
    try:
        ping_ev = FakeMessage(id=1, chat_id=200, sender_id=100, raw_text=".ping", out=True, chat=alice)
        await client.emit(ping_ev)
        assert len(ping_ev.edited) == 2
        assert "Pong!" in ping_ev.edited[-1]

        alive_ev = FakeMessage(id=2, chat_id=200, sender_id=100, raw_text=".alive", out=True, chat=alice)
        await client.emit(alive_ev)
        assert "Userbot is online" in alive_ev.edited[-1]

        help_ev = FakeMessage(id=3, chat_id=200, sender_id=100, raw_text=".help sum", out=True, chat=alice)
        await client.emit(help_ev)
        assert ".sum" in help_ev.edited[-1]

        replied = FakeMessage(id=9, chat_id=200, sender_id=200, raw_text="hi", sender=alice)
        id_ev = FakeMessage(
            id=4,
            chat_id=200,
            sender_id=100,
            raw_text=".id",
            out=True,
            chat=alice,
            is_reply=True,
            reply_msg=replied,
        )
        await client.emit(id_ev)
        assert "200" in id_ev.edited[-1]
        assert "Replied Message" in id_ev.edited[-1]
    finally:
        await _close_env(ctx)


async def test_afk_workflow_and_cooldown(tmp_path: Path) -> None:
    ctx, client, me, alice, bot_user, _, _ = _build_env(tmp_path)
    try:
        # Enable AFK; should NOT immediately auto-clear from the .afk command itself
        afk_cmd = FakeMessage(id=1, chat_id=100, sender_id=100, raw_text=".afk At gym", out=True, chat=me)
        await client.emit(afk_cmd)
        assert ctx.storage.get_afk().enabled is True
        assert "AFK enabled" in afk_cmd.edited[-1]

        # Bot message ignored
        bot_dm = FakeMessage(
            id=2, chat_id=300, sender_id=300, raw_text="hi", is_private=True, sender=bot_user
        )
        await client.emit(bot_dm)
        assert bot_dm.replied == []

        # Incoming DM from Alice gets one AFK reply, second triggers cooldown
        dm1 = FakeMessage(id=3, chat_id=200, sender_id=200, raw_text="ping?", is_private=True, sender=alice)
        dm2 = FakeMessage(id=4, chat_id=200, sender_id=200, raw_text="hello?", is_private=True, sender=alice)
        await client.emit(dm1)
        await client.emit(dm2)
        assert len(dm1.replied) == 1
        assert "At gym" in dm1.replied[0]
        assert dm2.replied == []

        # Outgoing command (.ping) does NOT clear AFK
        ping_cmd = FakeMessage(id=5, chat_id=100, sender_id=100, raw_text=".ping", out=True, chat=me)
        await client.emit(ping_cmd)
        assert ctx.storage.get_afk().enabled is True

        # Outgoing normal message auto-clears AFK
        normal_out = FakeMessage(id=6, chat_id=200, sender_id=100, raw_text="Back now!", out=True, chat=alice)
        await client.emit(normal_out)
        assert ctx.storage.get_afk().enabled is False
    finally:
        await _close_env(ctx)


async def test_forwarding_archiving_and_watch(tmp_path: Path) -> None:
    ctx, client, me, alice, _, source_chan, target_chan = _build_env(tmp_path)
    try:
        # Add forwarding rule with keyword filter
        fwd_add = FakeMessage(
            id=1,
            chat_id=100,
            sender_id=100,
            raw_text=".fwd add @srcnews @tgtarch urgent",
            out=True,
            chat=me,
        )
        await client.emit(fwd_add)
        assert "Forward rule `#1` added" in fwd_add.edited[-1]

        # Add archive rule for @srcnews -> local
        arch_add = FakeMessage(
            id=2,
            chat_id=100,
            sender_id=100,
            raw_text=".archive add @srcnews local",
            out=True,
            chat=me,
        )
        await client.emit(arch_add)
        assert "Archive rule `#1` active" in arch_add.edited[-1]

        # Add regex watch rule
        watch_add = FakeMessage(
            id=3,
            chat_id=100,
            sender_id=100,
            raw_text=r".watch add outage\s+#\d+ --regex",
            out=True,
            chat=me,
        )
        await client.emit(watch_add)
        assert "Watch rule `#1` added" in watch_add.edited[-1]

        # Non-matching message: archived locally, NOT forwarded, NO watch alert
        msg_normal = FakeMessage(
            id=10,
            chat_id=-1000000001001,
            sender_id=200,
            raw_text="Regular status update",
            sender=alice,
            chat=source_chan,
        )
        await client.emit(msg_normal)
        assert client.forwarded == []

        # Matching urgent + outage message: forwarded, archived, and watch alerted
        msg_urgent = FakeMessage(
            id=11,
            chat_id=-1000000001001,
            sender_id=200,
            raw_text="URGENT: outage #42 in EU cluster",
            sender=alice,
            chat=source_chan,
        )
        await client.emit(msg_urgent)
        assert client.forwarded == [(-1000000001002, 11)]
        assert any(target == 100 and "Keyword Alert" in text for target, text in client.sent_messages)

        # Restricted-forward fallback sends copied attribution message
        client.restrict_forwards_for.add(-1000000001001)
        msg_restricted = FakeMessage(
            id=12,
            chat_id=-1000000001001,
            sender_id=200,
            raw_text="URGENT restricted secret",
            sender=alice,
            chat=source_chan,
        )
        await client.emit(msg_restricted)
        assert any(
            target == -1000000001002 and "URGENT restricted secret" in text
            for target, text in client.sent_messages
        )

        # Search archived messages via .archive search
        arch_search = FakeMessage(
            id=13,
            chat_id=100,
            sender_id=100,
            raw_text=".archive search cluster",
            out=True,
            chat=me,
        )
        await client.emit(arch_search)
        assert "outage #42" in arch_search.edited[-1]
    finally:
        await _close_env(ctx)


async def test_ai_commands_and_autoreply(tmp_path: Path) -> None:
    ctx, client, me, alice, bot_user, _, _ = _build_env(tmp_path, ai_reply="Concise AI response")
    try:
        # .ai with reply context
        replied = FakeMessage(id=20, chat_id=200, sender_id=200, raw_text="Can we meet at 5?", sender=alice)
        ai_ev = FakeMessage(
            id=21,
            chat_id=100,
            sender_id=100,
            raw_text=".ai translate to Spanish",
            out=True,
            is_private=True,
            chat=me,
            is_reply=True,
            reply_msg=replied,
        )
        await client.emit(ai_ev)
        assert ai_ev.edited[-1] == "Concise AI response"

        # .sum --me sends summary to Saved Messages and deletes outgoing command
        client.iter_history[200] = [
            FakeMessage(id=1, chat_id=200, sender_id=200, raw_text="Hello!", sender=alice),
            FakeMessage(id=2, chat_id=200, sender_id=100, raw_text="Hi Alice", out=True, sender=me),
        ]
        sum_ev = FakeMessage(id=22, chat_id=200, sender_id=100, raw_text=".sum 10 --me", out=True, chat=alice)
        await client.emit(sum_ev)
        assert sum_ev.deleted is True
        assert any(target == "me" and "Concise AI response" in text for target, text in client.sent_messages)

        # Enable DM auto-reply
        ar_on = FakeMessage(id=23, chat_id=100, sender_id=100, raw_text=".autoreply dm on", out=True, chat=me)
        await client.emit(ar_on)
        assert "ON" in ar_on.edited[-1]

        # Incoming DM from Alice gets AI auto-reply; immediate second DM blocked by cooldown
        dm1 = FakeMessage(
            id=24, chat_id=200, sender_id=200, raw_text="Are you free?", is_private=True, sender=alice
        )
        dm2 = FakeMessage(
            id=25, chat_id=200, sender_id=200, raw_text="Ping again", is_private=True, sender=alice
        )
        await client.emit(dm1)
        await client.emit(dm2)
        assert dm1.replied == ["Concise AI response"]
        assert dm2.replied == []

        # Bot DM never triggers AI auto-reply
        bot_dm = FakeMessage(
            id=26, chat_id=300, sender_id=300, raw_text="Automated msg", is_private=True, sender=bot_user
        )
        await client.emit(bot_dm)
        assert bot_dm.replied == []
    finally:
        await _close_env(ctx)
