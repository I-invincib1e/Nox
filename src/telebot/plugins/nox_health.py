"""NØX runtime diagnostics. No fabricated metrics or network probes by default."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta

from telebot.commands import BotContext
from telebot.logging_setup import get_runtime_log_level
from telebot.utils.animation import radar_frames
from telebot.utils.telegram import edit_or_reply
from telebot.utils.telegram_animation import play_terminal


def setup(ctx: BotContext) -> None:
    @ctx.command(
        "health",
        aliases=("nox",),
        category="NØX",
        owner_only=True,
        description="Show verified runtime state without exposing secrets.",
        usage=f"{ctx.settings.command_prefix}health",
    )
    async def health(ctx: BotContext, event, args: str) -> None:
        if not ctx.is_control_chat(event):
            await edit_or_reply(event, "NØX // Diagnostics restricted to operator control chats.")
            return

        def check(probe):
            try:
                return "OK" if probe() else "FAILED"
            except Exception:
                return "FAILED"

        uptime = max(0, int((datetime.now(UTC) - ctx.started_at).total_seconds()))
        hours, rest = divmod(uptime, 3600)
        minutes, seconds = divmod(rest, 60)
        rows = [
            (
                "Telegram",
                check(ctx.client.is_connected) if hasattr(ctx.client, "is_connected") else "UNKNOWN",
            ),
            ("Core storage", check(ctx.storage.ping)),
            ("AI config", "CONFIGURED" if ctx.ai.is_configured else "MISSING"),
            ("AI reachability", "NOT PROBED"),
            ("Plugins", f"{len(ctx.loaded_plugins)} loaded / {len(ctx.failed_plugins)} failed"),
            ("Commands", str(len(ctx.registry.list_commands()))),
            (
                "Log level",
                f"{get_runtime_log_level()} (verbose={'ON' if ctx.is_log_channel_verbose() else 'OFF'})",
            ),
            ("Log channel", "SET" if ctx.get_log_chat_id() is not None else "UNSET"),
            ("Uptime", f"{hours:02d}h {minutes:02d}m {seconds:02d}s"),
        ]
        if ctx.agent is not None:
            rows.append(("Memory storage", check(ctx.agent.memory_db.ping)))
            try:
                state = ctx.agent.controller.state()
                rows.append(("Autonomy", "ENABLED" if state.enabled else "DISABLED"))
            except Exception:
                rows.append(("Autonomy", "UNKNOWN"))
            try:
                since_24h = (datetime.now(UTC) - timedelta(hours=24)).isoformat()
                usage = ctx.agent.memory_db.get_ai_usage_summary(since_iso=since_24h)
                rows.append(
                    (
                        "AI usage (24h)",
                        f"{usage.calls} calls / {usage.total_tokens:,} tok / ${usage.estimated_cost_usd:.4f}",
                    )
                )
            except Exception:
                rows.append(("AI usage (24h)", "UNKNOWN"))
        else:
            rows.append(("Agent", "UNINITIALIZED"))
        lines = ["NØX // VITAL SIGNS", "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"]
        lines.extend(f"{label:<17} : {value}" for label, value in rows)
        lines.extend(["━━━━━━━━━━━━━━━━━━━━━━━━━━━━", "Telemetry only. No synthetic metrics."])
        final = "\n".join(lines)
        if args.strip().lower() == "static":
            await edit_or_reply(event, "```text\n" + final + "\n```")
        else:
            await play_terminal(ctx, event, radar_frames(final))
