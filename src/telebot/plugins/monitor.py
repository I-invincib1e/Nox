"""Keyword and regex monitoring plugin: .watch."""

from __future__ import annotations

import asyncio
import logging
import re

from telethon import events
from telethon.errors import FloodWaitError, RPCError

from telebot.commands import BotContext
from telebot.storage import WatchRule
from telebot.utils.telegram import (
    edit_or_reply,
    format_display_name,
    message_link,
    resolve_chat,
    split_command_args,
    split_message,
)

logger = logging.getLogger(__name__)


def _matches_watch(rule: WatchRule, text: str) -> bool:
    if rule.is_regex:
        try:
            return bool(re.search(rule.pattern, text, re.IGNORECASE))
        except re.error:
            return False
    return rule.pattern.lower() in text.lower()


def setup(ctx: BotContext) -> None:
    prefix = ctx.settings.command_prefix
    cached_alert_target: tuple[str, int] | None = None

    async def _get_alert_target_id() -> int:
        nonlocal cached_alert_target
        target_raw = ctx.settings.alert_target
        if cached_alert_target is not None and cached_alert_target[0] == target_raw:
            return cached_alert_target[1]
        target_id, _ = await resolve_chat(
            ctx.client,
            target_raw,
            owner_ids=ctx.settings.owner_ids,
        )
        cached_alert_target = (target_raw, target_id)
        return target_id

    @ctx.command(
        "watch",
        category="Monitoring",
        description="Monitor incoming messages for keywords or regex and send alerts.",
        usage=(
            f"{prefix}watch add <keyword> [--here | --chat <chat>] [--regex] | "
            f"{prefix}watch list | {prefix}watch toggle <id> | {prefix}watch remove <id>"
        ),
    )
    async def cmd_watch(ctx: BotContext, event, args: str) -> None:
        tokens = split_command_args(args)
        sub = tokens[0].lower() if tokens else "list"

        if sub == "list":
            rules = ctx.storage.list_watch_rules()
            if not rules:
                await edit_or_reply(
                    event,
                    f"No watch rules configured. Add one with `{prefix}watch add <keyword>`.",
                )
                return
            lines = ["**Keyword Watch Rules**"]
            for rule in rules:
                status = "ON" if rule.enabled else "OFF"
                mode = "regex" if rule.is_regex else "text"
                lines.append(f"- `#{rule.id}` [{status}] `{rule.pattern}` ({mode}) in **{rule.chat_title}**")
            await edit_or_reply(event, "\n".join(lines))
            return

        if sub == "add":
            rest = tokens[1:]
            is_regex = False
            scope_chat_id: int | None = None
            scope_title = "All Chats"
            pattern_parts: list[str] = []

            idx = 0
            while idx < len(rest):
                tok = rest[idx]
                if tok == "--regex":
                    is_regex = True
                    idx += 1
                elif tok == "--here":
                    chat = await event.get_chat()
                    scope_chat_id = event.chat_id
                    scope_title = format_display_name(chat, fallback=str(event.chat_id))
                    idx += 1
                elif tok == "--chat":
                    if idx + 1 >= len(rest):
                        await edit_or_reply(event, "Missing value after `--chat`.")
                        return
                    scope_chat_id, scope_title = await resolve_chat(
                        ctx.client,
                        rest[idx + 1],
                        owner_ids=ctx.settings.owner_ids,
                    )
                    idx += 2
                else:
                    pattern_parts.append(tok)
                    idx += 1

            pattern = " ".join(pattern_parts).strip()
            if not pattern:
                await edit_or_reply(
                    event,
                    f"Usage: `{prefix}watch add <keyword> [--here | --chat <chat>] [--regex]`",
                )
                return
            if is_regex:
                try:
                    re.compile(pattern)
                except re.error as exc:
                    await edit_or_reply(event, f"Invalid regex pattern: `{exc}`")
                    return

            rule = ctx.storage.add_watch_rule(
                pattern, is_regex=is_regex, chat_id=scope_chat_id, chat_title=scope_title
            )
            mode = "regex" if rule.is_regex else "text"
            await edit_or_reply(
                event,
                f"**Watch rule `#{rule.id}` added:** `{rule.pattern}` ({mode}) in **{rule.chat_title}**",
            )
            return

        if sub in {"toggle", "remove", "rm", "del", "delete"}:
            try:
                rule_id = int(tokens[1]) if len(tokens) >= 2 else 0
            except ValueError:
                rule_id = 0
            if rule_id <= 0:
                await edit_or_reply(event, f"Usage: `{prefix}watch {sub} <rule_id>`")
                return
            if sub == "toggle":
                new_state = ctx.storage.toggle_watch_rule(rule_id)
                if new_state is None:
                    await edit_or_reply(event, f"Watch rule `#{rule_id}` not found.")
                else:
                    await edit_or_reply(
                        event, f"Watch rule `#{rule_id}` is now **{'ON' if new_state else 'OFF'}**."
                    )
                return
            deleted = ctx.storage.delete_watch_rule(rule_id)
            msg = f"Deleted watch rule `#{rule_id}`." if deleted else f"Watch rule `#{rule_id}` not found."
            await edit_or_reply(event, msg)
            return

        await edit_or_reply(event, f"Usage: `{prefix}watch <add|list|toggle|remove>`")

    async def on_incoming(event) -> None:
        text = (getattr(event, "raw_text", None) or "").strip()
        if not text or getattr(event, "sender_id", None) == 777000:
            return

        rules = ctx.storage.list_watch_rules(enabled_only=True)
        if not rules:
            return

        try:
            alert_target_id = await _get_alert_target_id()
        except Exception as exc:
            logger.warning("Failed resolving ALERT_TARGET %r: %s", ctx.settings.alert_target, exc)
            return

        if event.chat_id == alert_target_id:
            return

        matched = [
            r for r in rules if (r.chat_id is None or r.chat_id == event.chat_id) and _matches_watch(r, text)
        ]
        if not matched:
            return

        chat = await event.get_chat()
        sender = await event.get_sender()
        if getattr(sender, "bot", False):
            return
        chat_title = format_display_name(chat, fallback=str(event.chat_id))
        sender_name = format_display_name(sender)
        link = message_link(event.chat_id, event.id, getattr(chat, "username", None))
        rules_str = ", ".join(f"`#{r.id}` ({r.pattern})" for r in matched)
        excerpt = text[:800] + ("..." if len(text) > 800 else "")

        lines = [
            f"**Keyword Alert** | {rules_str}",
            f"**Chat:** {chat_title} (`{event.chat_id}`)",
            f"**Sender:** {sender_name} (`{event.sender_id}`)",
            f"**Message:**\n{excerpt}",
        ]
        if link:
            lines.append(f"**Link:** {link}")
        for chunk in split_message("\n".join(lines)):
            try:
                await ctx.client.send_message(alert_target_id, chunk)
            except FloodWaitError as exc:
                await asyncio.sleep(min(int(getattr(exc, "seconds", 1)) + 1, 60))
            except RPCError:
                break
        logger.info(
            "Watch alert triggered | rules=%s | chat=%r (%s) | sender=%r (%s) -> target=%s",
            [r.id for r in matched],
            chat_title,
            event.chat_id,
            sender_name,
            event.sender_id,
            alert_target_id,
        )

    ctx.add_listener(on_incoming, events.NewMessage(incoming=True))
