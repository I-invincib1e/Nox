"""Dynamic plugin discovery and initialization."""

from __future__ import annotations

import importlib
import logging
import pkgutil
from types import ModuleType

import telebot.plugins
from telebot.commands import BotContext

logger = logging.getLogger(__name__)


def discover_plugin_names(package: ModuleType = telebot.plugins) -> list[str]:
    """Return sorted module names inside the plugins package, skipping private modules."""
    names: list[str] = []
    for module_info in pkgutil.iter_modules(package.__path__):
        if module_info.name.startswith("_"):
            continue
        names.append(module_info.name)
    return sorted(names)


def load_plugins(
    ctx: BotContext,
    *,
    package: ModuleType = telebot.plugins,
) -> tuple[list[str], dict[str, str]]:
    """Import every plugin module and call its `setup(ctx)` function."""
    loaded: list[str] = []
    failed: dict[str, str] = {}

    for name in discover_plugin_names(package):
        full_name = f"{package.__name__}.{name}"
        try:
            module = importlib.import_module(full_name)
            setup_fn = getattr(module, "setup", None)
            if not callable(setup_fn):
                raise AttributeError(f"Plugin {full_name} has no callable setup(ctx) function.")
            setup_fn(ctx)
            loaded.append(name)
            logger.info("Loaded plugin: %s", name)
        except Exception as exc:
            logger.exception("Failed to load plugin %s", full_name)
            failed[name] = str(exc)

    ctx.loaded_plugins.extend(loaded)
    ctx.failed_plugins.update(failed)
    return loaded, failed

