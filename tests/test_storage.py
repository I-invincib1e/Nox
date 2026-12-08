"""Tests for SQLite Storage persistence."""

from __future__ import annotations

from pathlib import Path

from telebot.storage import Storage


def test_afk_persistence(tmp_path: Path) -> None:
    store = Storage(tmp_path / "bot.db")
    try:
        initial = store.get_afk()
        assert initial.enabled is False
        assert initial.since is None

        enabled = store.set_afk(True, "Sleeping")
        assert enabled.enabled is True
        assert enabled.reason == "Sleeping"
        assert enabled.since is not None

        disabled = store.set_afk(False)
        assert disabled.enabled is False
        assert disabled.reason == ""
    finally:
        store.close()


def test_forward_watch_and_archive_rules(tmp_path: Path) -> None:
    store = Storage(tmp_path / "bot.db")
    try:
        fwd = store.add_forward_rule(-1001, "Source", -1002, "Target", "urgent")
        assert fwd.enabled is True
        assert store.toggle_forward_rule(fwd.id) is False
        assert store.list_forward_rules(enabled_only=True) == []
        assert store.delete_forward_rule(fwd.id) is True

        watch = store.add_watch_rule("invoice", is_regex=False, chat_id=None)
        assert watch.chat_title == "All Chats"
        assert store.toggle_watch_rule(watch.id) is False
        assert store.delete_watch_rule(watch.id) is True

        arch = store.upsert_archive_rule(-1005, "Work Chat", "local", "Local Database Only")
        assert arch.id > 0
        inserted1 = store.save_archived_message(
            chat_id=-1005,
            chat_title="Work Chat",
            message_id=42,
            sender_name="Alice",
            text="Quarterly deployment checklist",
        )
        inserted2 = store.save_archived_message(
            chat_id=-1005,
            chat_title="Work Chat",
            message_id=42,
            sender_name="Alice",
            text="Duplicate",
        )
        assert inserted1 is True
        assert inserted2 is False
        hits = store.search_archived_messages("deployment")
        assert len(hits) == 1
        assert hits[0].sender_name == "Alice"
    finally:
        store.close()


def test_autoreply_rule_preserves_flags(tmp_path: Path) -> None:
    store = Storage(tmp_path / "bot.db")
    try:
        prompt_only = store.set_autoreply_rule("dm", system_prompt="Be brief.")
        assert prompt_only.enabled is False
        assert prompt_only.system_prompt == "Be brief."

        turned_on = store.set_autoreply_rule("dm", enabled=True)
        assert turned_on.enabled is True
        assert turned_on.system_prompt == "Be brief."
    finally:
        store.close()

