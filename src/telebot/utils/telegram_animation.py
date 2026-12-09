"""Telegram adapter: edit one message with explicit flood handling."""
from __future__ import annotations

import logging
import secrets
from telethon.errors import FloodWaitError, MessageNotModifiedError, RPCError
from telethon.tl.functions.messages import EditMessageRequest, SendMessageRequest
from telethon.tl.types import InputReplyToMessage, UpdateMessageID
from telethon.tl.types import MessageEntityPre

from telebot.utils.animation import AnimationPacer

logger = logging.getLogger(__name__)


class AnimationTransportError(RuntimeError):
    pass


async def play_terminal(ctx, event, frames: tuple[str, ...]) -> bool:
    """Animate outgoing commands or one reply to an authenticated operator."""
    pacer = ctx.animation_pacer
    if pacer.lock.locked() or pacer.clock() < pacer.next_edit:
        return False
    # Defer creating an incoming reply until the pacer owns the animation lock.
    message_id = event.id if getattr(event, "out", False) else None
    peer = None

    async def edit(text: str) -> None:
        nonlocal message_id, peer
        if peer is None:
            peer = await event.get_input_chat()
        if message_id is None:
            random_id = secrets.randbits(63)
            result = await ctx.client(SendMessageRequest(
                peer=peer, message=text, random_id=random_id,
                reply_to=InputReplyToMessage(reply_to_msg_id=event.id),
                entities=[MessageEntityPre(offset=0, length=len(text.encode("utf-16-le")) // 2, language="text")],
                no_webpage=True,
            ), flood_sleep_threshold=0)
            # Short-sent results expose id directly; Updates map the random id.
            message_id = getattr(result, "id", None)
            if message_id is None:
                message_id = next((u.id for u in getattr(result, "updates", ())
                                   if isinstance(u, UpdateMessageID) and u.random_id == random_id), None)
            if message_id is None:
                raise AnimationTransportError("Telegram did not return a message ID.")
            return
        try:
            await ctx.client(EditMessageRequest(
                peer=peer, id=message_id, message=text,
                entities=[MessageEntityPre(offset=0, length=len(text.encode("utf-16-le")) // 2, language="text")],
                no_webpage=True,
            ), flood_sleep_threshold=0)
        except MessageNotModifiedError:
            pass

    try:
        return await pacer.play(frames, edit, flood_error=FloodWaitError)
    except (RPCError, AnimationTransportError):
        logger.info("Terminal animation interrupted by Telegram.")
        return False
