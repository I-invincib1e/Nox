"""Telegram adapter: edit one message with explicit flood handling."""

from __future__ import annotations

import logging
import secrets

from telethon.errors import FloodWaitError, MessageNotModifiedError, RPCError
from telethon.tl.functions.messages import EditMessageRequest, SendMessageRequest
from telethon.tl.types import InputReplyToMessage, MessageEntityPre, UpdateMessageID

logger = logging.getLogger(__name__)


class AnimationTransportError(RuntimeError):
    pass


async def play_terminal(ctx, event, frames: tuple[str, ...], *, plain_final: bool = False) -> bool:
    """Animate outgoing commands or one reply to an authenticated operator."""
    pacer = ctx.animation_pacer
    if not frames or pacer.lock.locked() or pacer.clock() < pacer.next_edit:
        return False
    # Defer creating an incoming reply until the pacer owns the animation lock.
    message_id = event.id if getattr(event, "out", False) else None
    peer = None
    rendered_frames: list[str] = []
    previous_frame: str | None = None
    for frame in frames[:5]:
        if frame != previous_frame:
            rendered_frames.append(frame)
            previous_frame = frame
    total_frames = len(rendered_frames)
    frame_index = 0

    async def edit(text: str, *, plain: bool = False) -> None:
        nonlocal message_id, peer
        if peer is None:
            peer = await event.get_input_chat()
        entities = (
            []
            if plain
            else [MessageEntityPre(offset=0, length=len(text.encode("utf-16-le")) // 2, language="text")]
        )
        if message_id is None:
            random_id = secrets.randbits(63)
            result = await ctx.client(
                SendMessageRequest(
                    peer=peer,
                    message=text,
                    random_id=random_id,
                    reply_to=InputReplyToMessage(reply_to_msg_id=event.id),
                    entities=entities,
                    no_webpage=True,
                ),
                flood_sleep_threshold=0,
            )
            # Short-sent results expose id directly; Updates map the random id.
            message_id = getattr(result, "id", None)
            if message_id is None:
                message_id = next(
                    (
                        u.id
                        for u in getattr(result, "updates", ())
                        if isinstance(u, UpdateMessageID) and u.random_id == random_id
                    ),
                    None,
                )
            if message_id is None:
                raise AnimationTransportError("Telegram did not return a message ID.")
            return
        try:
            await ctx.client(
                EditMessageRequest(
                    peer=peer,
                    id=message_id,
                    message=text,
                    entities=entities,
                    no_webpage=True,
                ),
                flood_sleep_threshold=0,
            )
        except MessageNotModifiedError:
            pass
        except FloodWaitError:
            raise
        except RPCError:
            if message_id == event.id:
                message_id = None
                await edit(text, plain=plain)
            else:
                raise

    async def send_frame(text: str) -> None:
        nonlocal frame_index
        is_plain = plain_final and frame_index == total_frames - 1
        frame_index += 1
        await edit(text, plain=is_plain)

    try:
        return await pacer.play(frames, send_frame, flood_error=FloodWaitError)
    except (RPCError, AnimationTransportError):
        logger.info("Terminal animation interrupted by Telegram.")
        return False
