"""Tests for CommandRegistry parsing, authorization, and error isolation."""

from __future__ import annotations

from types import SimpleNamespace

import pytest

from telebot.commands import BotContext, CommandRegistry, CommandSpec
from telebot.config import Settings
from telebot.services.ai import AIService
from telebot.storage import Storage


def _make_ctx(tmp_path, *, owner_ids: tuple[int, ...] = ()) -> BotContext:
    settings = Settings(api_id=1, api_hash="hash", database_path=tmp_path / "db.sqlite", owner_ids=owner_ids)
    storage = Storage(settings.database_path)
    ctx = BotContext(
        client=SimpleNamespace(),
        settings=settings,
        storage=storage,
        registry=CommandRegistry(),
        ai=AIService(settings),
        owner_id=100,
    )
    return ctx


async def test_parse_and_dispatch(tmp_path) -> None:
    ctx = _make_ctx(tmp_path, owner_ids=(999,))
    calls: list[str] = []

    async def handler(c, event, args: str) -> None:
        calls.append(args)

    ctx.registry.register(
        CommandSpec(name="sum", handler=handler, aliases=("summarize",))
    )

    assert ctx.registry.parse(".sum 20 --me", ".") is not None
    assert ctx.registry.parse(".summarize 10", ".") is not None
    assert ctx.registry.parse(".summary", ".") is None
    assert ctx.registry.parse(". sum", ".") is None

    unauth_event = SimpleNamespace(out=False, sender_id=123, raw_text=".sum 5")
    assert await ctx.registry.dispatch(ctx, unauth_event) is False

    owner_event = SimpleNamespace(out=False, sender_id=999, chat_id=999, is_private=True, raw_text=".summarize 15")
    assert await ctx.registry.dispatch(ctx, owner_event) is True
    assert calls == ["15"]

    await ctx.ai.close()
    ctx.storage.close()


async def test_failing_command_replies_without_crashing(tmp_path) -> None:
    ctx = _make_ctx(tmp_path)
    edited: list[str] = []

    async def boom(c, event, args: str) -> None:
        raise RuntimeError("kaboom")

    async def fake_edit(text: str, parse_mode=None) -> None:
        edited.append(text)

    ctx.registry.register(CommandSpec(name="boom", handler=boom))
    event = SimpleNamespace(out=True, sender_id=100, raw_text=".boom", edit=fake_edit)

    handled = await ctx.registry.dispatch(ctx, event)
    assert handled is True
    assert len(edited) == 1
    assert "kaboom" in edited[0]

    await ctx.ai.close()
    ctx.storage.close()


def test_duplicate_command_or_alias_rejected() -> None:
    reg = CommandRegistry()

    async def noop(c, e, a: str) -> None:
        return None

    reg.register(CommandSpec(name="ping", handler=noop, aliases=("p",)))
    with pytest.raises(ValueError, match="Duplicate"):
        reg.register(CommandSpec(name="p", handler=noop))


async def test_multi_prefix_and_strict_owner_only(tmp_path) -> None:
    ctx = _make_ctx(tmp_path, owner_ids=(999,))
    hits: list[str] = []

    @ctx.command("boot", owner_only=True)
    async def cmd_boot(c, e, a: str) -> None:
        hits.append("boot")

    assert ctx.registry.parse("/boot", ctx.settings.command_prefixes) is not None
    assert ctx.registry.parse(".boot", ctx.settings.command_prefixes) is not None

    # Trusted operators can administer from their direct DM, never from a group.
    group_ev = SimpleNamespace(out=False, sender_id=999, chat_id=-42, is_group=True, raw_text="/boot")
    assert await ctx.registry.dispatch(ctx, group_ev) is False
    other_owner_ev = SimpleNamespace(out=False, sender_id=999, chat_id=999, is_private=True, raw_text="/boot")
    assert await ctx.registry.dispatch(ctx, other_owner_ev) is True
    spoof_ev = SimpleNamespace(out=True, sender_id=123, raw_text="/boot")
    assert await ctx.registry.dispatch(ctx, spoof_ev) is False

    self_ev = SimpleNamespace(out=True, sender_id=100, raw_text="/boot")
    assert await ctx.registry.dispatch(ctx, self_ev) is True
    assert hits == ["boot", "boot"]

    await ctx.ai.close()
    ctx.storage.close()


def test_private_control_boundary() -> None:
    check = CommandRegistry.is_private_control_chat
    assert check(SimpleNamespace(out=True, sender_id=100, chat_id=100, is_private=True), (999,), 100)
    assert check(SimpleNamespace(out=False, sender_id=999, chat_id=999, is_private=True), (999,), 100)
    assert not check(SimpleNamespace(out=True, sender_id=100, chat_id=200, is_private=True), (999,), 100)
    assert not check(SimpleNamespace(out=True, sender_id=100, chat_id=-42, is_group=True), (999,), 100)
    assert not check(SimpleNamespace(out=False, sender_id=200, chat_id=200, is_private=True), (999,), 100)
    assert not CommandRegistry.is_authorized(SimpleNamespace(out=True, sender_id=100), (), authenticated_owner_id=None)

    # Broadcast channel posts owned by the user (sender_id None or channel_id) work when out=True or inside log_chat_id
    assert CommandRegistry.is_authorized(
        SimpleNamespace(out=True, sender_id=None, chat_id=-100999, is_channel=True, is_group=False),
        (),
        authenticated_owner_id=100,
    )
    assert check(
        SimpleNamespace(
            out=False,
            sender_id=None,
            chat_id=-100999,
            is_channel=True,
            is_group=False,
            chat=SimpleNamespace(creator=True),
        ),
        (),
        100,
        log_chat_id=-100999,
    )
    # Non-creator broadcast channel with out=False is rejected
    assert not CommandRegistry.is_authorized(
        SimpleNamespace(
            out=False,
            sender_id=None,
            chat_id=-100999,
            is_channel=True,
            is_group=False,
            chat=SimpleNamespace(creator=False),
        ),
        (),
        authenticated_owner_id=100,
        log_chat_id=-100999,
    )

    # Anonymous admin in a supergroup (sender_id == chat_id or None, is_group=True)
    assert CommandRegistry.is_authorized(
        SimpleNamespace(
            out=True,
            sender_id=-1002077003632,
            chat_id=-1002077003632,
            is_channel=True,
            is_group=True,
        ),
        (),
        authenticated_owner_id=100,
    )
    assert check(
        SimpleNamespace(
            out=False,
            sender_id=-1002077003632,
            chat_id=-1002077003632,
            is_channel=True,
            is_group=True,
            chat=SimpleNamespace(creator=True),
        ),
        (),
        100,
        log_chat_id=-1002077003632,
    )
