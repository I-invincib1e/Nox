"""AFK mode plugin: .afk / .unafk with automatic replies to DMs and mentions."""

from __future__ import annotations

import asyncio
import logging
import time
from datetime import UTC, datetime

from telethon import events
from telethon.errors import FloodWaitError, RPCError

from telebot.commands import BotContext
from telebot.utils.telegram import edit_or_reply

logger = logging.getLogger(__name__)


def _human_elapsed(since: datetime | None) -> str:
    if since is None:
        return "just now"
    seconds = max(0, int((datetime.now(UTC) - since).total_seconds()))
    hours, rem = divmod(seconds, 3600)
    minutes, secs = divmod(rem, 60)
    if hours:
        return f"{hours}h {minutes}m {secs}s"
    if minutes:
        return f"{minutes}m {secs}s"
    return f"{secs}s"


def setup(ctx: BotContext) -> None:
    prefix = ctx.settings.command_prefix
    last_replied_at: dict[int, float] = {}

    @ctx.command(
        "afk",
        category="Core",
        description="Enable AFK mode with an optional reason.",
        usage=f"{prefix}afk [reason]",
    )
    async def cmd_afk(ctx: BotContext, event, args: str) -> None:
        last_replied_at.clear()
        state = ctx.storage.set_afk(True, args)
        logger.info("AFK enabled (reason=%r).", state.reason)
        reason_line = f"\n**Reason:** {state.reason}" if state.reason else ""
        await edit_or_reply(event, f"**AFK enabled.**{reason_line}")

    @ctx.command(
        "unafk",
        category="Core",
        description="Disable AFK mode.",
        usage=f"{prefix}unafk",
    )
    async def cmd_unafk(ctx: BotContext, event, args: str) -> None:
        current = ctx.storage.get_afk()
        if not current.enabled:
            await edit_or_reply(event, "AFK is already off.")
            return
        elapsed = _human_elapsed(current.since)
        ctx.storage.set_afk(False, "")
        last_replied_at.clear()
        logger.info("AFK disabled manually (was away for %s).", elapsed)
        await edit_or_reply(event, f"**AFK disabled** (was away for `{elapsed}`).")

    async def on_outgoing_message(event) -> None:
        if not ctx.settings.afk_auto_clear:
            return
        if ctx.is_command_text(getattr(event, "raw_text", None)):
            return
        state = ctx.storage.get_afk()
        if state.enabled:
            ctx.storage.set_afk(False, "")
            last_replied_at.clear()
            logger.info("AFK automatically cleared after outgoing message.")

    async def on_incoming_message(event) -> None:
        state = ctx.storage.get_afk()
        if not state.enabled:
            return
        if getattr(event, "sender_id", None) == 777000:
            return

        is_private = bool(getattr(event, "is_private", False))
        is_mentioned = bool(getattr(event, "mentioned", False))
        if not (is_private or is_mentioned):
            return

        sender = await event.get_sender()
        if getattr(sender, "bot", False):
            return

        chat_id = event.chat_id
        now = time.monotonic()
        cooldown = ctx.settings.afk_cooldown_seconds
        last = last_replied_at.get(chat_id)
        if last is not None and (now - last) < cooldown:
            return

        if len(last_replied_at) >= 500:
            cutoff = now - max(cooldown, 60.0)
            stale_keys = [cid for cid, ts in last_replied_at.items() if ts < cutoff]
            for cid in stale_keys:
                last_replied_at.pop(cid, None)
            while len(last_replied_at) >= 500:
                oldest_key = next(iter(last_replied_at))
                last_replied_at.pop(oldest_key, None)

        last_replied_at[chat_id] = now
        away_for = _human_elapsed(state.since)
        reason_part = f"\n**Reason:** {state.reason}" if state.reason else ""
        try:
            await event.reply(f"I'm currently AFK (since `{away_for}` ago).{reason_part}")
        except FloodWaitError as exc:
            await asyncio.sleep(min(int(getattr(exc, "seconds", 1)) + 1, 60))
        except RPCError:
            pass
        logger.info(
            "AFK auto-reply sent | chat=%s | sender=%s | private=%s | away=%s",
            chat_id,
            getattr(event, "sender_id", None),
            is_private,
            away_for,
        )

    ctx.add_listener(on_outgoing_message, events.NewMessage(outgoing=True))
    ctx.add_listener(on_incoming_message, events.NewMessage(incoming=True))
