"""Telethon client lifecycle, interactive login, and application runner."""

from __future__ import annotations

import asyncio
import logging
import sys
from typing import Any

from telethon import TelegramClient, events
from telethon.sessions import StringSession
from telethon.tl.functions.bots import SetBotCommandsRequest
from telethon.tl.types import BotCommand, BotCommandScopeDefault, BotCommandScopePeer

from telebot.agent.core import AgentCore
from telebot.commands import BotContext, CommandRegistry
from telebot.config import ConfigError, Settings
from telebot.logging_setup import configure_logging
from telebot.plugins_loader import load_plugins
from telebot.services.ai import AIService
from telebot.storage import Storage

logger = logging.getLogger(__name__)


def create_client(settings: Settings) -> TelegramClient:
    """Create a Telethon TelegramClient using StringSession or a local SQLite session file."""
    if settings.session_string:
        session: str | StringSession = StringSession(settings.session_string)
    else:
        settings.session_path.parent.mkdir(parents=True, exist_ok=True)
        session = str(settings.session_path)
    return TelegramClient(session, settings.api_id, settings.api_hash)


async def _sync_bot_commands(
    client: Any,
    registry: CommandRegistry,
    owner_ids: tuple[int, ...],
) -> None:
    """Register public/owner `/` command menus cleanly when running in Normal Bot mode."""
    public_cmds = [
        BotCommand(command=spec.name, description=(spec.description or spec.name)[:256])
        for spec in registry.list_commands()
        if not spec.owner_only and spec.name in {"help", "ping", "id", "alive"}
    ][:100]
    try:
        if public_cmds:
            await client(
                SetBotCommandsRequest(
                    scope=BotCommandScopeDefault(),
                    lang_code="",
                    commands=public_cmds,
                )
            )
        owner_cmds = [
            BotCommand(command=spec.name, description=(spec.description or spec.name)[:256])
            for spec in registry.list_commands()
            if spec.name
            in {
                "help",
                "ping",
                "id",
                "alive",
                "boot",
                "health",
                "auto",
                "ai",
                "sum",
                "usage",
                "model",
                "mount",
                "logs",
                "logc",
                "gactive",
            }
        ][:100]
        for oid in owner_ids:
            try:
                peer = await client.get_input_entity(oid)
                await client(
                    SetBotCommandsRequest(
                        scope=BotCommandScopePeer(peer=peer),
                        lang_code="",
                        commands=owner_cmds,
                    )
                )
            except Exception as exc:
                logger.debug("Skipped owner BotCommandScopePeer sync for %s: %s", oid, exc)
        logger.info(
            "Synced BotFather `/` command menu (public=%d, owner=%d).", len(public_cmds), len(owner_cmds)
        )
    except Exception as exc:
        logger.debug("Skipped Bot command menu sync: %s", exc)


async def run_userbot(settings: Settings | None = None) -> None:
    """Initialize services, load plugins, authenticate interactively, and run until stopped."""
    cfg = settings or Settings.from_env()
    storage = Storage(cfg.database_path)
    ai = AIService(cfg)
    registry = CommandRegistry()
    client = create_client(cfg)
    agent = AgentCore(client, cfg, ai)
    ctx = BotContext(
        client=client,
        settings=cfg,
        storage=storage,
        registry=registry,
        ai=ai,
        agent=agent,
    )
    agent._log_callback = ctx.emit_log

    async def _command_dispatcher(event: events.NewMessage.Event) -> None:
        await registry.dispatch(ctx, event)

    ctx.add_listener(_command_dispatcher, events.NewMessage())
    loaded, failed = load_plugins(ctx)
    log_chat = storage.get_log_chat()
    log_chat_desc = f"{log_chat[1]} ({log_chat[0]})" if log_chat else "unset"
    logger.info(
        "Runtime configured | provider=%s | model=%s | fallbacks=%d | prefixes=%s | "
        "log_level=%s | log_file=%s | log_channel=%s | log_verbose=%s | auth_pairs=%d",
        cfg.ai_provider,
        cfg.ai_model,
        len(cfg.ai_fallback_models),
        ",".join(cfg.command_prefixes),
        cfg.log_level,
        cfg.log_file if cfg.log_file is not None else "disabled",
        log_chat_desc,
        ctx.is_log_channel_verbose(),
        len(cfg.auto_ai_authorized_participants),
    )
    if failed:
        logger.warning("Failed plugins: %s", ", ".join(f"{k} ({v})" for k, v in sorted(failed.items())))

    try:
        if cfg.auto_boot_on_start:
            boot_summary = await agent.boot(check_ai=False)
            logger.info(
                "Agent booted | AI=%s | prompt=%d chars (%s) | tools=%d | autonomy=%s | "
                "monitored_groups=%d | memories=%s",
                boot_summary.ai_detail,
                boot_summary.prompt_chars,
                boot_summary.prompt_source,
                boot_summary.tools_count,
                "ON" if boot_summary.autonomy_enabled else "OFF",
                boot_summary.monitored_groups,
                boot_summary.memory_counts,
            )
            if boot_summary.errors:
                logger.warning("Boot warnings: %s", " | ".join(boot_summary.errors))
        logger.info(
            "Connecting to Telegram (mode=%s)...",
            "bot" if cfg.is_bot_mode else "userbot",
        )
        if cfg.is_bot_mode:
            await client.start(bot_token=cfg.bot_token)
        else:
            phone_arg = cfg.phone_number or (
                lambda: input("Enter your Telegram phone number (with country code, e.g. +15551234567): ")
            )
            await client.start(phone=phone_arg)
        me = await client.get_me()
        ctx.owner_id = me.id
        ctx.is_bot = bool(getattr(me, "bot", False)) or cfg.is_bot_mode
        if ctx.is_bot and cfg.bot_sync_commands:
            await _sync_bot_commands(client, registry, cfg.owner_ids)
        username = f"@{me.username}" if getattr(me, "username", None) else "no-username"
        autonomy_state = agent.controller.state()
        active_groups = len([g for g in agent.controller.list_groups() if g.enabled and not g.muted])
        mode_label = "Bot" if ctx.is_bot else "Userbot"
        logger.info(
            "%s online as %s (%s, id=%s) | plugins=%d (%d failed) | commands=%d | "
            "autonomy=%s | active_groups=%d | owner_ids=%d",
            mode_label,
            getattr(me, "first_name", "User"),
            username,
            me.id,
            len(loaded),
            len(failed),
            len(registry.list_commands()),
            "ON" if autonomy_state.enabled else "OFF",
            active_groups,
            len(cfg.owner_ids),
        )
        if ctx.is_bot:
            logger.info(
                "Bot mode active: disable BotFather /setprivacy or grant group admin "
                "so %s receives all group messages.",
                username,
            )
        await ctx.emit_log(
            f"NØX ({mode_label}) // Online as **{getattr(me, 'first_name', 'User')}** ({username}) | "
            f"model=`{cfg.ai_model}` | plugins=`{len(loaded)}` | "
            f"commands=`{len(registry.list_commands())}` | "
            f"autonomy=`{'ON' if autonomy_state.enabled else 'OFF'}` | active_groups=`{active_groups}` | "
            f"log_level=`{cfg.log_level}`"
        )
        await client.run_until_disconnected()
        logger.info("Telegram client disconnected.")
    finally:
        logger.info("Shutting down services...")
        await agent.shutdown()
        await ai.close()
        storage.close()
        if client.is_connected():
            await client.disconnect()
        logger.info("Shutdown complete.")


def main() -> int:
    """CLI entrypoint for launching the Telethon userbot."""
    try:
        settings = Settings.from_env()
    except ConfigError as exc:
        print(
            f"Configuration error: {exc}\n"
            "Setup tip: copy .env.example to .env and set API_ID and API_HASH from https://my.telegram.org.",
            file=sys.stderr,
        )
        return 1

    log_path = configure_logging(settings)
    logger.debug("Logging initialized (file=%s).", log_path)

    try:
        asyncio.run(run_userbot(settings))
    except KeyboardInterrupt:
        logger.info("Userbot stopped by user.")
    except Exception:
        logger.exception("Userbot terminated due to an unhandled error.")
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
