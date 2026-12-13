"""Autonomous agent lifecycle and control commands: /boot and /auto."""

from __future__ import annotations

import logging
from datetime import datetime, timezone

from telethon import events

from telebot.agent.controller import parse_duration
from telebot.agent.core import AgentCore, BootSummary
from telebot.commands import BotContext
from telebot.config import ConfigError, Settings
from telebot.utils.telegram import edit_or_reply, format_display_name
from telebot.utils.telegram_animation import play_terminal

logger = logging.getLogger(__name__)

_BOOT_BRAILLE_ART = (
    "⣿⣿⣿⣿⣿⣿⣿⣿⣿⠿⠿⠛⠛⠛⠻⠿⢿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿",
    "⣿⣿⣿⣿⣿⠟⠋⠁⠀⠀⠀⠀⠀⠀⠀⠀⠀⠈⠙⠿⣿⣿⣿⣿⣿⣿⣿⣿",
    "⣿⣿⡿⠋⠀⠀⢀⡐⠃⠀⠀⢀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠙⠻⢿⣿⣿⣿⣿",
    "⣿⠏⠀⠀⠂⢀⢰⡄⠀⠀⠀⠈⠀⠁⠀⠀⠀⠀⠐⡠⣤⠀⠀⠀⠉⠻⣿⣿",
    "⠏⠀⠀⢠⣼⢸⣽⡇⠀⠀⠀⠀⠀⠀⠀⠀⠀⠀⠘⣧⠳⠢⢄⠀⠀⠀⠀⠙",
    "⡀⠀⠀⠀⡨⣠⡫⢺⣄⠀⠀⠀⠀⠀⠀⠀⠀⠠⡱⡂⠆⡃⠄⠀⠀⠀⠂⢀",
    "⣿⢦⣀⠈⠠⢈⠶⢦⡿⣷⣀⠀⠀⠀⠀⢀⠄⡟⠵⢑⠈⠐⠀⠀⠀⢀⣴⣿",
    "⣿⣿⣿⣳⣄⡀⠀⠐⠈⠀⠍⠨⠌⠉⠁⠐⠂⠈⠁⢀⣀⣤⣴⣾⣿⣿⣿⣿",
    "⣿⣿⣿⣿⣿⣿⣷⣶⣦⣤⣤⣬⣤⣤⣤⣤⣴⣶⣿⣿⣿⣿⣿⣿⣿⣿⣿⣿",
)

_AUTO_HELP = """**Autonomy Commands (`/auto` or `.auto`)**
- `/boot` — Boot/reload `.env`, system prompt, Gemini provider, memory, tools, and autonomy engine
- `/auto on` — Enable global autonomous participation
- `/auto off` — Immediately stop autonomy, cancel pending tasks, and prevent queued sends
- `/auto pause 30m` — Pause autonomous activity for a duration (`s`, `m`, `h`, `d`)
- `/auto resume` — Resume autonomous activity
- `/auto status` — Show current autonomy state, limits, quiet hours, and Gemini status
- `/auto think` — Explain the agent's latest group participation decision
- `/auto groups` — List monitored groups and settings
- `/auto group on | off | status | mute | unmute` — Control autonomy in the current group
- `/auto limit <N | off>` — Set max autonomous replies per hour per group (`0`/`off` = unlimited)
- `/auto quiet <HH:MM> <HH:MM> | off` — Configure quiet hours (24h format)
- `/auto memory status | search <q> | forget <q>` — Inspect, search, or delete stored memories
- `/auto reset` — Reset autonomous state (requires confirmation)"""


def _render_boot_art(*, ok: bool) -> str:
    """Render only the Braille art: white text block on success, red diff block on failure."""
    block_lang = "text" if ok else "diff"
    line_prefix = "" if ok else "- "
    rendered_lines = [f"{line_prefix}{line}" for line in _BOOT_BRAILLE_ART]
    return "\n".join([f"```{block_lang}", *rendered_lines, "```"])


def _format_boot_summary(summary: BootSummary, ctx: BotContext, *, extra_errors: list[str] | None = None) -> str:
    all_errors = list(summary.errors) + (extra_errors or [])
    if ctx.failed_plugins:
        all_errors.append(f"Failed plugin(s): {', '.join(sorted(ctx.failed_plugins))}")

    boot_ok = summary.ai_ok and not all_errors
    if boot_ok:
        logger.info(
            "Boot passed | AI=%s | prompt=%d chars | tools=%d | plugins=%d",
            summary.ai_detail,
            summary.prompt_chars,
            summary.tools_count,
            len(ctx.loaded_plugins),
        )
    else:
        logger.warning("Boot check failed: %s", " | ".join(all_errors) or summary.ai_detail)
    return _render_boot_art(ok=boot_ok)


def _ensure_agent(ctx: BotContext) -> AgentCore:
    if ctx.agent is None:
        ctx.agent = AgentCore(ctx.client, ctx.settings, ctx.ai, log_callback=ctx.emit_log)
    elif ctx.agent._log_callback is None:
        ctx.agent._log_callback = ctx.emit_log
    return ctx.agent


def setup(ctx: BotContext) -> None:
    _ensure_agent(ctx)

    @ctx.command(
        "boot",
        category="Autonomy",
        description="Boot or hot-reload .env, prompt, Gemini provider, memory, and agent subsystems.",
        usage="/boot",
        owner_only=True,
    )
    async def cmd_boot(ctx: BotContext, event, args: str) -> None:
        # Perform the actual boot independently of cosmetic output.
        fresh_settings = ctx.settings
        if ctx.settings.env_file is not None:
            try:
                fresh_settings = Settings.from_env(ctx.settings.env_file)
            except ConfigError as exc:
                logger.warning("Boot aborted due to config error: %s", exc)
                await play_terminal(ctx, event, ("NØX // CONFIGURATION FAILED",))
                return

        agent = _ensure_agent(ctx)
        summary = await agent.boot(fresh_settings, check_ai=True)
        ctx.settings = fresh_settings
        extra_errors: list[str] = []
        try:
            if not ctx.storage.ping():
                extra_errors.append("Core storage DB ping failed")
        except Exception as exc:
            extra_errors.append(f"Core storage DB error: {exc}")

        # Render measured results, not invented progress or health checks.
        _format_boot_summary(summary, ctx, extra_errors=extra_errors)
        ok = summary.all_ok and not extra_errors and not ctx.failed_plugins
        art = "\n".join(_BOOT_BRAILLE_ART)
        frames = (
            "NØX // NEURAL AWAKENING\n[====............]\nCONFIGURATION LOADED",
            f"NØX // CORTEX\n[========........]\nTOOLS: {summary.tools_count}",
            f"NØX // UPLINK\n[============....]\nAI: {'VERIFIED' if summary.ai_ok else 'FAILED'}",
            art if ok else f"{art}\nNØX // DEGRADED",
        )
        await play_terminal(ctx, event, frames, plain_final=True)
        await ctx.emit_log(
            f"NØX // Boot {'ONLINE' if ok else 'DEGRADED'} | AI={summary.ai_detail} | "
            f"tools={summary.tools_count} | plugins={len(ctx.loaded_plugins)}",
            source_chat_id=event.chat_id,
        )

    @ctx.command(
        "auto",
        category="Autonomy",
        description="Control autonomous participation, group rules, limits, quiet hours, and memory.",
        usage="/auto <on|off|pause|resume|status|think|groups|group|limit|quiet|memory|reset|help>",
        owner_only=True,
    )
    async def cmd_auto(ctx: BotContext, event, args: str) -> None:
        agent = _ensure_agent(ctx)
        ctrl = agent.controller
        tokens = args.split()
        sub = tokens[0].lower() if tokens else "status"

        if sub == "help":
            await edit_or_reply(event, _AUTO_HELP)
            return

        if sub == "on":
            ctrl.enable()
            logger.info("Autonomy enabled globally via /auto on (chat=%s).", event.chat_id)
            await ctx.emit_log("NØX // Autonomy ON", source_chat_id=event.chat_id)
            await edit_or_reply(event, "**Autonomy ON.** Active Participant mode enabled.")
            return

        if sub == "off":
            cancelled = agent.stop_autonomous_immediately()
            logger.info("Autonomy disabled via /auto off | cancelled=%d | chat=%s", cancelled, event.chat_id)
            await ctx.emit_log(
                f"NØX // Autonomy OFF (cancelled `{cancelled}` task(s))",
                source_chat_id=event.chat_id,
            )
            await edit_or_reply(
                event,
                f"**Autonomy OFF.** Immediately halted autonomous replies and cancelled `{cancelled}` pending task(s).",
            )
            return

        if sub == "pause":
            if len(tokens) < 2:
                await edit_or_reply(event, "Usage: `/auto pause 30m`")
                return
            try:
                delta = parse_duration(tokens[1])
            except ValueError as exc:
                await edit_or_reply(event, str(exc))
                return
            st = ctrl.pause(delta)
            logger.info("Autonomy paused until %s (chat=%s).", st.paused_until, event.chat_id)
            await ctx.emit_log(
                f"NØX // Autonomy paused until `{st.paused_until}`",
                source_chat_id=event.chat_id,
            )
            await edit_or_reply(event, f"**Autonomy paused** until `{st.paused_until}`.")
            return

        if sub == "resume":
            ctrl.resume()
            logger.info("Autonomy resumed via /auto resume (chat=%s).", event.chat_id)
            await ctx.emit_log("NØX // Autonomy resumed", source_chat_id=event.chat_id)
            await edit_or_reply(event, "**Autonomy resumed.**")
            return

        if sub == "status":
            st = ctrl.state()
            enabled_groups = [g for g in ctrl.list_groups() if g.enabled and not g.muted]
            quiet = f"{st.quiet_start} - {st.quiet_end}" if st.quiet_start else "off"
            paused = st.paused_until or "no"
            if st.paused_until:
                try:
                    if datetime.now(timezone.utc) >= datetime.fromisoformat(st.paused_until):
                        paused = "expired"
                except ValueError:
                    pass
            per_grp_label = f"{st.default_hourly_limit}/hr" if st.default_hourly_limit > 0 else "unlimited"
            global_label = f"{st.global_hourly_limit}/hr" if st.global_hourly_limit > 0 else "unlimited"
            lines = [
                "**Autonomous Agent Status**",
                f"- **Global State:** `{'ON' if st.enabled else 'OFF'}` (`{st.mode}`)",
                f"- **Paused:** `{paused}`",
                f"- **Quiet Hours:** `{quiet}` (now quiet: `{ctrl.is_quiet_now()}`)",
                f"- **Rate Limits:** `{per_grp_label}` per group | `{global_label}` global",
                f"- **Active Groups:** `{len(enabled_groups)}`",
                f"- **Reactions:** `{'ON' if ctx.settings.auto_reactions_enabled else 'OFF'}`",
                f"- **AI Provider:** `{ctx.settings.ai_provider}` (`{ctx.settings.ai_model}`)",
            ]
            await edit_or_reply(event, "\n".join(lines))
            return

        if sub == "think":
            trace = ctrl.last_decision()
            if trace is None:
                await edit_or_reply(event, "No group decision has been evaluated yet.")
                return
            tools_str = ", ".join(trace.tools_used) if trace.tools_used else "none"
            decision = {"HOLD": "HOLD", "REACT": "REACT", "REPLY": "RESPOND"}.get(trace.action, "STAY SILENT")
            tier_label = trace.signal_tier or "n/a"
            state_label = trace.social_state or "n/a"
            addr_label = trace.addressed_to or "n/a"
            model_label = trace.model_used or ctx.settings.ai_model
            fb_label = " *(fallback)*" if trace.fallback_used else ""
            gate_line = f"\n- **Gate:** `{trace.gate_reason}`" if trace.gate_reason and trace.gate_reason != "ok" else ""
            lines = [
                "**NØX // INSTINCT — Latest Decision**",
                f"- **Group:** {trace.chat_title} (`{trace.chat_id}`)",
                f"- **Decision:** `{decision}` (score `{trace.relevance_score:.2f}`, tier `{tier_label}`, state `{state_label}`, to `{addr_label}`)",
                f"- **Model:** `{model_label}`{fb_label}",
                f"- **Style:** `{trace.style}` | **Memories used:** `{trace.memories_used}` | **Tools:** `{tools_str}`{gate_line}",
                f"- **Reasoning:** {trace.reason}",
            ]
            await edit_or_reply(event, "\n".join(lines))
            return

        if sub == "groups":
            groups = ctrl.list_groups()
            if not groups:
                await edit_or_reply(
                    event,
                    "No monitored groups yet. Run `/auto group on` inside a group to enable it.",
                )
                return
            lines = ["**Monitored Groups**"]
            for g in groups:
                state = "ON" if g.enabled else "OFF"
                mute = " [MUTED]" if g.muted else ""
                count = ctrl.group_replies_this_hour(g.chat_id)
                limit = g.hourly_limit if g.hourly_limit is not None else ctrl.state().default_hourly_limit
                limit_str = str(limit) if limit > 0 else "unlimited"
                lines.append(
                    f"- **{g.title}** (`{g.chat_id}`): {state}{mute} | replies `{count}/{limit_str}` this hr"
                )
            await edit_or_reply(event, "\n".join(lines))
            return

        if sub == "group":
            if not getattr(event, "is_group", False):
                await edit_or_reply(event, "Run `/auto group <on|off|status|mute|unmute>` inside a group.")
                return
            action = tokens[1].lower() if len(tokens) >= 2 else "status"
            chat = await event.get_chat()
            title = format_display_name(chat, fallback=str(event.chat_id))
            if action == "on":
                g = ctrl.set_group_enabled(event.chat_id, title, True)
                logger.info("Autonomy enabled for group %r (%s).", g.title, g.chat_id)
                await ctx.emit_log(f"NØX // Group autonomy ON: **{g.title}** (`{g.chat_id}`)", source_chat_id=event.chat_id)
                await edit_or_reply(event, f"Autonomous mode **ON** for **{g.title}**.")
                return
            if action == "off":
                g = ctrl.set_group_enabled(event.chat_id, title, False)
                logger.info("Autonomy disabled for group %r (%s).", g.title, g.chat_id)
                await ctx.emit_log(f"NØX // Group autonomy OFF: **{g.title}** (`{g.chat_id}`)", source_chat_id=event.chat_id)
                await edit_or_reply(event, f"Autonomous mode **OFF** for **{g.title}**.")
                return
            if action == "mute":
                g = ctrl.set_group_muted(event.chat_id, title, True)
                logger.info("Group muted: %r (%s).", g.title, g.chat_id)
                await ctx.emit_log(f"NØX // Group MUTED: **{g.title}** (`{g.chat_id}`)", source_chat_id=event.chat_id)
                await edit_or_reply(event, f"Muted autonomous replies in **{g.title}**.")
                return
            if action == "unmute":
                g = ctrl.set_group_muted(event.chat_id, title, False)
                logger.info("Group unmuted: %r (%s).", g.title, g.chat_id)
                await ctx.emit_log(f"NØX // Group UNMUTED: **{g.title}** (`{g.chat_id}`)", source_chat_id=event.chat_id)
                await edit_or_reply(event, f"Unmuted autonomous replies in **{g.title}**.")
                return
            if action == "status":
                g = ctrl.get_group(event.chat_id)
                if g is None:
                    await edit_or_reply(
                        event, f"**{title}**: not configured (defaults to OFF). Use `/auto group on`."
                    )
                    return
                limit = g.hourly_limit if g.hourly_limit is not None else ctrl.state().default_hourly_limit
                limit_str = str(limit) if limit > 0 else "unlimited"
                count = ctrl.group_replies_this_hour(g.chat_id)
                await edit_or_reply(
                    event,
                    f"**Group `{g.title}`** (`{g.chat_id}`)\n"
                    f"- **Enabled:** `{g.enabled}` | **Muted:** `{g.muted}`\n"
                    f"- **Replies this hour:** `{count}/{limit_str}`",
                )
                return
            await edit_or_reply(event, "Usage: `/auto group <on|off|status|mute|unmute>`")
            return

        if sub == "limit":
            if len(tokens) < 2:
                await edit_or_reply(event, "Usage: `/auto limit <number | off>`")
                return
            try:
                raw_lim = tokens[1].strip().lower()
                val = 0 if raw_lim in {"off", "none", "unlimited"} else int(raw_lim)
                st = ctrl.set_hourly_limit(val)
            except ValueError as exc:
                await edit_or_reply(event, str(exc))
                return
            lim_label = f"**{st.default_hourly_limit}** replies/hour" if st.default_hourly_limit > 0 else "**unlimited**"
            logger.info("Default per-group hourly limit updated to %d.", st.default_hourly_limit)
            await ctx.emit_log(
                f"NØX // Hourly group limit set to `{st.default_hourly_limit or 'unlimited'}`",
                source_chat_id=event.chat_id,
            )
            await edit_or_reply(
                event, f"Default per-group limit set to {lim_label}."
            )
            return

        if sub == "quiet":
            if len(tokens) >= 2 and tokens[1].lower() == "off":
                ctrl.clear_quiet_hours()
                logger.info("Quiet hours disabled.")
                await ctx.emit_log("NØX // Quiet hours OFF", source_chat_id=event.chat_id)
                await edit_or_reply(event, "Quiet hours disabled.")
                return
            if len(tokens) < 3:
                await edit_or_reply(event, "Usage: `/auto quiet 23:00 08:00` or `/auto quiet off`")
                return
            try:
                st = ctrl.set_quiet_hours(tokens[1], tokens[2])
            except ValueError as exc:
                await edit_or_reply(event, str(exc))
                return
            logger.info("Quiet hours set to %s - %s.", st.quiet_start, st.quiet_end)
            await ctx.emit_log(
                f"NØX // Quiet hours set to `{st.quiet_start}` - `{st.quiet_end}`",
                source_chat_id=event.chat_id,
            )
            await edit_or_reply(event, f"Quiet hours set to `{st.quiet_start}` - `{st.quiet_end}`.")
            return

        if sub == "memory":
            if not ctx.is_control_chat(event):
                await edit_or_reply(event, "NØX // Memory controls are restricted to operator control chats.")
                return
            mem_sub = tokens[1].lower() if len(tokens) >= 2 else "status"
            if mem_sub == "status":
                counts = agent.memory.stats()
                await edit_or_reply(
                    event,
                    "**Memory Store Status**\n"
                    f"- **Personal:** `{counts['personal']}`\n"
                    f"- **Group:** `{counts['group']}`\n"
                    f"- **Global Shared:** `{counts['global']}`\n"
                    f"- **Database:** `{ctx.settings.memory_database_path}`",
                )
                return
            if mem_sub == "search":
                query = " ".join(tokens[2:]).strip()
                if not query:
                    await edit_or_reply(event, "Usage: `/auto memory search <query>`")
                    return
                is_private = bool(getattr(event, "is_private", False))
                hits = await agent.memory.search(
                    query,
                    chat_id=event.chat_id,
                    include_personal=is_private,
                    limit=6,
                )
                if not hits:
                    await edit_or_reply(event, f"No memories matched `{query}`.")
                    return
                lines = [f"**Memory Search:** `{query}`"]
                for h in hits:
                    r = h.record
                    lines.append(
                        f"- `#{r.id}` [{r.scope} | {r.confidence:.2f}] {r.content[:160]}"
                    )
                await edit_or_reply(event, "\n".join(lines))
                return
            if mem_sub == "forget":
                query = " ".join(tokens[2:]).strip()
                if not query:
                    await edit_or_reply(event, "Usage: `/auto memory forget <query>`")
                    return
                deleted = agent.memory.forget(query)
                await edit_or_reply(event, f"Removed `{deleted}` memory record(s) matching `{query}`.")
                return
            await edit_or_reply(event, "Usage: `/auto memory <status|search|forget>`")
            return

        if sub == "reset":
            if len(tokens) >= 2 and tokens[1].lower() == "confirm":
                ctrl.reset_all()
                logger.info("Autonomy state reset via /auto reset confirm.")
                await ctx.emit_log("NØX // Autonomy state reset (memories preserved)", source_chat_id=event.chat_id)
                await edit_or_reply(
                    event,
                    "**Autonomy state reset** (group monitoring cleared, global mode ready, memories preserved).",
                )
            else:
                await edit_or_reply(
                    event,
                    "Confirm resetting all autonomy settings and group states by running `/auto reset confirm`.",
                )
            return

        await edit_or_reply(event, _AUTO_HELP)

    async def on_group_incoming(event) -> None:
        if ctx.is_command_text(getattr(event, "raw_text", None)):
            return
        agent = _ensure_agent(ctx)
        agent.enqueue_group_event(event)

    ctx.add_listener(on_group_incoming, events.NewMessage(incoming=True))
