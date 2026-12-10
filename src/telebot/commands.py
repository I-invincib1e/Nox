"""Centralized command registry and shared plugin execution context."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Sequence
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any

from telebot.config import Settings
from telebot.services.ai import AIService
from telebot.storage import Storage
from telebot.utils.telegram import edit_or_reply
from telebot.utils.animation import AnimationPacer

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

    def parse(
        self, text: str | None, prefixes: str | Sequence[str]
    ) -> tuple[CommandSpec, str] | None:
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
    ) -> bool:
        """Authenticate the running account or a configured operator in a direct DM.

        owner_only is retained for plugin compatibility. Both trusted identities
        may administer NØX; no incoming group message can execute a command.
        """
        if authenticated_owner_id is None:
            return False
        sender_id = getattr(event, "sender_id", None)
        if getattr(event, "out", False):
            return sender_id == authenticated_owner_id
        return (
            sender_id is not None
            and sender_id in owner_ids
            and getattr(event, "is_private", False) is True
            and not getattr(event, "is_group", False)
            and not getattr(event, "is_channel", False)
            and getattr(event, "chat_id", None) == sender_id
        )

    @staticmethod
    def is_private_control_chat(
        event: Any, owner_ids: tuple[int, ...], authenticated_owner_id: int | None
    ) -> bool:
        """Restrict confidential output to Saved Messages or an operator DM."""
        if not CommandRegistry.is_authorized(
            event, owner_ids, authenticated_owner_id=authenticated_owner_id
        ):
            return False
        if not getattr(event, "is_private", False) or getattr(event, "is_group", False) or getattr(event, "is_channel", False):
            return False
        chat_id = getattr(event, "chat_id", None)
        return chat_id == authenticated_owner_id or chat_id in owner_ids

    async def dispatch(self, ctx: BotContext, event: Any) -> bool:
        """Dispatch an incoming/outgoing message event if it matches an authorized command."""
        parsed = self.parse(getattr(event, "raw_text", None), ctx.settings.command_prefixes)
        if parsed is None:
            return False

        spec, args = parsed
        if not self.is_authorized(
            event,
            ctx.settings.owner_ids,
            strict_owner_only=spec.owner_only,
            authenticated_owner_id=ctx.owner_id,
        ):
            return False

        try:
            await spec.handler(ctx, event, args)
        except Exception as exc:
            logger.exception("Error executing command %s%s", ctx.settings.command_prefix, spec.name)
            await ctx.emit_log(
                f"NØX // Command `{ctx.settings.command_prefix}{spec.name}` error: `{exc}`"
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
    started_at: datetime = field(default_factory=lambda: datetime.now(timezone.utc))
    owner_id: int | None = None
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

    async def emit_log(self, text: str) -> bool:
        """Send an operational log line to the configured log channel, if set."""
        target = self.storage.get_log_chat()
        if target is None or not hasattr(self.client, "send_message"):
            return False
        log_chat_id, _ = target
        try:
            await self.client.send_message(log_chat_id, text)
            return True
        except Exception as exc:
            logger.warning("Failed sending log message to %s: %s", log_chat_id, exc)
            return False

