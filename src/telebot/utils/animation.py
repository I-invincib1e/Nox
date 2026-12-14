"""Finite terminal animations, with injectable transport and monotonic pacing."""

from __future__ import annotations

import asyncio
import time
from collections.abc import Awaitable, Callable, Sequence


class AnimationPacer:
    """One active animation per client; no retries after a flood limit."""

    def __init__(self, interval: float = 2.0, *, clock=time.monotonic, sleep=asyncio.sleep):
        self.interval = max(2.0, interval)
        self.clock = clock
        self.sleep = sleep
        self.next_edit = 0.0
        self.lock = asyncio.Lock()

    async def play(
        self,
        frames: Sequence[str],
        edit: Callable[[str], Awaitable[None]],
        *,
        flood_error: type[Exception],
        max_frames: int = 5,
    ) -> bool:
        if self.lock.locked() or self.clock() < self.next_edit:
            return False
        async with self.lock:
            previous = None
            for frame in frames[: min(5, max(0, max_frames))]:
                if frame == previous:
                    continue
                delay = self.next_edit - self.clock()
                if delay > 0:
                    await self.sleep(delay)
                try:
                    await edit(frame)
                except flood_error as exc:
                    self.next_edit = self.clock() + max(self.interval, float(exc.seconds))
                    return False
                finally:
                    self.next_edit = max(self.next_edit, self.clock() + self.interval)
                previous = frame
        return True


def radar_frames(final: str) -> tuple[str, ...]:
    return tuple(
        "NØX // VITAL SIGNS\n"
        "+-----------------------+\n"
        "|   .     |     .       |\n"
        f"|     {beam}     |\n"
        "|   .     |     .       |\n"
        "+-----------------------+\n"
        f"DISPLAY SWEEP {index}/3"
        for index, beam in enumerate(("----O------", "------O----", "--------O--"), 1)
    ) + (final,)


def demo_frames(kind: str) -> tuple[str, ...]:
    if kind == "matrix":
        rows = ("0101 1100 0010", "1010 0011 1101", "0110 1001 0101")
    elif kind == "glitch":
        rows = ("N_ _ X  ::  01", "N # X   ::  10", "N O X   ::  11")
    elif kind == "decrypt":
        rows = ("# # # # # # #", "N # X # # # #", "N O X : A L I")
    else:
        raise ValueError("Unknown animation")
    return tuple(
        f"NØX // {kind.upper()}\n[ FICTIONAL VISUAL DEMO ]\n\n"
        f"    {row}\n    [{'=' * (i * 4)}{'.' * (12 - i * 4)}]\n"
        for i, row in enumerate(rows, 1)
    ) + ("NØX // TRANSMISSION COMPLETE\nVisual simulation only.\n_ ",)
