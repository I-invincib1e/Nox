"""Core userbot commands: .ping, .alive, .help, and .id."""

from __future__ import annotations

import platform
import time
from collections import defaultdict
from datetime import UTC, datetime

import telethon

from telebot.commands import BotContext
from telebot.utils.telegram import edit_or_reply, format_display_name


def _format_duration(seconds: float) -> str:
    total = max(0, int(seconds))
    days, rem = divmod(total, 86400)
    hours, rem = divmod(rem, 3600)
    minutes, secs = divmod(rem, 60)
    parts: list[str] = []
    if days:
        parts.append(f"{days}d")
    if hours or parts:
        parts.append(f"{hours}h")
    if minutes or parts:
        parts.append(f"{minutes}m")
    parts.append(f"{secs}s")
    return " ".join(parts)


def setup(ctx: BotContext) -> None:
    prefix = ctx.settings.command_prefix

    @ctx.command(
        "ping",
        category="Core",
        description="Measure response latency.",
        usage=f"{prefix}ping",
    )
    async def cmd_ping(ctx: BotContext, event, args: str) -> None:
        start = time.perf_counter()
        await edit_or_reply(event, "**Pong!**")
        elapsed_ms = (time.perf_counter() - start) * 1000
        await edit_or_reply(event, f"**Pong!** `{elapsed_ms:.1f} ms`")

    @ctx.command(
        "alive",
        category="Core",
        description="Show userbot runtime status, uptime, and active modules.",
        usage=f"{prefix}alive",
    )
    async def cmd_alive(ctx: BotContext, event, args: str) -> None:
        uptime = _format_duration((datetime.now(UTC) - ctx.started_at).total_seconds())
        afk = ctx.storage.get_afk()
        fwd_count = len(ctx.storage.list_forward_rules(enabled_only=True))
        watch_count = len(ctx.storage.list_watch_rules(enabled_only=True))
        archive_count = len(ctx.storage.list_archive_rules(enabled_only=True))
        ai_status = (
            f"{ctx.settings.ai_provider} (`{ctx.settings.ai_model}`)"
            if ctx.ai.is_configured
            else "not configured"
        )

        banner = "**NØX Bot is online**" if ctx.is_bot else "**NØX Userbot is online**"
        lines = [
            banner,
            f"- **Uptime:** `{uptime}`",
            f"- **Python:** `{platform.python_version()}` | **Telethon:** `{telethon.__version__}`",
            f"- **Plugins loaded:** `{len(ctx.loaded_plugins)}` "
            f"({len(ctx.registry.list_commands())} commands)",
            f"- **AFK:** `{'on' if afk.enabled else 'off'}`",
            f"- **Active rules:** forward=`{fwd_count}`, watch=`{watch_count}`, archive=`{archive_count}`",
            f"- **AI:** {ai_status}",
        ]
        if ctx.failed_plugins:
            failed_names = ", ".join(sorted(ctx.failed_plugins))
            lines.append(f"- **Failed plugins:** `{failed_names}`")
        await edit_or_reply(event, "\n".join(lines))

    @ctx.command(
        "help",
        category="Core",
        description="List commands or inspect usage for a specific command.",
        usage=f"{prefix}help [command]",
        aliases=("h",),
    )
    async def cmd_help(ctx: BotContext, event, args: str) -> None:
        if args:
            target = args.lstrip(prefix).strip()
            spec = ctx.registry.get(target)
            if spec is None:
                await edit_or_reply(event, f"Unknown command: `{target}`")
                return
            lines = [
                f"**Command `{prefix}{spec.name}`** ({spec.category})",
                f"- **Description:** {spec.description or 'No description.'}",
                f"- **Usage:** `{spec.usage or prefix + spec.name}`",
            ]
            if spec.aliases:
                aliases = ", ".join(f"`{prefix}{a}`" for a in spec.aliases)
                lines.append(f"- **Aliases:** {aliases}")
            await edit_or_reply(event, "\n".join(lines))
            return

        grouped: dict[str, list[str]] = defaultdict(list)
        for spec in ctx.registry.list_commands():
            desc = f" — {spec.description}" if spec.description else ""
            grouped[spec.category].append(f"- `{prefix}{spec.name}`{desc}")

        lines = [f"**Available Commands** (prefix `{prefix}`)"]
        for category, items in grouped.items():
            lines.append(f"\n**{category}**")
            lines.extend(items)
        lines.append(f"\nTip: run `{prefix}help <command>` for detailed usage.")
        await edit_or_reply(event, "\n".join(lines))

    @ctx.command(
        "id",
        category="Core",
        description="Show current chat ID, your user ID, and replied message/sender IDs.",
        usage=f"{prefix}id",
    )
    async def cmd_id(ctx: BotContext, event, args: str) -> None:
        chat = await event.get_chat()
        chat_title = format_display_name(chat, fallback="Chat")
        lines = [
            f"**Chat:** {chat_title} (`{event.chat_id}`)",
            f"**Your User ID:** `{event.sender_id}`",
        ]
        if getattr(event, "is_reply", False):
            replied = await event.get_reply_message()
            if replied is not None:
                sender = await replied.get_sender()
                sender_name = format_display_name(sender, fallback="Unknown")
                lines.append(
                    f"**Replied Message:** `{replied.id}` | **Sender:** {sender_name} (`{replied.sender_id}`)"
                )
        await edit_or_reply(event, "\n".join(lines))
