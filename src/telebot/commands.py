"""Centralized command registry and shared plugin execution context."""

from __future__ import annotations

import inspect
import logging
import time
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

from telethon.errors import FloodWaitError

from telebot.config import Settings
from telebot.logging_setup import redact_secrets, sanitize_preview
from telebot.services.ai import AIService
from telebot.storage import Storage
from telebot.utils.animation import AnimationPacer
from telebot.utils.telegram import edit_or_reply, split_message

logger = logging.getLogger(__name__)

CommandHandler = Callable[["BotContext", Any, str], Awaitable[None]]


@dataclass(frozen=True, slots=True)
class CommandSpec:
    """Metadata and handler for a registered userbot command."""

    name: str
    handler: CommandHandler
    category: str = "General"
    description: str = ""
    usage: str = ""
    aliases: tuple[str, ...] = ()
    owner_only: bool = False


class CommandRegistry:
    """Stores userbot commands, resolves aliases, and dispatches authorized events."""

    def __init__(self) -> None:
        self._commands: dict[str, CommandSpec] = {}
        self._aliases: dict[str, str] = {}

    def register(self, spec: CommandSpec) -> None:
        name = spec.name.strip().lower()
        if not name:
            raise ValueError("Command name cannot be empty.")
        if name in self._commands or name in self._aliases:
            raise ValueError(f"Duplicate command name: {name!r}")

        normalized_aliases: list[str] = []
        for alias in spec.aliases:
            clean = alias.strip().lower()
            if not clean:
                continue
            if clean in self._commands or clean in self._aliases or clean == name:
                raise ValueError(f"Duplicate command alias: {clean!r}")
            normalized_aliases.append(clean)

        normalized_spec = CommandSpec(
            name=name,
            handler=spec.handler,
            category=spec.category,
            description=spec.description,
            usage=spec.usage,
            aliases=tuple(normalized_aliases),
            owner_only=spec.owner_only,
        )
        self._commands[name] = normalized_spec
        for alias in normalized_aliases:
            self._aliases[alias] = name

    def get(self, name: str) -> CommandSpec | None:
        key = name.strip().lower()
        canonical = self._aliases.get(key, key)
        return self._commands.get(canonical)

    def list_commands(self) -> list[CommandSpec]:
        return sorted(self._commands.values(), key=lambda c: (c.category.lower(), c.name))

    def parse(self, text: str | None, prefixes: str | Sequence[str]) -> tuple[CommandSpec, str] | None:
        """Parse command text like '.ping fast' or '/boot' into (CommandSpec, args_str)."""
        if not text:
            return None
        prefix_list = (prefixes,) if isinstance(prefixes, str) else tuple(prefixes)
        matched_prefix: str | None = None
        for prefix in sorted(prefix_list, key=len, reverse=True):
            if prefix and text.startswith(prefix):
                matched_prefix = prefix
                break
        if matched_prefix is None:
            return None
        body = text[len(matched_prefix) :]
        if not body or body[0].isspace():
            return None

        parts = body.split(maxsplit=1)
        cmd_token = parts[0].lower()
        args = parts[1].strip() if len(parts) > 1 else ""
        spec = self.get(cmd_token)
        if spec is None:
            return None
        return spec, args

    @staticmethod
    def is_authorized(
        event: Any,
        owner_ids: tuple[int, ...],
        *,
        strict_owner_only: bool = False,
        authenticated_owner_id: int | None = None,
        log_chat_id: int | None = None,
        bot_mode: bool = False,
    ) -> bool:
        """Authenticate the running userbot, an operator in Bot mode, or an authorized DM/logc operator."""
        if authenticated_owner_id is None:
            return False
        sender_id = getattr(event, "sender_id", None)
        chat_id = getattr(event, "chat_id", None)
        is_group_or_channel = bool(getattr(event, "is_channel", False) or getattr(event, "is_group", False))
        if getattr(getattr(event, "message", event), "fwd_from", None):
            fwd_blocked = True
        else:
            fwd_blocked = False

        if bot_mode:
            if getattr(event, "out", False) or sender_id == authenticated_owner_id:
                return False
            if fwd_blocked:
                return False
            if sender_id is not None and sender_id in owner_ids:
                return True
            return (
                log_chat_id is not None
                and chat_id == log_chat_id
                and is_group_or_channel
                and sender_id in (None, chat_id)
                and (
                    getattr(event, "chat", None) is None
                    or getattr(getattr(event, "chat", None), "creator", False)
                )
            )

        if getattr(event, "out", False):
            if sender_id == authenticated_owner_id:
                return True
            if is_group_or_channel and chat_id is not None and sender_id in (None, chat_id):
                return True
            return False
        if (
            log_chat_id is not None
            and chat_id == log_chat_id
            and is_group_or_channel
            and not fwd_blocked
            and sender_id in (None, chat_id, authenticated_owner_id)
        ):
            chat = getattr(event, "chat", None)
            if chat is None or getattr(chat, "creator", False):
                return True
        return (
            sender_id is not None
            and sender_id in owner_ids
            and getattr(event, "is_private", False) is True
            and not getattr(event, "is_group", False)
            and not getattr(event, "is_channel", False)
            and chat_id == sender_id
        )

    @staticmethod
    def is_private_control_chat(
        event: Any,
        owner_ids: tuple[int, ...],
        authenticated_owner_id: int | None,
        *,
        log_chat_id: int | None = None,
        bot_mode: bool = False,
    ) -> bool:
        """Restrict confidential output to Saved Messages, operator DM, or configured log channel."""
        if not CommandRegistry.is_authorized(
            event,
            owner_ids,
            authenticated_owner_id=authenticated_owner_id,
            log_chat_id=log_chat_id,
            bot_mode=bot_mode,
        ):
            return False
        chat_id = getattr(event, "chat_id", None)
        if log_chat_id is not None and chat_id == log_chat_id:
            return True
        if (
            not getattr(event, "is_private", False)
            or getattr(event, "is_group", False)
            or getattr(event, "is_channel", False)
        ):
            return False
        if bot_mode:
            return chat_id in owner_ids
        return chat_id == authenticated_owner_id or chat_id in owner_ids

    async def dispatch(self, ctx: BotContext, event: Any) -> bool:
        """Dispatch an incoming/outgoing message event if it matches an authorized command."""
        parsed = self.parse(getattr(event, "raw_text", None), ctx.settings.command_prefixes)
        if parsed is None:
            return False

        spec, args = parsed
        log_chat_id = ctx.get_log_chat_id()
        authorized = self.is_authorized(
            event,
            ctx.settings.owner_ids,
            strict_owner_only=spec.owner_only,
            authenticated_owner_id=ctx.owner_id,
            log_chat_id=log_chat_id,
            bot_mode=ctx.is_bot,
        )
        if not authorized and spec.name == "logc" and ctx.owner_id is not None:
            is_group_or_channel = bool(
                getattr(event, "is_channel", False) or getattr(event, "is_group", False)
            )
            sender_id = getattr(event, "sender_id", None)
            chat_id = getattr(event, "chat_id", None)
            if (
                is_group_or_channel
                and not getattr(getattr(event, "message", event), "fwd_from", None)
                and sender_id in (None, chat_id, ctx.owner_id)
            ):
                chat = getattr(event, "chat", None)
                if chat is None and callable(getattr(event, "get_chat", None)):
                    chat = await event.get_chat()
                authorized = bool(getattr(chat, "creator", False))

        if not authorized:
            if getattr(event, "out", False) or getattr(event, "chat_id", None) == log_chat_id:
                logger.info(
                    "Ignored command %s in chat=%s (out=%s sender_id=%s group=%s channel=%s)",
                    spec.name,
                    getattr(event, "chat_id", None),
                    getattr(event, "out", False),
                    getattr(event, "sender_id", None),
                    getattr(event, "is_group", False),
                    getattr(event, "is_channel", False),
                )
            return False

        chat_id = getattr(event, "chat_id", None)
        sender_id = getattr(event, "sender_id", None)
        is_out = bool(getattr(event, "out", False))
        t0 = time.perf_counter()
        logger.debug(
            "Command invoked | cmd=%s%s | chat=%s | sender=%s | out=%s | args=%r",
            ctx.settings.command_prefix,
            spec.name,
            chat_id,
            sender_id,
            is_out,
            sanitize_preview(args, max_len=64),
        )
        try:
            await spec.handler(ctx, event, args)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            logger.info(
                "Command ok | cmd=%s%s | chat=%s | sender=%s | out=%s | elapsed=%.1fms",
                ctx.settings.command_prefix,
                spec.name,
                chat_id,
                sender_id,
                is_out,
                elapsed_ms,
            )
            await ctx.emit_log(
                f"NØX // CMD `{ctx.settings.command_prefix}{spec.name}` | "
                f"chat=`{chat_id}` | `{elapsed_ms:.0f}ms`",
                source_chat_id=chat_id,
                verbose_only=True,
            )
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            logger.exception(
                "Command failed | cmd=%s%s | chat=%s | sender=%s | elapsed=%.1fms",
                ctx.settings.command_prefix,
                spec.name,
                chat_id,
                sender_id,
                elapsed_ms,
            )
            await ctx.emit_log(
                f"NØX // Command `{ctx.settings.command_prefix}{spec.name}` error (`{chat_id}`): `{exc}`",
                source_chat_id=chat_id,
            )
            await edit_or_reply(
                event,
                f"**Command `{ctx.settings.command_prefix}{spec.name}` failed:** `{exc}`",
            )
        return True


@dataclass(slots=True)
class BotContext:
    """Shared dependency container passed to every plugin's `setup(ctx)`."""

    client: Any
    settings: Settings
    storage: Storage
    registry: CommandRegistry
    ai: AIService
    started_at: datetime = field(default_factory=lambda: datetime.now(UTC))
    owner_id: int | None = None
    is_bot: bool = False
    agent: Any = None
    boot_handler: Callable[[], Awaitable[dict[str, Any]]] | None = None
    loaded_plugins: list[str] = field(default_factory=list)
    failed_plugins: dict[str, str] = field(default_factory=dict)
    listeners: list[tuple[Any, Any]] = field(default_factory=list)
    animation_pacer: AnimationPacer = field(default_factory=AnimationPacer)

    def command(
        self,
        name: str,
        *,
        category: str = "General",
        description: str = "",
        usage: str = "",
        aliases: tuple[str, ...] = (),
        owner_only: bool = False,
    ) -> Callable[[CommandHandler], CommandHandler]:
        """Decorator registering a command handler in the central registry."""

        def decorator(func: CommandHandler) -> CommandHandler:
            self.registry.register(
                CommandSpec(
                    name=name,
                    handler=func,
                    category=category,
                    description=description,
                    usage=usage,
                    aliases=aliases,
                    owner_only=owner_only,
                )
            )
            return func

        return decorator

    def add_listener(self, handler: Callable[[Any], Awaitable[None]], event_builder: Any) -> None:
        """Attach a Telethon event handler and track it on the context."""
        self.client.add_event_handler(handler, event_builder)
        self.listeners.append((handler, event_builder))

    def is_command_text(self, text: str | None) -> bool:
        """Return True if text parses as a registered command."""
        return self.registry.parse(text, self.settings.command_prefixes) is not None

    def get_log_chat_id(self) -> int | None:
        """Return the configured operational log channel ID, if set."""
        target = self.storage.get_log_chat()
        return target[0] if target is not None else None

    def is_control_chat(self, event: Any) -> bool:
        """Return True when event is in Saved Messages, an operator DM, or the log channel."""
        return self.registry.is_private_control_chat(
            event,
            self.settings.owner_ids,
            self.owner_id,
            log_chat_id=self.get_log_chat_id(),
            bot_mode=self.is_bot,
        )

    def is_log_channel_verbose(self) -> bool:
        """Return whether verbose operational telemetry is mirrored to the log channel."""
        return self.storage.get_log_verbose(default=self.settings.log_channel_verbose)

    async def emit_log(
        self,
        text: str,
        *,
        source_chat_id: int | None = None,
        verbose_only: bool = False,
    ) -> bool:
        """Send an operational log line to the configured log channel, if set."""
        if verbose_only and not self.is_log_channel_verbose():
            return False
        target = self.storage.get_log_chat()
        if target is None or not hasattr(self.client, "send_message"):
            return False
        log_chat_id, _ = target
        if source_chat_id is not None and source_chat_id == log_chat_id:
            return False

        safe_text = redact_secrets(text)
        chunks = split_message(safe_text)
        supports_parse_mode = False
        try:
            supports_parse_mode = "parse_mode" in inspect.signature(self.client.send_message).parameters
        except (TypeError, ValueError):
            supports_parse_mode = False

        try:
            for chunk in chunks:
                try:
                    await self.client.send_message(log_chat_id, chunk)
                except FloodWaitError:
                    raise
                except Exception:
                    if supports_parse_mode:
                        await self.client.send_message(log_chat_id, chunk, parse_mode=None)
                    else:
                        raise
            return True
        except FloodWaitError as exc:
            logger.warning(
                "Skipped log channel emit due to FloodWait (%ss) for chat %s.", exc.seconds, log_chat_id
            )
            return False
        except Exception as exc:
            logger.warning("Failed sending log message to %s: %s", log_chat_id, exc)
            return False
