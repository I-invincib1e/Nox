"""Tests for environment configuration loading and validation."""

from __future__ import annotations

from pathlib import Path

import pytest

from telebot.config import ConfigError, Settings


def test_missing_credentials_raises_config_error(tmp_path: Path) -> None:
    with pytest.raises(ConfigError, match="API_ID"):
        Settings.from_env(env_path=tmp_path / "missing.env", environ={})

    with pytest.raises(ConfigError, match="API_HASH"):
        Settings.from_env(env_path=None, environ={"API_ID": "12345"})


def test_loads_env_file_and_process_env_overrides(tmp_path: Path) -> None:
    env_file = tmp_path / ".env"
    env_file.write_text(
        "API_ID=11111\n"
        "API_HASH=from_file\n"
        "AI_PROVIDER=gemini\n"
        "OWNER_IDS=101, 202\n",
        encoding="utf-8",
    )
    settings = Settings.from_env(
        env_path=env_file,
        environ={"API_HASH": "from_env", "COMMAND_PREFIX": "!"},
    )
    assert settings.api_id == 11111
    assert settings.api_hash == "from_env"
    assert settings.command_prefix == "!"
    assert settings.owner_ids == (101, 202)
    assert settings.ai_provider == "gemini"
    assert settings.ai_model == "gemini-2.5-flash"
    assert "generativelanguage.googleapis.com" in settings.ai_base_url


def test_provider_defaults_and_validation() -> None:
    ollama = Settings.from_env(
        env_path=None,
        environ={"API_ID": "1", "API_HASH": "abc", "AI_PROVIDER": "ollama"},
    )
    assert ollama.ai_base_url == "http://localhost:11434/v1"
    assert ollama.ai_model == "llama3.2"

    with pytest.raises(ConfigError, match="AI_PROVIDER"):
        Settings.from_env(
            env_path=None,
            environ={"API_ID": "1", "API_HASH": "abc", "AI_PROVIDER": "unknown"},
        )

    with pytest.raises(ConfigError, match="AI_TEMPERATURE"):
        Settings.from_env(
            env_path=None,
            environ={"API_ID": "1", "API_HASH": "abc", "AI_TEMPERATURE": "3.5"},
        )

