"""Channel and group management commands: .logc and .gactive."""

from __future__ import annotations

from dataclasses import replace

from telebot.agent.core import AgentCore
from telebot.commands import BotContext
from telebot.config import format_participant_pairs, persist_env_setting
from telebot.utils.telegram import edit_or_reply, format_display_name, resolve_chat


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
    return await resolve_chat(ctx.client, raw)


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
        description="Set, inspect, or disable the operational log channel/group.",
        usage=f"{prefix}logc <channel_or_group_id | here | me | status | off>",
        owner_only=True,
    )
    async def cmd_logc(ctx: BotContext, event, args: str) -> None:
        tokens = args.split()
        arg = tokens[0] if tokens else "status"
        lowered = arg.lower()

        if lowered == "status":
            current = ctx.storage.get_log_chat()
            if current is None:
                await edit_or_reply(
                    event,
                    f"No log channel configured. Set one with `{prefix}logc <channel_or_group_id | here | me>`.",
                )
                return
            log_id, log_title = current
            await edit_or_reply(event, f"**Log channel:** {log_title} (`{log_id}`)")
            return

        if lowered in {"off", "clear", "disable"}:
            cleared = ctx.storage.clear_log_chat()
            msg = "Cleared log channel." if cleared else "No log channel was configured."
            await edit_or_reply(event, msg)
            return

        try:
            target_id, title = await _resolve_target(ctx, event, arg)
        except Exception as exc:
            await edit_or_reply(event, f"Could not resolve log channel `{arg}`: `{exc}`")
            return

        try:
            await ctx.client.send_message(target_id, f"NØX // Log channel linked: **{title}** (`{target_id}`).")
        except Exception as exc:
            await edit_or_reply(
                event,
                f"Cannot post to **{title}** (`{target_id}`): `{exc}`",
            )
            return

        ctx.storage.set_log_chat(target_id, title)
        await edit_or_reply(event, f"**Log channel set to** {title} (`{target_id}`).")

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
                    f"No active groups configured. Enable one with `{prefix}gactive <group_id | here> [user_ids...]`.",
                )
                return
            lines = ["**Active Group Configuration**"]
            for gid in all_ids:
                g = groups.get(gid)
                title = g.title if g else str(gid)
                state = "ON" if (g and g.enabled) else "OFF"
                mute = " [MUTED]" if (g and g.muted) else ""
                p_count = auth_counts.get(gid, 0)
                lines.append(
                    f"- **{title}** (`{gid}`): {state}{mute} | authorized participants: `{p_count}`"
                )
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
                f"- **Authorized participant IDs:** `{len(auth_uids)}` ({', '.join(map(str, auth_uids)) or 'none'})",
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
            await ctx.emit_log(f"NØX // Group deactivated: **{title}** (`{group_id}`)")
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
            f"NØX // Group activated: **{title}** (`{group_id}`) | authorized_participants={auth_count}"
        )

        notes: list[str] = [f"**Active group enabled:** {title} (`{group_id}`)"]
        notes.append(f"- **Authorized participants in group:** `{auth_count}`")
        if auth_count == 0:
            notes.append(
                f"- **Action needed:** authorize participants with `{prefix}gactive {group_id} <user_id1,user_id2>` "
                "or set `AUTO_AI_AUTHORIZED_PARTICIPANTS` in `.env`."
            )
        if not ctrl.state().enabled:
            notes.append("- **Note:** global autonomy is currently `OFF` (run `/auto on` to enable).")
        await edit_or_reply(event, "\n".join(notes))
