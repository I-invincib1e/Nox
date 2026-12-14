"""Forwarding and auto-archiving plugin: .fwd and .archive."""

from __future__ import annotations

import logging
import re
from collections import Counter, deque

from telethon import events
from telethon.errors import ChatForwardsRestrictedError, FloodWaitError, RPCError

from telebot.commands import BotContext
from telebot.storage import ForwardRule
from telebot.utils.telegram import (
    edit_or_reply,
    format_display_name,
    media_label,
    resolve_chat,
    split_command_args,
    split_message,
)

logger = logging.getLogger(__name__)


def _matches_filter(pattern: str, text: str) -> bool:
    if not pattern:
        return True
    if pattern.startswith("re:"):
        try:
            return bool(re.search(pattern[3:], text, re.IGNORECASE))
        except re.error:
            return False
    return pattern.lower() in text.lower()


async def _resolve_chat_arg(ctx: BotContext, event, raw: str) -> tuple[int, str]:
    if raw.lower() == "here":
        chat = await event.get_chat()
        return event.chat_id, format_display_name(chat, fallback=str(event.chat_id))
    return await resolve_chat(ctx.client, raw, owner_ids=ctx.settings.owner_ids)


def _parse_rule_id(raw: str) -> int | None:
    try:
        value = int(raw.strip())
    except ValueError:
        return None
    return value if value > 0 else None


def setup(ctx: BotContext) -> None:
    prefix = ctx.settings.command_prefix
    recent_forwarded: deque[tuple[int, int]] = deque(maxlen=500)
    in_flight_forwards: Counter[tuple[int, str]] = Counter()

    @ctx.command(
        "fwd",
        category="Forwarding",
        description="Manage auto-forwarding rules between chats.",
        usage=(
            f"{prefix}fwd add <source> <target> [filter] | "
            f"{prefix}fwd list | {prefix}fwd toggle <id> | {prefix}fwd remove <id>"
        ),
        aliases=("forward",),
    )
    async def cmd_fwd(ctx: BotContext, event, args: str) -> None:
        tokens = split_command_args(args)
        sub = tokens[0].lower() if tokens else "list"

        if sub == "list":
            rules = ctx.storage.list_forward_rules()
            if not rules:
                await edit_or_reply(
                    event,
                    f"No forwarding rules yet. Add one with `{prefix}fwd add <source> <target> [filter]`.",
                )
                return
            lines = ["**Forwarding Rules**"]
            for rule in rules:
                status = "ON" if rule.enabled else "OFF"
                filt = f" | filter: `{rule.keyword_filter}`" if rule.keyword_filter else ""
                lines.append(
                    f"- `#{rule.id}` [{status}] **{rule.source_title}** (`{rule.source_chat_id}`) "
                    f"-> **{rule.target_title}** (`{rule.target_chat_id}`){filt}"
                )
            await edit_or_reply(event, "\n".join(lines))
            return

        if sub == "add":
            if len(tokens) < 3:
                await edit_or_reply(
                    event, f"Usage: `{prefix}fwd add <source|here|me> <target|here|me> [filter]`"
                )
                return
            source_id, source_title = await _resolve_chat_arg(ctx, event, tokens[1])
            target_id, target_title = await _resolve_chat_arg(ctx, event, tokens[2])
            if source_id == target_id:
                await edit_or_reply(event, "Source and target chats must be different.")
                return
            keyword_filter = " ".join(tokens[3:]).strip()
            if keyword_filter.startswith("re:"):
                try:
                    re.compile(keyword_filter[3:])
                except re.error as exc:
                    await edit_or_reply(event, f"Invalid regex filter: `{exc}`")
                    return
            rule = ctx.storage.add_forward_rule(
                source_id, source_title, target_id, target_title, keyword_filter
            )
            filt_msg = f"\n**Filter:** `{rule.keyword_filter}`" if rule.keyword_filter else ""
            await edit_or_reply(
                event,
                f"**Forward rule `#{rule.id}` added:** {rule.source_title} -> {rule.target_title}{filt_msg}",
            )
            return

        if sub in {"toggle", "remove", "rm", "del", "delete"}:
            if len(tokens) < 2 or (rule_id := _parse_rule_id(tokens[1])) is None:
                await edit_or_reply(event, f"Usage: `{prefix}fwd {sub} <rule_id>`")
                return
            if sub == "toggle":
                new_state = ctx.storage.toggle_forward_rule(rule_id)
                if new_state is None:
                    await edit_or_reply(event, f"Forward rule `#{rule_id}` not found.")
                else:
                    await edit_or_reply(
                        event, f"Forward rule `#{rule_id}` is now **{'ON' if new_state else 'OFF'}**."
                    )
                return
            deleted = ctx.storage.delete_forward_rule(rule_id)
            msg = (
                f"Deleted forward rule `#{rule_id}`." if deleted else f"Forward rule `#{rule_id}` not found."
            )
            await edit_or_reply(event, msg)
            return

        await edit_or_reply(event, f"Usage: `{prefix}fwd <add|list|toggle|remove>`")

    @ctx.command(
        "archive",
        category="Archiving",
        description="Auto-archive chat messages to Saved Messages, another chat, or local DB.",
        usage=(
            f"{prefix}archive add [source|here] [target|me|local] | "
            f"{prefix}archive list | {prefix}archive search <query> | "
            f"{prefix}archive toggle <id> | {prefix}archive remove <id>"
        ),
    )
    async def cmd_archive(ctx: BotContext, event, args: str) -> None:
        tokens = split_command_args(args)
        sub = tokens[0].lower() if tokens else "list"

        if sub == "list":
            rules = ctx.storage.list_archive_rules()
            if not rules:
                await edit_or_reply(
                    event,
                    f"No archive rules configured. Add one with `{prefix}archive add [here] [me|local]`.",
                )
                return
            lines = ["**Archive Rules**"]
            for rule in rules:
                status = "ON" if rule.enabled else "OFF"
                lines.append(
                    f"- `#{rule.id}` [{status}] **{rule.source_title}** (`{rule.source_chat_id}`) "
                    f"-> **{rule.target_title}**"
                )
            await edit_or_reply(event, "\n".join(lines))
            return

        if sub == "add":
            raw_source = tokens[1] if len(tokens) >= 2 else "here"
            raw_target = tokens[2] if len(tokens) >= 3 else ctx.settings.archive_target
            source_id, source_title = await _resolve_chat_arg(ctx, event, raw_source)
            if raw_target.lower() == "local":
                target_val, target_title = "local", "Local Database Only"
            else:
                target_id, target_title = await _resolve_chat_arg(ctx, event, raw_target)
                if target_id == source_id:
                    await edit_or_reply(event, "Archive source and target chats must be different.")
                    return
                target_val = str(target_id)
            rule = ctx.storage.upsert_archive_rule(source_id, source_title, target_val, target_title)
            await edit_or_reply(
                event,
                f"**Archive rule `#{rule.id}` active:** {rule.source_title} -> {rule.target_title}",
            )
            return

        if sub == "search":
            query = " ".join(tokens[1:]).strip()
            if not query:
                await edit_or_reply(event, f"Usage: `{prefix}archive search <query>`")
                return
            hits = ctx.storage.search_archived_messages(query, limit=10)
            if not hits:
                await edit_or_reply(event, f"No archived messages matched `{query}`.")
                return
            lines = [f"**Archive search results for `{query}`:**"]
            for item in hits:
                snippet = (item.text or f"[{item.media_type}]").replace("\n", " ")[:120]
                lines.append(f"- **{item.chat_title}** / {item.sender_name}: {snippet}")
            await edit_or_reply(event, "\n".join(lines))
            return

        if sub in {"toggle", "remove", "rm", "del", "delete"}:
            if len(tokens) < 2 or (rule_id := _parse_rule_id(tokens[1])) is None:
                await edit_or_reply(event, f"Usage: `{prefix}archive {sub} <rule_id>`")
                return
            if sub == "toggle":
                new_state = ctx.storage.toggle_archive_rule(rule_id)
                if new_state is None:
                    await edit_or_reply(event, f"Archive rule `#{rule_id}` not found.")
                else:
                    await edit_or_reply(
                        event, f"Archive rule `#{rule_id}` is now **{'ON' if new_state else 'OFF'}**."
                    )
                return
            deleted = ctx.storage.delete_archive_rule(rule_id)
            msg = (
                f"Deleted archive rule `#{rule_id}`." if deleted else f"Archive rule `#{rule_id}` not found."
            )
            await edit_or_reply(event, msg)
            return

        await edit_or_reply(event, f"Usage: `{prefix}archive <add|list|search|toggle|remove>`")

    async def _forward_or_copy(
        target_chat_id: int,
        event,
        source_title: str,
    ) -> None:
        raw_text = (getattr(event, "raw_text", None) or "").strip()
        in_flight_keys: list[tuple[int, str]] = [(target_chat_id, raw_text)]
        in_flight_forwards[(target_chat_id, raw_text)] += 1
        try:
            try:
                sent = await ctx.client.forward_messages(target_chat_id, event.message)
            except ChatForwardsRestrictedError:
                text = event.raw_text or "[Media with restricted forwarding]"
                sender = await event.get_sender()
                sender_name = format_display_name(sender)
                copied_text = f"**[From {source_title} | {sender_name}]**\n{text}"
                sent = []
                for chunk in split_message(copied_text):
                    chunk_key = (target_chat_id, chunk.strip())
                    in_flight_forwards[chunk_key] += 1
                    in_flight_keys.append(chunk_key)
                    msg_obj = await ctx.client.send_message(target_chat_id, chunk)
                    sent.append(msg_obj)
            except FloodWaitError as exc:
                logger.warning("Forward hit FloodWait (%ss) to target=%s.", exc.seconds, target_chat_id)
                return
            except RPCError as exc:
                logger.warning("Failed forwarding message to %s: %s", target_chat_id, exc)
                return

            sent_items = sent if isinstance(sent, list) else [sent]
            for msg in sent_items:
                if msg is not None and getattr(msg, "id", None) is not None:
                    recent_forwarded.append((target_chat_id, msg.id))
            logger.info(
                "Forwarded message | source=%r (%s) -> target=%s | msg_id=%s",
                source_title,
                event.chat_id,
                target_chat_id,
                event.id,
            )
        finally:
            for key in in_flight_keys:
                in_flight_forwards[key] -= 1
                if in_flight_forwards[key] <= 0:
                    in_flight_forwards.pop(key, None)

    async def _apply_forward_rules(event, text: str) -> None:
        rules: list[ForwardRule] = [
            r for r in ctx.storage.list_forward_rules(enabled_only=True) if r.source_chat_id == event.chat_id
        ]
        for rule in rules:
            if _matches_filter(rule.keyword_filter, text):
                await _forward_or_copy(rule.target_chat_id, event, rule.source_title)

    async def _apply_archive_rule(event, text: str) -> None:
        rule = ctx.storage.get_archive_rule_for_chat(event.chat_id)
        if rule is None:
            return
        sender = await event.get_sender()
        sender_name = format_display_name(sender)
        ctx.storage.save_archived_message(
            chat_id=event.chat_id,
            chat_title=rule.source_title,
            message_id=event.id,
            sender_name=sender_name,
            text=text,
            media_type=media_label(event.message),
        )
        if rule.target != "local":
            await _forward_or_copy(int(rule.target), event, rule.source_title)

    async def on_message(event) -> None:
        if (event.chat_id, event.id) in recent_forwarded:
            return
        text = getattr(event, "raw_text", None) or ""
        if in_flight_forwards.get((event.chat_id, text.strip()), 0) > 0:
            return
        if ctx.is_command_text(text):
            return
        await _apply_forward_rules(event, text)
        await _apply_archive_rule(event, text)

    ctx.add_listener(on_message, events.NewMessage())
