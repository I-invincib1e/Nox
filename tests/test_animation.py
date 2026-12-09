import asyncio
import pytest
from telebot.utils.animation import AnimationPacer, demo_frames, radar_frames


class Flood(Exception):
    def __init__(self, seconds):
        self.seconds = seconds


async def test_pacing_and_frame_cap():
    now = [0.0]
    edits = []
    async def sleep(delay):
        now[0] += delay
    async def edit(text):
        edits.append((now[0], text))
    pacer = AnimationPacer(0.1, clock=lambda: now[0], sleep=sleep)
    assert await pacer.play(tuple(map(str, range(8))), edit, flood_error=Flood)
    assert edits == [(0, "0"), (2, "1"), (4, "2"), (6, "3"), (8, "4")]


async def test_flood_stops_and_blocks_next_animation():
    calls = []
    async def edit(text):
        calls.append(text)
        raise Flood(30)
    pacer = AnimationPacer(clock=lambda: 0.0)
    assert not await pacer.play(("one", "two"), edit, flood_error=Flood)
    assert pacer.next_edit == 30
    assert not await pacer.play(("three",), edit, flood_error=Flood)
    assert calls == ["one"]


async def test_no_concurrent_animation():
    pacer = AnimationPacer()
    async def edit(text):
        assert not await pacer.play(("other",), edit, flood_error=Flood)
    assert await pacer.play(("one",), edit, flood_error=Flood)


def test_renderers_are_finite():
    assert radar_frames("REAL REPORT")[-1] == "REAL REPORT"
    for name in ("matrix", "glitch", "decrypt"):
        frames = demo_frames(name)
        assert len(frames) == 4
        assert len(set(frames)) == 4
        assert all(len(frame) < 1000 for frame in frames)
