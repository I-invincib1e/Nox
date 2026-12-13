"""Tests for Telegram utility helpers and client initialization."""

from __future__ import annotations

from pathlib import Path
from datetime import datetime, timezone

from telethon.sessions import StringSession
from telethon.tl.types import Channel, ChatPhotoEmpty

from telebot.client import create_client, main
from telebot.config import Settings
from telebot.utils.telegram import message_link, resolve_chat, split_command_args, split_message


def test_split_message_respects_boundaries() -> None:
    short = "hello world"
    assert split_message(short, max_length=20) == ["hello world"]

    text = "alpha\nbeta\ngamma delta epsilon"
    chunks = split_message(text, max_length=12)
    assert all(len(c) <= 12 for c in chunks)
    assert "alpha" in chunks[0]
    assert "epsilon" in chunks[-1]


def test_split_command_args_preserves_backslashes_and_quotes() -> None:
    tokens = split_command_args(r'add "My Source" me outage\s+#\d+')
    assert tokens == ["add", "My Source", "me", r"outage\s+#\d+"]


def test_message_link_formats() -> None:
    assert message_link(-1001234567890, 42, "mychan") == "https://t.me/mychan/42"
    assert message_link(-1001234567890, 42) == "https://t.me/c/1234567890/42"
    assert message_link(200, 42) == ""


def test_create_client_with_local_session_and_string_session(tmp_path: Path, monkeypatch) -> None:
    monkeypatch.chdir(tmp_path)
    local_cfg = Settings(api_id=12345, api_hash="abc", session_name="test_sess")
    client = create_client(local_cfg)
    assert client.api_id == 12345
    assert (tmp_path / "data" / "test_sess.session").exists()
    client.session.close()

    # Valid empty StringSession accepted by Telethon
    str_session = StringSession.save(StringSession())
    str_cfg = Settings(api_id=12345, api_hash="abc", session_string=str_session)
    client2 = create_client(str_cfg)
    assert client2.api_id == 12345


def test_cli_main_reports_missing_config(tmp_path: Path, monkeypatch, capsys) -> None:
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("API_ID", raising=False)
    monkeypatch.delenv("API_HASH", raising=False)
    code = main()
    captured = capsys.readouterr()
    assert code == 1
    assert "Configuration error:" in captured.err
    assert "my.telegram.org" in captured.err


async def test_resolve_chat_supports_tme_links_and_dialog_refresh() -> None:
    chan = Channel(
        id=9001,
        title="My Log Channel",
        photo=ChatPhotoEmpty(),
        date=datetime.now(timezone.utc),
        username="mylogchan",
    )

    class _LazyClient:
        def __init__(self) -> None:
            self.refreshed = False

        async def get_dialogs(self, limit: int = 100):
            self.refreshed = True
            return []

        async def get_entity(self, lookup):
            if not self.refreshed:
                raise ValueError("not cached yet")
            if lookup in (-1000000009001, "@mylogchan"):
                return chan
            raise KeyError(lookup)

    client = _LazyClient()
    pid, title = await resolve_chat(client, "https://t.me/c/9001/12")
    assert pid == -1000000009001
    assert title == "My Log Channel"

    pid2, title2 = await resolve_chat(client, "https://t.me/mylogchan/4")
    assert pid2 == -1000000009001
    assert title2 == "My Log Channel"

    pid3, _ = await resolve_chat(client, "9001")
    assert pid3 == -1000000009001
