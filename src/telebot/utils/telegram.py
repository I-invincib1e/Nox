"""Shared Telethon formatting, chat resolution, and safe message sending helpers."""

from __future__ import annotations

import shlex

from telethon import TelegramClient, utils
from telethon.errors import FloodWaitError, MessageNotModifiedError

MAX_MESSAGE_LENGTH = 4000


def split_command_args(raw: str) -> list[str]:
    """Split command arguments preserving backslashes (important for regex patterns)."""
    try:
        tokens = shlex.split(raw, posix=False)
    except ValueError:
        tokens = raw.split()
    cleaned: list[str] = []
    for tok in tokens:
        if len(tok) >= 2 and tok[0] == tok[-1] and tok[0] in {'"', "'"}:
            cleaned.append(tok[1:-1])
        else:
            cleaned.append(tok)
    return cleaned


def split_message(text: str, max_length: int = MAX_MESSAGE_LENGTH) -> list[str]:
    """Split text into Telegram-safe chunks preferring newline and space boundaries."""
    if not text:
        return [""]
    if len(text) <= max_length:
        return [text]

    chunks: list[str] = []
    remaining = text
    while len(remaining) > max_length:
        window = remaining[:max_length]
        split_at = window.rfind("\n")
        if split_at < max_length // 3:
            split_at = window.rfind(" ")
        if split_at <= 0:
            split_at = max_length
        chunks.append(remaining[:split_at].rstrip())
        remaining = remaining[split_at:].lstrip()
    if remaining:
        chunks.append(remaining)
    return chunks


async def edit_or_reply(
    event: object,
    text: str,
    *,
    force_reply: bool = False,
    parse_mode: str | None = "md",
) -> None:
    """Edit an outgoing command message or reply to an incoming message, splitting if long."""
    chunks = split_message(text)
    is_outgoing = bool(getattr(event, "out", False))

    if is_outgoing and not force_reply:
        await _safe_send(event.edit, chunks[0], parse_mode=parse_mode)  # type: ignore[attr-defined]
    else:
        await _safe_send(event.reply, chunks[0], parse_mode=parse_mode)  # type: ignore[attr-defined]

    for extra in chunks[1:]:
        await _safe_send(event.respond, extra, parse_mode=parse_mode)  # type: ignore[attr-defined]


async def _safe_send(sender_fn, text: str, *, parse_mode: str | None) -> None:
    try:
        await sender_fn(text, parse_mode=parse_mode)
    except (MessageNotModifiedError, FloodWaitError) as exc:
        if isinstance(exc, FloodWaitError):
            raise
        return
    except Exception:
        if parse_mode is not None:
            await sender_fn(text, parse_mode=None)
        else:
            raise


def format_display_name(entity: object | None, fallback: str = "Unknown") -> str:
    """Return a readable display name for a Telegram user, group, or channel."""
    if entity is None:
        return fallback
    name = utils.get_display_name(entity)
    return name or getattr(entity, "username", None) or fallback


def message_link(chat_id: int, message_id: int, username: str | None = None) -> str:
    """Build a t.me jump link when available (public chats or supergroups/channels)."""
    if username:
        return f"https://t.me/{username}/{message_id}"
    chat_str = str(chat_id)
    if chat_str.startswith("-100"):
        return f"https://t.me/c/{chat_str[4:]}/{message_id}"
    return ""


def media_label(message: object) -> str:
    """Return a concise label describing attached media, or empty string for plain text."""
    for attr, label in (
        ("photo", "photo"),
        ("video", "video"),
        ("voice", "voice"),
        ("audio", "audio"),
        ("sticker", "sticker"),
        ("gif", "gif"),
        ("document", "document"),
    ):
        if getattr(message, attr, None) is not None:
            return label
    return "media" if getattr(message, "media", None) is not None else ""


async def resolve_chat(client: TelegramClient, raw: str) -> tuple[int, str]:
    """Resolve 'me', numeric chat ID, or @username into (marked_peer_id, title)."""
    target = raw.strip()
    if not target:
        raise ValueError("Chat target cannot be empty.")

    if target.lower() == "me":
        me = await client.get_me()
        return utils.get_peer_id(me), "Saved Messages"

    lookup: int | str
    try:
        lookup = int(target)
    except ValueError:
        lookup = target

    entity = await client.get_entity(lookup)
    peer_id = utils.get_peer_id(entity)
    title = format_display_name(entity, fallback=str(peer_id))
    return peer_id, title
