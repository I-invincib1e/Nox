"""Shared Telethon formatting, chat resolution, and safe message sending helpers."""

from __future__ import annotations

import re
import shlex

from telethon import TelegramClient, utils
from telethon.errors import FloodWaitError, MessageNotModifiedError
from telethon.tl.types import PeerChannel

MAX_MESSAGE_LENGTH = 4000
_TME_PRIVATE_LINK_RE = re.compile(r"^(?:https?://)?t\.me/c/(\d+)(?:/(\d+))?/?$", re.IGNORECASE)
_TME_PUBLIC_LINK_RE = re.compile(r"^(?:https?://)?t\.me/([A-Za-z0-9_]{3,})(?:/(\d+))?/?$", re.IGNORECASE)


def parse_message_link(raw: str) -> tuple[str, int] | None:
    """Extract (chat_ref, message_id) from a t.me message link when a message ID is present."""
    target = raw.strip()
    if match := _TME_PRIVATE_LINK_RE.match(target):
        if match.group(2):
            return f"t.me/c/{match.group(1)}", int(match.group(2))
    elif match := _TME_PUBLIC_LINK_RE.match(target):
        if match.group(2):
            return f"@{match.group(1)}", int(match.group(2))
    return None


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
        try:
            await _safe_send(event.edit, chunks[0], parse_mode=parse_mode)  # type: ignore[attr-defined]
        except FloodWaitError:
            raise
        except Exception:
            await _safe_send(event.reply, chunks[0], parse_mode=parse_mode)  # type: ignore[attr-defined]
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


async def resolve_chat(
    client: TelegramClient,
    raw: str,
    *,
    owner_ids: tuple[int, ...] = (),
) -> tuple[int, str]:
    """Resolve 'me', numeric chat ID, t.me link, or @username into (marked_peer_id, title)."""
    target = raw.strip()
    if not target:
        raise ValueError("Chat target cannot be empty.")

    me = await client.get_me() if hasattr(client, "get_me") else None
    is_bot = bool(getattr(me, "bot", False))

    if target.lower() == "me":
        if is_bot:
            if not owner_ids:
                raise ValueError(
                    "Normal bots do not have Saved Messages; configure OWNER_IDS for private delivery."
                )
            owner_id = owner_ids[0]
            try:
                entity = await _get_entity_with_refresh(client, owner_id, allow_dialogs=False)
                return utils.get_peer_id(entity), format_display_name(entity, fallback=str(owner_id))
            except Exception:
                return owner_id, f"Owner ({owner_id})"
        return utils.get_peer_id(me), "Saved Messages"

    if match := _TME_PRIVATE_LINK_RE.match(target):
        lookup = utils.get_peer_id(PeerChannel(int(match.group(1))))
    elif match := _TME_PUBLIC_LINK_RE.match(target):
        lookup = f"@{match.group(1)}"
    else:
        try:
            lookup = int(target)
        except ValueError:
            lookup = target

    entity = await _get_entity_with_refresh(client, lookup, allow_dialogs=not is_bot)
    peer_id = utils.get_peer_id(entity)
    title = format_display_name(entity, fallback=str(peer_id))
    return peer_id, title


async def _get_entity_with_refresh(
    client: TelegramClient,
    lookup: int | str,
    *,
    allow_dialogs: bool = True,
):
    try:
        return await client.get_entity(lookup)
    except Exception:
        if allow_dialogs and hasattr(client, "get_dialogs"):
            try:
                await client.get_dialogs(limit=100)
                return await client.get_entity(lookup)
            except Exception:
                pass
        if isinstance(lookup, int) and lookup > 0:
            return await client.get_entity(utils.get_peer_id(PeerChannel(lookup)))
        raise
