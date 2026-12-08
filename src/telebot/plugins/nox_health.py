"""NØX runtime diagnostics. No fabricated metrics or network probes by default."""

from __future__ import annotations

from datetime import datetime, timezone

from telebot.commands import BotContext
from telebot.utils.telegram import edit_or_reply


def setup(ctx: BotContext) -> None:
    @ctx.command("health", aliases=("nox",), category="NØX", owner_only=True,
                 description="Show verified runtime state without exposing secrets.",
                 usage=f"{ctx.settings.command_prefix}health")
    async def health(ctx: BotContext, event, args: str) -> None:
        if not ctx.registry.is_private_control_chat(event, ctx.settings.owner_ids, ctx.owner_id):
            await edit_or_reply(event, "NØX // Diagnostics restricted to operator control chats.")
            return

        def check(probe):
            try:
                return "OK" if probe() else "FAILED"
            except Exception:
                return "FAILED"

        uptime = max(0, int((datetime.now(timezone.utc) - ctx.started_at).total_seconds()))
        hours, rest = divmod(uptime, 3600)
        minutes, seconds = divmod(rest, 60)
        rows = [
            ("Telegram", check(ctx.client.is_connected) if hasattr(ctx.client, "is_connected") else "UNKNOWN"),
            ("Core storage", check(ctx.storage.ping)),
            ("AI config", "CONFIGURED" if ctx.ai.is_configured else "MISSING"),
            ("AI reachability", "NOT PROBED"),
            ("Plugins", f"{len(ctx.loaded_plugins)} loaded / {len(ctx.failed_plugins)} failed"),
            ("Commands", str(len(ctx.registry.list_commands()))),
            ("Uptime", f"{hours:02d}h {minutes:02d}m {seconds:02d}s"),
        ]
        if ctx.agent is not None:
            rows.append(("Memory storage", check(ctx.agent.memory_db.ping)))
            try:
                state = ctx.agent.controller.state()
                rows.append(("Autonomy", "ENABLED" if state.enabled else "DISABLED"))
            except Exception:
                rows.append(("Autonomy", "UNKNOWN"))
        else:
            rows.append(("Agent", "UNINITIALIZED"))
        lines = ["NØX // VITAL SIGNS", "━━━━━━━━━━━━━━━━━━━━━━━━━━━━"]
        lines.extend(f"{label:<17} : {value}" for label, value in rows)
        lines.extend(["━━━━━━━━━━━━━━━━━━━━━━━━━━━━", "Telemetry only. No synthetic metrics."])
        await edit_or_reply(event, "\x60\x60\x60text\n" + "\n".join(lines) + "\n\x60\x60\x60")
