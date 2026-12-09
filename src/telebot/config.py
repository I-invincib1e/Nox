"""Typed environment configuration for the Telegram userbot."""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path
from typing import Mapping

from dotenv import dotenv_values

_PROVIDER_DEFAULTS: dict[str, tuple[str, str]] = {
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-2.5-flash"),
    "ollama": ("http://localhost:11434/v1", "llama3.2"),
}


class ConfigError(ValueError):
    """Raised when required userbot configuration is missing or invalid."""


def _parse_bool(raw: str | None, default: bool, name: str) -> bool:
    if raw is None or raw.strip() == "":
        return default
    normalized = raw.strip().lower()
    if normalized in {"1", "true", "yes", "on"}:
        return True
    if normalized in {"0", "false", "no", "off"}:
        return False
    raise ConfigError(f"{name} must be a boolean (true/false), got {raw!r}.")


def _parse_int(
    raw: str | None,
    default: int | None,
    name: str,
    *,
    min_value: int | None = None,
) -> int:
    if raw is None or raw.strip() == "":
        if default is None:
            raise ConfigError(f"{name} is required.")
        value = default
    else:
        try:
            value = int(raw.strip())
        except ValueError as exc:
            raise ConfigError(f"{name} must be an integer, got {raw!r}.") from exc
    if min_value is not None and value < min_value:
        raise ConfigError(f"{name} must be >= {min_value}, got {value}.")
    return value


def _parse_float(
    raw: str | None,
    default: float,
    name: str,
    *,
    min_value: float | None = None,
    max_value: float | None = None,
) -> float:
    if raw is None or raw.strip() == "":
        value = default
    else:
        try:
            value = float(raw.strip())
        except ValueError as exc:
            raise ConfigError(f"{name} must be a number, got {raw!r}.") from exc
    if min_value is not None and value < min_value:
        raise ConfigError(f"{name} must be >= {min_value}, got {value}.")
    if max_value is not None and value > max_value:
        raise ConfigError(f"{name} must be <= {max_value}, got {value}.")
    return value


def _parse_int_tuple(raw: str | None, name: str) -> tuple[int, ...]:
    if not raw or not raw.strip():
        return ()
    values: list[int] = []
    for item in raw.split(","):
        stripped = item.strip()
        if not stripped:
            continue
        try:
            values.append(int(stripped))
        except ValueError as exc:
            raise ConfigError(f"{name} contains non-integer user ID {stripped!r}.") from exc
    return tuple(values)


def _parse_participant_pairs(raw: str | None) -> frozenset[tuple[int, int]]:
    """Parse chat_id:user_id pairs; no wildcard or cross-chat authorization."""
    pairs: set[tuple[int, int]] = set()
    for item in (raw or "").split(","):
        if not item.strip():
            continue
        try:
            chat, user = (int(value.strip()) for value in item.split(":"))
            if chat >= 0 or user <= 0:
                raise ValueError
        except ValueError as exc:
            raise ConfigError("AUTO_AI_AUTHORIZED_PARTICIPANTS expects negative chat ID:positive user ID pairs.") from exc
        pairs.add((chat, user))
    return frozenset(pairs)


def _parse_prefixes(raw: str | None, primary: str) -> tuple[str, ...]:
    if not raw or not raw.strip():
        return (primary,) if primary == "/" else (primary, "/")
    prefixes: list[str] = []
    for item in raw.split(","):
        cleaned = item.strip()
        if not cleaned:
            continue
        if any(ch.isspace() for ch in cleaned):
            raise ConfigError(f"COMMAND_PREFIXES entry cannot contain whitespace: {cleaned!r}.")
        if cleaned not in prefixes:
            prefixes.append(cleaned)
    if primary not in prefixes:
        prefixes.insert(0, primary)
    return tuple(prefixes)


def _load_system_prompt(raw_prompt: str | None, prompt_file_raw: str | None, default: str) -> str:
    if prompt_file_raw and prompt_file_raw.strip():
        file_path = Path(prompt_file_raw.strip())
        if file_path.is_file():
            content = file_path.read_text(encoding="utf-8").strip()
            if content:
                return content
    cleaned = (raw_prompt or "").strip()
    return cleaned or default


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated runtime settings loaded from environment variables and `.env`."""

    api_id: int
    api_hash: str
    session_name: str = "userbot"
    session_string: str = ""
    phone_number: str = ""
    command_prefix: str = "."
    command_prefixes: tuple[str, ...] = (".", "/")
    database_path: Path = Path("data/userbot.db")
    memory_database_path: Path = Path("data/memory.db")
    workspace_root: Path = Path(".")
    log_level: str = "INFO"
    owner_ids: tuple[int, ...] = ()
    afk_cooldown_seconds: int = 300
    afk_auto_clear: bool = True
    alert_target: str = "me"
    archive_target: str = "me"
    ai_provider: str = "openai"
    ai_api_key: str = ""
    ai_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "gpt-4o-mini"
    ai_system_prompt: str = (
        "You are a helpful, concise personal Telegram assistant. "
        "Keep replies clear and brief unless asked for detail."
    )
    ai_system_prompt_file: Path | None = None
    env_file: Path | None = None
    ai_max_tokens: int = 1200
    ai_temperature: float = 0.7
    ai_timeout_seconds: float = 30.0
    ai_autoreply_cooldown: int = 20
    auto_boot_on_start: bool = True
    auto_default_hourly_limit: int = 5
    auto_global_hourly_limit: int = 20
    auto_group_cooldown_seconds: int = 15
    auto_reactions_enabled: bool = False
    auto_ai_authorized_participants: frozenset[tuple[int, int]] = frozenset()

    @property
    def session_path(self) -> Path:
        """Filesystem path for the local SQLite Telethon session file."""
        return Path("data") / self.session_name

    @classmethod
    def from_env(
        cls,
        env_path: str | Path | None = ".env",
        environ: Mapping[str, str] | None = None,
    ) -> Settings:
        """Load and validate settings from `.env` merged with process environment."""
        merged: dict[str, str] = {}
        loaded_env_file: Path | None = None
        if env_path is not None:
            path = Path(env_path)
            if path.is_file():
                loaded_env_file = path
                for key, value in dotenv_values(path).items():
                    if value is not None:
                        merged[key] = value

        source_env = os.environ if environ is None else environ
        merged.update(source_env)

        api_id = _parse_int(merged.get("API_ID"), None, "API_ID", min_value=1)
        api_hash = (merged.get("API_HASH") or "").strip()
        if not api_hash:
            raise ConfigError("API_HASH is required. Get one from https://my.telegram.org.")

        session_name = (merged.get("SESSION_NAME") or "userbot").strip() or "userbot"
        command_prefix = (merged.get("COMMAND_PREFIX") or ".").strip()
        if not command_prefix or any(ch.isspace() for ch in command_prefix):
            raise ConfigError("COMMAND_PREFIX must be non-empty without whitespace.")
        command_prefixes = _parse_prefixes(merged.get("COMMAND_PREFIXES"), command_prefix)

        ai_provider = (merged.get("AI_PROVIDER") or "openai").strip().lower()
        if ai_provider not in _PROVIDER_DEFAULTS:
            supported = ", ".join(sorted(_PROVIDER_DEFAULTS))
            raise ConfigError(f"AI_PROVIDER must be one of: {supported}. Got {ai_provider!r}.")

        default_base_url, default_model = _PROVIDER_DEFAULTS[ai_provider]
        ai_base_url = (merged.get("AI_BASE_URL") or "").strip() or default_base_url
        ai_model = (merged.get("AI_MODEL") or "").strip() or default_model
        prompt_file_raw = (merged.get("AI_SYSTEM_PROMPT_FILE") or "").strip()
        if not prompt_file_raw and Path("prompts/system_prompt.md").is_file() and env_path is not None:
            prompt_file_raw = "prompts/system_prompt.md"
        prompt_file = Path(prompt_file_raw) if prompt_file_raw else None
        ai_system_prompt = _load_system_prompt(
            merged.get("AI_SYSTEM_PROMPT"), prompt_file_raw, str(cls.__dataclass_fields__["ai_system_prompt"].default)
        )

        return cls(
            api_id=api_id,
            api_hash=api_hash,
            session_name=session_name,
            session_string=(merged.get("SESSION_STRING") or "").strip(),
            phone_number=(merged.get("PHONE_NUMBER") or "").strip(),
            command_prefix=command_prefix,
            command_prefixes=command_prefixes,
            database_path=Path((merged.get("DATABASE_PATH") or "data/userbot.db").strip()),
            memory_database_path=Path(
                (merged.get("MEMORY_DATABASE_PATH") or "data/memory.db").strip()
            ),
            workspace_root=Path((merged.get("AGENT_WORKSPACE_DIR") or ".").strip()),
            log_level=(merged.get("LOG_LEVEL") or "INFO").strip().upper(),
            owner_ids=_parse_int_tuple(merged.get("OWNER_IDS"), "OWNER_IDS"),
            afk_cooldown_seconds=_parse_int(
                merged.get("AFK_COOLDOWN_SECONDS"), 300, "AFK_COOLDOWN_SECONDS", min_value=0
            ),
            afk_auto_clear=_parse_bool(merged.get("AFK_AUTO_CLEAR"), True, "AFK_AUTO_CLEAR"),
            alert_target=(merged.get("ALERT_TARGET") or "me").strip() or "me",
            archive_target=(merged.get("ARCHIVE_TARGET") or "me").strip() or "me",
            ai_provider=ai_provider,
            ai_api_key=(merged.get("AI_API_KEY") or "").strip(),
            ai_base_url=ai_base_url.rstrip("/"),
            ai_model=ai_model,
            ai_system_prompt=ai_system_prompt,
            ai_system_prompt_file=prompt_file,
            env_file=loaded_env_file,
            ai_max_tokens=_parse_int(
                merged.get("AI_MAX_TOKENS"), 1200, "AI_MAX_TOKENS", min_value=1
            ),
            ai_temperature=_parse_float(
                merged.get("AI_TEMPERATURE"),
                0.7,
                "AI_TEMPERATURE",
                min_value=0.0,
                max_value=2.0,
            ),
            ai_timeout_seconds=_parse_float(
                merged.get("AI_TIMEOUT_SECONDS"),
                30.0,
                "AI_TIMEOUT_SECONDS",
                min_value=1.0,
            ),
            ai_autoreply_cooldown=_parse_int(
                merged.get("AI_AUTOREPLY_COOLDOWN"), 20, "AI_AUTOREPLY_COOLDOWN", min_value=0
            ),
            auto_boot_on_start=_parse_bool(
                merged.get("AUTO_BOOT_ON_START"), True, "AUTO_BOOT_ON_START"
            ),
            auto_default_hourly_limit=_parse_int(
                merged.get("AUTO_DEFAULT_HOURLY_LIMIT"), 5, "AUTO_DEFAULT_HOURLY_LIMIT", min_value=1
            ),
            auto_global_hourly_limit=_parse_int(
                merged.get("AUTO_GLOBAL_HOURLY_LIMIT"), 20, "AUTO_GLOBAL_HOURLY_LIMIT", min_value=1
            ),
            auto_reactions_enabled=_parse_bool(
                merged.get("AUTO_REACTIONS_ENABLED"), False, "AUTO_REACTIONS_ENABLED"
            ),
            auto_ai_authorized_participants=_parse_participant_pairs(
                merged.get("AUTO_AI_AUTHORIZED_PARTICIPANTS")
            ),
            auto_group_cooldown_seconds=_parse_int(
                merged.get("AUTO_GROUP_COOLDOWN_SECONDS"),
                15,
                "AUTO_GROUP_COOLDOWN_SECONDS",
                min_value=0,
            ),
        )

