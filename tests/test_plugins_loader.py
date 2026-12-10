"""Tests for dynamic plugin discovery and loading."""

from __future__ import annotations

from pathlib import Path
from types import SimpleNamespace

from telebot.commands import BotContext, CommandRegistry
from telebot.config import Settings
from telebot.plugins_loader import discover_plugin_names, load_plugins
from telebot.services.ai import AIService
from telebot.storage import Storage


class _FakeClient:
    def __init__(self) -> None:
        self.handlers: list[tuple[object, object]] = []

    def add_event_handler(self, handler, event_builder) -> None:
        self.handlers.append((handler, event_builder))


async def test_builtin_plugins_load_cleanly(tmp_path: Path) -> None:
    settings = Settings(
        api_id=1,
        api_hash="hash",
        database_path=tmp_path / "db.sqlite",
        memory_database_path=tmp_path / "memory.db",
        workspace_root=tmp_path,
    )
    client = _FakeClient()
    storage = Storage(settings.database_path)
    ai = AIService(settings)
    ctx = BotContext(
        client=client,
        settings=settings,
        storage=storage,
        registry=CommandRegistry(),
        ai=ai,
    )

    discovered = discover_plugin_names()
    assert {
        "core",
        "afk",
        "forwarding",
        "monitor",
        "ai_assistant",
        "boot_and_auto",
        "channels",
        "nox_health",
        "nox_animations",
    } <= set(discovered)

    loaded, failed = load_plugins(ctx)
    assert failed == {}
    assert set(loaded) == set(discovered)
    command_names = {spec.name for spec in ctx.registry.list_commands()}
    assert {
        "ping",
        "alive",
        "help",
        "id",
        "afk",
        "unafk",
        "fwd",
        "archive",
        "watch",
        "ai",
        "model",
        "sum",
        "draft",
        "autoreply",
        "boot",
        "auto",
        "logc",
        "gactive",
        "health",
        "matrix",
        "glitch",
        "decrypt",
    } <= command_names

    if ctx.agent is not None:
        await ctx.agent.shutdown()
    await ai.close()
    storage.close()


async def test_broken_plugin_is_isolated(tmp_path: Path, monkeypatch) -> None:
    pkg_dir = tmp_path / "fake_plugins"
    pkg_dir.mkdir()
    (pkg_dir / "__init__.py").write_text("", encoding="utf-8")
    (pkg_dir / "good.py").write_text(
        "def setup(ctx):\n"
        "    @ctx.command('good')\n"
        "    async def _good(c, e, a): pass\n",
        encoding="utf-8",
    )
    (pkg_dir / "broken.py").write_text(
        "def setup(ctx):\n"
        "    raise RuntimeError('broken plugin init')\n",
        encoding="utf-8",
    )

    monkeypatch.syspath_prepend(str(tmp_path))
    import fake_plugins  # type: ignore[import-not-found]

    settings = Settings(api_id=1, api_hash="hash", database_path=tmp_path / "db.sqlite")
    storage = Storage(settings.database_path)
    ai = AIService(settings)
    ctx = BotContext(
        client=_FakeClient(),
        settings=settings,
        storage=storage,
        registry=CommandRegistry(),
        ai=ai,
    )

    loaded, failed = load_plugins(ctx, package=fake_plugins)
    assert loaded == ["good"]
    assert "broken" in failed
    assert "broken plugin init" in failed["broken"]
    assert ctx.registry.get("good") is not None

    await ai.close()
    storage.close()

