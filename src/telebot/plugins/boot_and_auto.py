"""Autonomous agent lifecycle and control commands: /boot and /auto."""

from __future__ import annotations

import asyncio
import logging
from datetime import datetime, timezone

from telethon import events

from telebot.agent.controller import parse_duration
from telebot.agent.core import AgentCore, BootSummary
from telebot.commands import BotContext
from telebot.config import ConfigError, Settings
from telebot.utils.telegram import edit_or_reply, format_display_name

logger = logging.getLogger(__name__)
_BOOT_FRAME_DELAY = 0.45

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
- `/auto limit <N>` — Set max autonomous replies per hour per group (1-100)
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
        ctx.agent = AgentCore(ctx.client, ctx.settings, ctx.ai)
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
        if getattr(event, "out", False):
            await edit_or_reply(
                event,
                "⚡ **INITIALIZING TELEBOT NEURAL CORE...**\n"
                "```text\n"
                "[██░░░░░░░░░░░░░░░░░░]  12%\n"
                "> Mounting SQLite cortex & session state...\n"
                "> Parsing .env & identity directives...\n"
                "```",
            )
            await asyncio.sleep(_BOOT_FRAME_DELAY)

        fresh_settings = ctx.settings
        if ctx.settings.env_file is not None:
            try:
                fresh_settings = Settings.from_env(ctx.settings.env_file)
            except ConfigError as exc:
                logger.warning("Boot aborted due to config error: %s", exc)
                await edit_or_reply(event, _render_boot_art(ok=False))
                return

        ctx.settings = fresh_settings
        agent = _ensure_agent(ctx)

        if getattr(event, "out", False):
            await edit_or_reply(
                event,
                "⚡ **AWAKENING AUTONOMOUS SUBSYSTEMS...**\n"
                "```text\n"
                "[███████████░░░░░░░░░]  58%\n"
                f"> Identity loaded : {len(fresh_settings.ai_system_prompt):,} chars\n"
                f"> Tool registry   : {len(agent.tools.list_tools())} guarded tools\n"
                f"> Probing {fresh_settings.ai_provider} uplink ({fresh_settings.ai_model})...\n"
                "```",
            )
            await asyncio.sleep(_BOOT_FRAME_DELAY)

        summary = await agent.boot(fresh_settings, check_ai=True)
        extra_errors: list[str] = []
        try:
            if not ctx.storage.ping():
                extra_errors.append("Core storage DB ping failed")
        except Exception as exc:
            extra_errors.append(f"Core storage DB error: {exc}")

        if getattr(event, "out", False):
            link_status = "VERIFIED" if summary.ai_ok else "FAILED"
            await edit_or_reply(
                event,
                "⚡ **SYNCHRONIZING AUTONOMY CONTROLLER...**\n"
                "```text\n"
                "[██████████████████░░]  91%\n"
                f"> AI Uplink       : {link_status}\n"
                "> Per-group queue : ARMED\n"
                "> Safety locks    : ACTIVE\n"
                "```",
            )
            await asyncio.sleep(_BOOT_FRAME_DELAY)

        await edit_or_reply(event, _format_boot_summary(summary, ctx, extra_errors=extra_errors))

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
            await edit_or_reply(event, "**Autonomy ON.** Active Participant mode enabled.")
            return

        if sub == "off":
            cancelled = agent.stop_autonomous_immediately()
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
            await edit_or_reply(event, f"**Autonomy paused** until `{st.paused_until}`.")
            return

        if sub == "resume":
            ctrl.resume()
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
            lines = [
                "**Autonomous Agent Status**",
                f"- **Global State:** `{'ON' if st.enabled else 'OFF'}` (`{st.mode}`)",
                f"- **Paused:** `{paused}`",
                f"- **Quiet Hours:** `{quiet}` (now quiet: `{ctrl.is_quiet_now()}`)",
                f"- **Rate Limits:** `{st.default_hourly_limit}`/hr per group | `{st.global_hourly_limit}`/hr global",
                f"- **Active Groups:** `{len(enabled_groups)}`",
                f"- **Reactions:** `{'ON' if ctx.settings.auto_reactions_enabled else 'OFF'}`",
                f"- **Authorized participant pairs:** `{len(ctx.settings.auto_ai_authorized_participants)}`",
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
            decision = "REACT" if trace.action == "REACT" else ("RESPOND" if trace.should_respond else "STAY SILENT")
            lines = [
                "**NØX // INSTINCT — Latest Decision**",
                f"- **Group:** {trace.chat_title} (`{trace.chat_id}`)",
                f"- **Decision:** `{decision}` (score `{trace.relevance_score:.2f}`)",
                f"- **Style:** `{trace.style}` | **Memories used:** `{trace.memories_used}` | **Tools:** `{tools_str}`",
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
                limit = g.hourly_limit or ctrl.state().default_hourly_limit
                lines.append(
                    f"- **{g.title}** (`{g.chat_id}`): {state}{mute} | replies `{count}/{limit}` this hr"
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
                if not any(chat_id == event.chat_id for chat_id, _ in ctx.settings.auto_ai_authorized_participants):
                    await edit_or_reply(event, "NØX // No authorized participants configured for this group. See docs/INSTINCT.md.")
                    return
                g = ctrl.set_group_enabled(event.chat_id, title, True)
                await edit_or_reply(event, f"Autonomous mode **ON** for **{g.title}**.")
                return
            if action == "off":
                g = ctrl.set_group_enabled(event.chat_id, title, False)
                await edit_or_reply(event, f"Autonomous mode **OFF** for **{g.title}**.")
                return
            if action == "mute":
                g = ctrl.set_group_muted(event.chat_id, title, True)
                await edit_or_reply(event, f"Muted autonomous replies in **{g.title}**.")
                return
            if action == "unmute":
                g = ctrl.set_group_muted(event.chat_id, title, False)
                await edit_or_reply(event, f"Unmuted autonomous replies in **{g.title}**.")
                return
            if action == "status":
                g = ctrl.get_group(event.chat_id)
                if g is None:
                    await edit_or_reply(
                        event, f"**{title}**: not configured (defaults to OFF). Use `/auto group on`."
                    )
                    return
                limit = g.hourly_limit or ctrl.state().default_hourly_limit
                count = ctrl.group_replies_this_hour(g.chat_id)
                await edit_or_reply(
                    event,
                    f"**Group `{g.title}`** (`{g.chat_id}`)\n"
                    f"- **Enabled:** `{g.enabled}` | **Muted:** `{g.muted}`\n"
                    f"- **Replies this hour:** `{count}/{limit}`",
                )
                return
            await edit_or_reply(event, "Usage: `/auto group <on|off|status|mute|unmute>`")
            return

        if sub == "limit":
            if len(tokens) < 2:
                await edit_or_reply(event, "Usage: `/auto limit <number>`")
                return
            try:
                st = ctrl.set_hourly_limit(int(tokens[1]))
            except ValueError as exc:
                await edit_or_reply(event, str(exc))
                return
            await edit_or_reply(
                event, f"Default per-group limit set to **{st.default_hourly_limit}** replies/hour."
            )
            return

        if sub == "quiet":
            if len(tokens) >= 2 and tokens[1].lower() == "off":
                ctrl.clear_quiet_hours()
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
            await edit_or_reply(event, f"Quiet hours set to `{st.quiet_start}` - `{st.quiet_end}`.")
            return

        if sub == "memory":
            if not ctx.registry.is_private_control_chat(event, ctx.settings.owner_ids, ctx.owner_id):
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
