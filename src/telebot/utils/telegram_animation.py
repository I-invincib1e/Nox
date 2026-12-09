"""Telegram adapter: edit one message with explicit flood handling."""
from __future__ import annotations

import logging
from telethon.errors import FloodWaitError, MessageNotModifiedError, RPCError
from telethon.tl.functions.messages import EditMessageRequest
from telethon.tl.types import MessageEntityPre

from telebot.utils.animation import AnimationPacer

logger = logging.getLogger(__name__)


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
        if message_id is None:
            reply = await event.reply(text, parse_mode=None)
            message_id = reply.id
            return
        if peer is None:
            peer = await event.get_input_chat()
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
    except RPCError:
        logger.info("Terminal animation interrupted by Telegram.")
        return False
