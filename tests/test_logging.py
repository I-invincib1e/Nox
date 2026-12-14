"""Tests for enhanced UTF-8 rotating file logging, secret redaction, .logc verbose, and .logs."""

from __future__ import annotations

import logging
from datetime import UTC, datetime
from pathlib import Path

import pytest
from telethon import events
from telethon.tl.types import Chat, User

from telebot.agent.core import AgentCore
from telebot.commands import BotContext, CommandRegistry
from telebot.config import ConfigError, Settings
from telebot.logging_setup import (
    clear_log_file,
    clear_registered_secrets,
    configure_logging,
    get_runtime_log_level,
    read_recent_logs,
    redact_secrets,
    sanitize_preview,
    set_runtime_log_level,
)
from telebot.plugins_loader import load_plugins
from telebot.services.ai import AIService
from telebot.storage import Storage
from tests.test_channels import FakeChannelMsg, FakeTelegram


def test_secret_redaction_and_preview_sanitization() -> None:
    clear_registered_secrets()
    try:
        settings = Settings(
            api_id=123,
            api_hash="supersecret_api_hash_value",
            ai_api_key="AIzaSyFakeSecretGeminiKey1234567890",
            session_string="1BVtsOHwBu-session-secret-token",
            phone_number="+15551234567",
        )
        root = logging.getLogger("telebot.test.redaction")
        log_file = settings.log_file
        cfg = Settings(
            api_id=123,
            api_hash=settings.api_hash,
            ai_api_key=settings.ai_api_key,
            session_string=settings.session_string,
            phone_number=settings.phone_number,
            log_file=None,
        )
        configure_logging(cfg, root_logger=root)

        sample = (
            f"hash={settings.api_hash} key={settings.ai_api_key} "
            "other=sk-abcdefghij1234567890 auth=Bearer tok_secret_123456 "
            f"phone={settings.phone_number}"
        )
        redacted = redact_secrets(sample)
        assert settings.api_hash not in redacted
        assert settings.ai_api_key not in redacted
        assert "sk-abcdefghij1234567890" not in redacted
        assert "tok_secret_123456" not in redacted
        assert settings.phone_number not in redacted
        assert "[REDACTED]" in redacted
        assert log_file == Path("data/logs/telebot.log")

        preview = sanitize_preview("hello\n  world\tNØX  ✨", max_len=20)
        assert "\n" not in preview
        assert preview == "hello world NØX ✨"
        assert len(sanitize_preview("x" * 100, max_len=15)) <= 15
    finally:
        clear_registered_secrets()


def test_rotating_file_logging_unicode_filtering_and_clear(tmp_path: Path) -> None:
    clear_registered_secrets()
    log_path = tmp_path / "logs" / "telebot.log"
    isolated = logging.getLogger("telebot.test.file")
    isolated.propagate = False
    try:
        settings = Settings(
            api_id=1,
            api_hash="secret_hash_98765432",
            ai_api_key="AIzaSyTestKey123456789012345678",
            log_level="INFO",
            log_file=log_path,
            log_max_bytes=16_384,
            log_backup_count=2,
        )
        configured = configure_logging(settings, root_logger=isolated)
        assert configured == log_path
        assert get_runtime_log_level(root_logger=isolated) == "INFO"

        isolated.debug("debug hidden")
        isolated.info("Booted NØX in 🧲 Anime Chat Kingdom ✨")
        isolated.warning("Slow model fallback")
        isolated.error("Failed with key %s", settings.ai_api_key)

        all_lines = read_recent_logs(log_path, lines=20)
        assert len(all_lines) == 3
        assert any("🧲 Anime Chat Kingdom ✨" in line for line in all_lines)
        assert all(settings.ai_api_key not in line for line in all_lines)
        assert any("[REDACTED]" in line for line in all_lines)

        err_lines = read_recent_logs(log_path, lines=20, level_filter="ERROR")
        assert len(err_lines) == 1
        assert "Failed with key" in err_lines[0]

        warn_err_lines = read_recent_logs(log_path, lines=20, level_filter="WARN_OR_ERROR")
        assert len(warn_err_lines) == 2

        assert set_runtime_log_level("debug", root_logger=isolated) == "DEBUG"
        isolated.debug("debug now visible")
        assert any("debug now visible" in line for line in read_recent_logs(log_path, lines=10))

        assert clear_log_file(log_path, root_logger=isolated) is True
        assert read_recent_logs(log_path, lines=10) == []
        isolated.info("after clear still writes")
        assert len(read_recent_logs(log_path, lines=10)) == 1
    finally:
        for h in list(isolated.handlers):
            isolated.removeHandler(h)
            h.close()
        clear_registered_secrets()


def test_invalid_log_level_in_config_raises() -> None:
    with pytest.raises(ConfigError, match="LOG_LEVEL"):
        Settings.from_env(
            env_path=None,
            environ={"API_ID": "1", "API_HASH": "abc", "LOG_LEVEL": "NOPE"},
        )


async def test_logs_command_and_verbose_log_channel(tmp_path: Path) -> None:
    clear_registered_secrets()
    now = datetime.now(UTC)
    me = User(id=100, first_name="Owner", username="owner", bot=False)
    alice = User(id=200, first_name="Alice", username="alice", bot=False)
    dev_group = Chat(id=777, title="Dev Group", photo=None, date=now, participants_count=3, version=1)

    log_path = tmp_path / "logs" / "telebot.log"
    env_file = tmp_path / ".env"
    env_file.write_text(
        "API_ID=123\n"
        "API_HASH=abc123456789\n"
        f"DATABASE_PATH={tmp_path / 'bot.db'}\n"
        f"MEMORY_DATABASE_PATH={tmp_path / 'memory.db'}\n"
        f"LOG_FILE={log_path}\n"
        "LOG_LEVEL=INFO\n",
        encoding="utf-8",
    )
    settings = Settings.from_env(env_file)

    root = logging.getLogger()
    old_handlers = list(root.handlers)
    old_level = root.level
    configure_logging(settings)

    client = FakeTelegram(me, {100: me, 200: alice, -777: dev_group})
    storage = Storage(settings.database_path)
    ai = AIService(settings)
    registry = CommandRegistry()
    agent = AgentCore(client, settings, ai)
    ctx = BotContext(
        client=client,
        settings=settings,
        storage=storage,
        registry=registry,
        ai=ai,
        owner_id=me.id,
        agent=agent,
    )
    agent._log_callback = ctx.emit_log

    async def _dispatch(ev) -> None:
        await registry.dispatch(ctx, ev)

    ctx.add_listener(_dispatch, events.NewMessage())
    load_plugins(ctx)

    try:
        # Link Saved Messages (or any chat) as log channel for testing
        storage.set_log_chat(-100999, "NØX Logs")

        # verbose_only=True is suppressed while verbose is OFF
        assert await ctx.emit_log("NØX // Verbose trace", verbose_only=True) is False
        assert not any("Verbose trace" in msg for _, msg in client.sent)

        # Enable log-channel verbose via .logc verbose on
        v_on = FakeChannelMsg(
            id=1, chat_id=100, sender_id=100, raw_text=".logc verbose on", out=True, is_private=True, chat=me
        )
        await client.emit(v_on)
        assert "ON" in v_on.edited[-1]
        assert ctx.is_log_channel_verbose() is True
        assert await ctx.emit_log("NØX // Verbose trace", verbose_only=True) is True
        assert any("Verbose trace" in msg for _, msg in client.sent)

        # .logs is blocked outside control chats (e.g. a group)
        grp_logs = FakeChannelMsg(
            id=2, chat_id=-777, sender_id=100, raw_text=".logs", out=True, is_group=True, chat=dev_group
        )
        await client.emit(grp_logs)
        assert "available only in Saved Messages" in grp_logs.edited[-1]

        # Write sample warning/error then query .logs and .logs errors
        logging.getLogger("telebot.test.cmd").error("Synthetic test error line")
        tail_ev = FakeChannelMsg(
            id=3, chat_id=100, sender_id=100, raw_text=".logs 10", out=True, is_private=True, chat=me
        )
        await client.emit(tail_ev)
        assert "Recent Logs" in tail_ev.edited[-1]
        assert "Synthetic test error line" in tail_ev.edited[-1]

        err_ev = FakeChannelMsg(
            id=4, chat_id=100, sender_id=100, raw_text=".logs errors 5", out=True, is_private=True, chat=me
        )
        await client.emit(err_ev)
        assert "filter `ERROR`" in err_ev.edited[-1]
        assert "Synthetic test error line" in err_ev.edited[-1]

        # Change runtime level via .logs level DEBUG
        lvl_ev = FakeChannelMsg(
            id=5, chat_id=100, sender_id=100, raw_text=".logs level DEBUG", out=True, is_private=True, chat=me
        )
        await client.emit(lvl_ev)
        assert "DEBUG" in lvl_ev.edited[-1]
        assert get_runtime_log_level() == "DEBUG"
        assert "LOG_LEVEL=DEBUG" in env_file.read_text(encoding="utf-8")

        # Clear log file via .logs clear
        clr_ev = FakeChannelMsg(
            id=6, chat_id=100, sender_id=100, raw_text=".logs clear", out=True, is_private=True, chat=me
        )
        await client.emit(clr_ev)
        assert "Cleared log file" in clr_ev.edited[-1]
    finally:
        await agent.shutdown()
        await ai.close()
        storage.close()
        for h in list(root.handlers):
            if getattr(h, "_telebot_managed", False):
                root.removeHandler(h)
                h.close()
        for h in old_handlers:
            if h not in root.handlers:
                root.addHandler(h)
        root.setLevel(old_level)
        clear_registered_secrets()


async def test_agent_logs_decisions_and_eligibility_skips(
    tmp_path: Path,
    caplog: pytest.LogCaptureFixture,
) -> None:
    caplog.set_level(logging.INFO)
    me = User(id=100, first_name="Owner", username="owner", bot=False)
    alice = User(id=200, first_name="Alice", username="alice", bot=False)
    group = Chat(
        id=555, title="Test Room", photo=None, date=datetime.now(UTC), participants_count=3, version=1
    )

    settings = Settings(
        api_id=1,
        api_hash="hash_value_1234",
        database_path=tmp_path / "bot.db",
        memory_database_path=tmp_path / "memory.db",
        ai_provider="openai",
        ai_api_key="test-key-12345678",
        auto_ai_authorized_participants=frozenset({(-555, 200)}),
        auto_reactions_enabled=False,
    )
    client = FakeTelegram(me, {100: me, 200: alice, -555: group})
    storage = Storage(settings.database_path)
    storage.set_log_chat(-100999, "Logs")
    storage.set_log_verbose(True)
    ai = AIService(settings)
    agent = AgentCore(client, settings, ai)
    ctx = BotContext(
        client=client,
        settings=settings,
        storage=storage,
        registry=CommandRegistry(),
        ai=ai,
        owner_id=me.id,
        agent=agent,
    )
    agent._log_callback = ctx.emit_log

    try:
        # Disabled group skip logs at DEBUG (avoiding INFO spam for unrelated groups)
        ev_skip = FakeChannelMsg(
            id=1,
            chat_id=-555,
            sender_id=200,
            raw_text="hi",
            out=False,
            is_group=True,
            sender=alice,
            chat=group,
        )
        with caplog.at_level(logging.DEBUG):
            agent.enqueue_group_event(ev_skip)
        assert any(
            "Group event skipped" in rec.message
            and "not enabled" in rec.message
            and rec.levelno == logging.DEBUG
            for rec in caplog.records
        )

        # Enabled group that is muted logs skip reason at INFO
        agent.controller.set_group_enabled(-555, "Test Room", True)
        agent.controller.set_group_muted(-555, "Test Room", True)
        agent.enqueue_group_event(ev_skip)
        assert any(
            "Group event skipped" in rec.message and "muted" in rec.message and rec.levelno == logging.INFO
            for rec in caplog.records
        )
        agent.controller.set_group_muted(-555, "Test Room", False)

        async def _fake_complete_json(*args, **kwargs):
            return {
                "action": "REACT",
                "reaction": "👍",
                "should_respond": False,
                "relevance_score": 0.65,
                "reason": "Nice message",
                "style": "casual",
            }

        ai.complete_json = _fake_complete_json  # type: ignore[method-assign]
        acted = await agent.process_group_event(ev_skip)
        assert acted is False
        assert any("action=REACT" in rec.message for rec in caplog.records)
        assert any("Group REACT suppressed" in rec.message for rec in caplog.records)
        assert any("suppressed" in msg for _, msg in client.sent)
    finally:
        await agent.shutdown()
        await ai.close()
        storage.close()
