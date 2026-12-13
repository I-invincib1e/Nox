import asyncio
from types import SimpleNamespace
import pytest
from telethon.tl.functions.messages import EditMessageRequest
from telethon.tl.types import MessageEntityPre
from telebot.utils.animation import AnimationPacer, demo_frames, radar_frames
from telebot.utils.telegram_animation import play_terminal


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


async def test_play_terminal_plain_final_clears_pre_entities():
    requests = []

    async def fake_sleep(_delay: float) -> None:
        return None

    class _FakeClient:
        async def __call__(self, req, **_kwargs):
            requests.append(req)
            return SimpleNamespace(id=10)

    class _FakeEvent:
        id = 10
        out = True

        async def get_input_chat(self):
            return "peer"

    ctx = SimpleNamespace(
        client=_FakeClient(),
        animation_pacer=AnimationPacer(0.0, clock=lambda: 10.0, sleep=fake_sleep),
    )
    ok = await play_terminal(ctx, _FakeEvent(), ("STAGE 1", "BRAILLE ART"), plain_final=True)
    assert ok is True
    assert len(requests) == 2
    assert isinstance(requests[0], EditMessageRequest)
    assert len(requests[0].entities) == 1
    assert isinstance(requests[0].entities[0], MessageEntityPre)
    assert requests[1].message == "BRAILLE ART"
    assert requests[1].entities == []
