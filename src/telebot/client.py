"""Telethon client lifecycle, interactive login, and application runner."""

from __future__ import annotations

import asyncio
import logging
import sys

from telethon import TelegramClient, events
from telethon.sessions import StringSession

from telebot.agent.core import AgentCore
from telebot.commands import BotContext, CommandRegistry
from telebot.config import ConfigError, Settings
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

    try:
        if cfg.auto_boot_on_start:
            boot_summary = await agent.boot(check_ai=False)
            logger.info(
                "Agent booted | AI=%s | prompt=%d chars | tools=%d",
                boot_summary.ai_detail,
                boot_summary.prompt_chars,
                boot_summary.tools_count,
            )
        logger.info("Connecting to Telegram...")
        phone_arg = cfg.phone_number or (
            lambda: input("Enter your Telegram phone number (with country code, e.g. +15551234567): ")
        )
        await client.start(phone=phone_arg)
        me = await client.get_me()
        ctx.owner_id = me.id
        username = f"@{me.username}" if getattr(me, "username", None) else "no-username"
        logger.info(
            "Userbot online as %s (%s, id=%s) | plugins=%d (%d failed) | commands=%d | prefixes=%s",
            getattr(me, "first_name", "User"),
            username,
            me.id,
            len(loaded),
            len(failed),
            len(registry.list_commands()),
            ",".join(cfg.command_prefixes),
        )
        await ctx.emit_log(
            f"NØX // Online as **{getattr(me, 'first_name', 'User')}** ({username}) | "
            f"`{len(loaded)}` plugins | `{len(registry.list_commands())}` commands"
        )
        await client.run_until_disconnected()
    finally:
        await agent.shutdown()
        await ai.close()
        storage.close()
        if client.is_connected():
            await client.disconnect()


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

    logging.basicConfig(
        level=getattr(logging, settings.log_level, logging.INFO),
        format="%(asctime)s | %(levelname)-8s | %(name)s | %(message)s",
        datefmt="%H:%M:%S",
    )

    try:
        asyncio.run(run_userbot(settings))
    except KeyboardInterrupt:
        logger.info("Userbot stopped by user.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

