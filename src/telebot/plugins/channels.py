"""Channel, group, and operational logging commands: .logc, .logs, and .gactive."""

from __future__ import annotations

import logging
from dataclasses import replace

from telebot.agent.core import AgentCore
from telebot.commands import BotContext
from telebot.config import format_participant_pairs, persist_env_setting
from telebot.logging_setup import (
    clear_log_file,
    get_runtime_log_level,
    read_recent_logs,
    set_runtime_log_level,
)
from telebot.utils.telegram import edit_or_reply, format_display_name, resolve_chat

logger = logging.getLogger(__name__)


def _ensure_agent(ctx: BotContext) -> AgentCore:
    if ctx.agent is None:
        ctx.agent = AgentCore(ctx.client, ctx.settings, ctx.ai, log_callback=ctx.emit_log)
    elif ctx.agent._log_callback is None:
        ctx.agent._log_callback = ctx.emit_log
    return ctx.agent


async def _resolve_target(ctx: BotContext, event, raw: str) -> tuple[int, str]:
    if raw.strip().lower() == "here":
        chat = await event.get_chat()
        return event.chat_id, format_display_name(chat, fallback=str(event.chat_id))
    return await resolve_chat(ctx.client, raw, owner_ids=ctx.settings.owner_ids)


def _parse_user_ids(tokens: list[str]) -> list[int]:
    ids: list[int] = []
    for tok in tokens:
        for piece in tok.split(","):
            cleaned = piece.strip()
            if not cleaned:
                continue
            uid = int(cleaned)
            if uid <= 0:
                raise ValueError("User IDs must be positive integers.")
            if uid not in ids:
                ids.append(uid)
    return ids


def setup(ctx: BotContext) -> None:
    prefix = ctx.settings.command_prefix

    @ctx.command(
        "logc",
        category="Channels",
        description="Set, inspect, configure verbosity, or disable the operational log channel/group.",
        usage=f"{prefix}logc <channel_or_group_id | here | me | status | verbose <on|off> | off>",
        owner_only=True,
    )
    async def cmd_logc(ctx: BotContext, event, args: str) -> None:
        tokens = args.split()
        arg = tokens[0] if tokens else "status"
        lowered = arg.lower()

        if lowered == "status":
            current = ctx.storage.get_log_chat()
            verbose_state = "ON" if ctx.is_log_channel_verbose() else "OFF"
            log_file_label = str(ctx.settings.log_file) if ctx.settings.log_file is not None else "disabled"
            if current is None:
                await edit_or_reply(
                    event,
                    f"No log channel configured. Set one with "
                    f"`{prefix}logc <channel_or_group_id | here | me>`.\n"
                    f"- **Log-channel verbose:** `{verbose_state}` | **Level:** `{get_runtime_log_level()}`\n"
                    f"- **Log file:** `{log_file_label}`",
                )
                return
            log_id, log_title = current
            await edit_or_reply(
                event,
                f"**Log channel:** {log_title} (`{log_id}`)\n"
                f"- **Log-channel verbose:** `{verbose_state}` | **Level:** `{get_runtime_log_level()}`\n"
                f"- **Log file:** `{log_file_label}`",
            )
            return

        if lowered == "verbose":
            if len(tokens) < 2 or tokens[1].lower() not in {"on", "off"}:
                state = "ON" if ctx.is_log_channel_verbose() else "OFF"
                await edit_or_reply(
                    event,
                    f"**Log-channel verbose:** `{state}`\nUsage: `{prefix}logc verbose <on|off>`",
                )
                return
            enabled = tokens[1].lower() == "on"
            ctx.storage.set_log_verbose(enabled)
            logger.info("Log-channel verbose mode set to %s.", "ON" if enabled else "OFF")
            await ctx.emit_log(
                f"NØX // Log-channel verbose mode -> **{'ON' if enabled else 'OFF'}**",
                source_chat_id=event.chat_id,
            )
            await edit_or_reply(
                event,
                f"**Log-channel verbose mode:** `{'ON' if enabled else 'OFF'}`",
            )
            return

        if lowered in {"off", "clear", "disable"}:
            cleared = ctx.storage.clear_log_chat()
            logger.info("Log channel cleared (was_set=%s).", cleared)
            msg = "Cleared log channel." if cleared else "No log channel was configured."
            await edit_or_reply(event, msg)
            return

        try:
            target_id, title = await _resolve_target(ctx, event, arg)
        except Exception as exc:
            await edit_or_reply(event, f"Could not resolve log channel `{arg}`: `{exc}`")
            return

        try:
            await ctx.client.send_message(
                target_id, f"NØX // Log channel linked: **{title}** (`{target_id}`)."
            )
        except Exception as exc:
            await edit_or_reply(
                event,
                f"Cannot post to **{title}** (`{target_id}`): `{exc}`",
            )
            return

        ctx.storage.set_log_chat(target_id, title)
        logger.info("Log channel set to %r (%s).", title, target_id)

        warning = ""
        try:
            entity = (
                await event.get_chat()
                if target_id == event.chat_id
                else await ctx.client.get_entity(target_id)
            )
        except Exception:
            entity = None

        if entity is not None:
            is_broadcast = bool(getattr(entity, "broadcast", False))
            is_group = bool(getattr(entity, "megagroup", False)) or (
                hasattr(entity, "title") and not is_broadcast
            )
            member_count = getattr(entity, "participants_count", None)
            if member_count is None and is_group and hasattr(ctx.client, "get_participants"):
                try:
                    parts = await ctx.client.get_participants(target_id, limit=0)
                    member_count = getattr(parts, "total", None)
                except Exception:
                    member_count = None

            threshold = 2 if ctx.is_bot else 1
            if is_group and (member_count is None or not isinstance(member_count, int) or member_count > 1):
                count_note = f" ({member_count} members)" if isinstance(member_count, int) else ""
                warning = (
                    f"\n**Warning:** **{title}** is a non-broadcast group{count_note}. "
                    "Log channels receive private alerts/output and have control-chat privileges; "
                    "other participants or shared anonymous admins may view or interfere with "
                    "control commands. Prefer a private 1-member broadcast channel."
                )
            elif isinstance(member_count, int) and member_count > threshold:
                warning = (
                    f"\n**Warning:** **{title}** has `{member_count}` participants/subscribers. "
                    "Ensure only trusted owners have access to this log channel."
                )

        await edit_or_reply(event, f"**Log channel set to** {title} (`{target_id}`).{warning}")

    @ctx.command(
        "logs",
        category="Channels",
        description="Inspect recent runtime logs, filter warnings/errors, or adjust log level.",
        usage=f"{prefix}logs [count=25 | errors [N] | warn [N] | level [DEBUG|INFO|WARNING|ERROR] | clear]",
        owner_only=True,
    )
    async def cmd_logs(ctx: BotContext, event, args: str) -> None:
        if not ctx.is_control_chat(event):
            await edit_or_reply(
                event,
                "NØX // Runtime logs available only in Saved Messages, operator DM, or log channel.",
            )
            return

        tokens = args.split()
        sub = tokens[0].lower() if tokens else ""

        if sub == "level":
            if len(tokens) < 2:
                log_file_label = (
                    str(ctx.settings.log_file) if ctx.settings.log_file is not None else "disabled"
                )
                await edit_or_reply(
                    event,
                    f"**Runtime log level:** `{get_runtime_log_level()}`\n"
                    f"- **Log-channel verbose:** `{'ON' if ctx.is_log_channel_verbose() else 'OFF'}`\n"
                    f"- **Log file:** `{log_file_label}`",
                )
                return
            try:
                new_level = set_runtime_log_level(tokens[1])
            except ValueError as exc:
                await edit_or_reply(event, str(exc))
                return
            updated = replace(ctx.settings, log_level=new_level)
            ctx.settings = updated
            if ctx.agent is not None:
                ctx.agent.update_settings(updated)
            persisted = persist_env_setting(updated.env_file, "LOG_LEVEL", new_level)
            suffix = " (saved to `.env`)" if persisted else ""
            logger.info("Runtime log level changed to %s (persisted=%s).", new_level, persisted)
            await ctx.emit_log(
                f"NØX // Runtime log level -> `{new_level}`",
                source_chat_id=event.chat_id,
            )
            await edit_or_reply(event, f"**Runtime log level set to** `{new_level}`{suffix}.")
            return

        if sub == "clear":
            cleared = clear_log_file(ctx.settings.log_file)
            msg = (
                f"Cleared log file `{ctx.settings.log_file}`." if cleared else "No active log file to clear."
            )
            logger.info("Log file clear requested (cleared=%s).", cleared)
            await edit_or_reply(event, msg)
            return

        if ctx.settings.log_file is None:
            await edit_or_reply(event, "File logging is disabled (`LOG_FILE=off`).")
            return

        level_filter: str | None = None
        count = 25
        if sub in {"error", "errors", "err"}:
            level_filter = "ERROR"
            if len(tokens) >= 2:
                try:
                    count = int(tokens[1])
                except ValueError:
                    await edit_or_reply(event, f"Usage: `{prefix}logs errors [count]`")
                    return
        elif sub in {"warn", "warning", "warnings"}:
            level_filter = "WARN_OR_ERROR"
            if len(tokens) >= 2:
                try:
                    count = int(tokens[1])
                except ValueError:
                    await edit_or_reply(event, f"Usage: `{prefix}logs warn [count]`")
                    return
        elif sub:
            try:
                count = int(sub)
            except ValueError:
                await edit_or_reply(
                    event,
                    f"Usage: `{prefix}logs [count | errors [N] | warn [N] | level [LVL] | clear]`",
                )
                return

        count = max(1, min(count, 80))
        lines = read_recent_logs(ctx.settings.log_file, lines=count, level_filter=level_filter)
        if not lines:
            label = f" matching `{level_filter}`" if level_filter else ""
            await edit_or_reply(event, f"No log entries found{label} in `{ctx.settings.log_file}`.")
            return

        header = f"**Recent Logs** ({len(lines)} lines"
        if level_filter:
            header += f", filter `{level_filter}`"
        header += f", level `{get_runtime_log_level()}`)\n"
        body = "\n".join(lines)
        await edit_or_reply(event, f"{header}```text\n{body}\n```")

    @ctx.command(
        "gactive",
        category="Autonomy",
        description="Activate, deactivate, or list Telegram groups where the bot is active.",
        usage=(
            f"{prefix}gactive <group_id | here | @username> [user_ids...] | "
            f"{prefix}gactive off <group_id | here> | {prefix}gactive clear <group_id> | {prefix}gactive list"
        ),
        owner_only=True,
    )
    async def cmd_gactive(ctx: BotContext, event, args: str) -> None:
        agent = _ensure_agent(ctx)
        ctrl = agent.controller
        tokens = args.split()
        sub = tokens[0].lower() if tokens else "list"

        if sub in {"list", "status"}:
            groups = {g.chat_id: g for g in ctrl.list_groups()}
            auth_counts: dict[int, int] = {}
            for chat_id, _uid in ctx.settings.auto_ai_authorized_participants:
                auth_counts[chat_id] = auth_counts.get(chat_id, 0) + 1
            all_ids = sorted(set(groups) | set(auth_counts))
            if not all_ids:
                await edit_or_reply(
                    event,
                    f"No active groups configured. Enable one with "
                    f"`{prefix}gactive <group_id | here> [user_ids...]`.",
                )
                return
            lines = ["**Active Group Configuration**"]
            for gid in all_ids:
                g = groups.get(gid)
                title = g.title if g else str(gid)
                state = "ON" if (g and g.enabled) else "OFF"
                mute = " [MUTED]" if (g and g.muted) else ""
                p_count = auth_counts.get(gid, 0)
                lines.append(f"- **{title}** (`{gid}`): {state}{mute} | authorized participants: `{p_count}`")
            await edit_or_reply(event, "\n".join(lines))
            return

        # Support both `.gactive off <group>` and `.gactive <group> off` (same for `clear`)
        action = "on"
        target_raw = tokens[0]
        extra_tokens = tokens[1:]
        if sub in {"off", "clear"}:
            if len(tokens) < 2:
                await edit_or_reply(event, f"Usage: `{prefix}gactive {sub} <group_id | here | @username>`")
                return
            action = sub
            target_raw = tokens[1]
            extra_tokens = tokens[2:]
        elif extra_tokens and extra_tokens[0].lower() in {"off", "clear", "status"}:
            action = extra_tokens[0].lower()
            extra_tokens = extra_tokens[1:]

        try:
            group_id, title = await _resolve_target(ctx, event, target_raw)
        except Exception as exc:
            await edit_or_reply(event, f"Could not resolve group `{target_raw}`: `{exc}`")
            return

        if group_id >= 0:
            await edit_or_reply(
                event,
                f"Target **{title}** (`{group_id}`) is not a group/supergroup (group IDs are negative).",
            )
            return

        if action == "status":
            g = ctrl.get_group(group_id)
            auth_uids = sorted(
                uid for cid, uid in ctx.settings.auto_ai_authorized_participants if cid == group_id
            )
            enabled = bool(g and g.enabled)
            muted = bool(g and g.muted)
            await edit_or_reply(
                event,
                f"**Group `{title}`** (`{group_id}`)\n"
                f"- **Active:** `{enabled}` | **Muted:** `{muted}`\n"
                f"- **Authorized participant IDs:** `{len(auth_uids)}` "
                f"({', '.join(map(str, auth_uids)) or 'none'})",
            )
            return

        if action in {"off", "clear"}:
            ctrl.set_group_enabled(group_id, title, False)
            removed_pairs = 0
            if action == "clear":
                remaining = frozenset(
                    pair for pair in ctx.settings.auto_ai_authorized_participants if pair[0] != group_id
                )
                removed_pairs = len(ctx.settings.auto_ai_authorized_participants) - len(remaining)
                if removed_pairs:
                    updated = replace(ctx.settings, auto_ai_authorized_participants=remaining)
                    ctx.settings = updated
                    agent.update_settings(updated)
                    persist_env_setting(
                        updated.env_file,
                        "AUTO_AI_AUTHORIZED_PARTICIPANTS",
                        format_participant_pairs(remaining),
                    )
            await ctx.emit_log(
                f"NØX // Group deactivated: **{title}** (`{group_id}`)",
                source_chat_id=event.chat_id,
            )
            logger.info("Group deactivated via .gactive %s: %r (%s)", action, title, group_id)
            extra = f" and cleared `{removed_pairs}` authorized participant(s)" if action == "clear" else ""
            await edit_or_reply(event, f"Group **{title}** (`{group_id}`) set to **OFF**{extra}.")
            return

        # Activate group (and optionally authorize participant user IDs)
        added_uids: list[int] = []
        if extra_tokens:
            try:
                added_uids = _parse_user_ids(extra_tokens)
            except ValueError as exc:
                await edit_or_reply(event, f"Invalid user ID list: `{exc}`")
                return

        if added_uids:
            merged = set(ctx.settings.auto_ai_authorized_participants)
            for uid in added_uids:
                merged.add((group_id, uid))
            frozen_merged = frozenset(merged)
            updated = replace(ctx.settings, auto_ai_authorized_participants=frozen_merged)
            ctx.settings = updated
            agent.update_settings(updated)
            persist_env_setting(
                updated.env_file,
                "AUTO_AI_AUTHORIZED_PARTICIPANTS",
                format_participant_pairs(frozen_merged),
            )

        ctrl.set_group_enabled(group_id, title, True)
        ctrl.set_group_muted(group_id, title, False)
        auth_count = sum(1 for cid, _ in ctx.settings.auto_ai_authorized_participants if cid == group_id)
        await ctx.emit_log(
            f"NØX // Group activated: **{title}** (`{group_id}`) | authorized_participants={auth_count}",
            source_chat_id=event.chat_id,
        )
        logger.info(
            "Group activated via .gactive: %r (%s) | added_uids=%s | total_auth=%d",
            title,
            group_id,
            added_uids,
            auth_count,
        )

        notes: list[str] = [f"**Active group enabled:** {title} (`{group_id}`)"]
        if added_uids:
            notes.append(f"- **Authorized participants in group:** `{auth_count}`")
        else:
            notes.append("- **Participants:** unrestricted (all group members allowed)")
        if not ctrl.state().enabled:
            notes.append("- **Note:** global autonomy is currently `OFF` (run `/auto on` to enable).")
        await edit_or_reply(event, "\n".join(notes))
