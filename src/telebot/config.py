"""Typed environment configuration for the Telegram userbot."""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from dotenv import dotenv_values, set_key

_PROVIDER_DEFAULTS: dict[str, tuple[str, str]] = {
    "openai": ("https://api.openai.com/v1", "gpt-4o-mini"),
    "gemini": ("https://generativelanguage.googleapis.com/v1beta", "gemini-2.5-flash"),
    "ollama": ("http://localhost:11434/v1", "llama3.2"),
}

GEMINI_MODEL_ALIASES: dict[str, str] = {
    "flash": "gemini-2.5-flash",
    "lite": "gemini-2.5-flash-lite",
    "pro": "gemini-2.5-pro",
    "flash-latest": "gemini-flash-latest",
    "lite-latest": "gemini-flash-lite-latest",
    "pro-latest": "gemini-pro-latest",
    "3-flash": "gemini-3-flash-preview",
    "3.1-pro": "gemini-3.1-pro-preview",
    "3.1-lite": "gemini-3.1-flash-lite",
    "3.5-flash": "gemini-3.5-flash",
    "3.5-lite": "gemini-3.5-flash-lite",
    "3.6-flash": "gemini-3.6-flash",
    "3.7-flash": "gemini-3.7-flash",
    "3.8-flash": "gemini-3.8-flash",
    "4-hydrogen": "gemini-4-hydrogen",
    "hydrogen": "gemini-4-hydrogen",
    "4-carbon": "gemini-4-carbon",
    "carbon": "gemini-4-carbon",
    "4-argon": "gemini-4-argon",
    "argon": "gemini-4-argon",
    "4-neon": "gemini-4-neon",
    "neon": "gemini-4-neon",
    "gemma-31b": "gemma-4-31b-it",
    "gemma-26b": "gemma-4-26b-a4b-it",
    "deep-research": "deep-research-preview-04-2026",
}

GEMINI_CURATED_MODELS: tuple[str, ...] = (
    "gemini-4-hydrogen",
    "gemini-4-carbon",
    "gemini-4-argon",
    "gemini-4-neon",
    "gemini-3.8-flash",
    "gemini-3.7-flash",
    "gemini-3.6-flash",
    "gemini-3.5-flash",
    "gemini-3.5-flash-lite",
    "gemini-3.1-pro-preview",
    "gemini-3.1-flash-lite",
    "gemini-3-flash-preview",
    "gemini-2.5-pro",
    "gemini-2.5-flash",
    "gemini-2.5-flash-lite",
    "gemini-flash-latest",
    "gemini-flash-lite-latest",
    "gemini-pro-latest",
    "gemma-4-31b-it",
    "gemma-4-26b-a4b-it",
    "deep-research-preview-04-2026",
)

_GEMINI_DEFAULT_FALLBACKS: tuple[str, ...] = (
    "gemini-3.5-flash-lite",
    "gemini-3.1-flash-lite",
    "gemini-flash-lite-latest",
)


def resolve_model_name(raw: str, provider: str) -> str:
    """Resolve short aliases (like 'hydrogen' or 'pro') for Gemini, or pass model IDs through."""
    cleaned = raw.strip()
    if provider == "gemini":
        return GEMINI_MODEL_ALIASES.get(cleaned.lower(), cleaned)
    return cleaned


def persist_env_setting(env_path: Path | None, key: str, value: str) -> bool:
    """Update a setting in `.env` when an env file is active."""
    if env_path is None or not env_path.is_file():
        return False
    set_key(str(env_path), key, value, quote_mode="never")
    return True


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
            raise ConfigError(
                "AUTO_AI_AUTHORIZED_PARTICIPANTS expects negative chat ID:positive user ID pairs."
            ) from exc
        pairs.add((chat, user))
    return frozenset(pairs)


def format_participant_pairs(pairs: frozenset[tuple[int, int]]) -> str:
    """Serialize (chat_id, user_id) pairs for AUTO_AI_AUTHORIZED_PARTICIPANTS."""
    return ",".join(f"{chat}:{user}" for chat, user in sorted(pairs))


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


def _parse_model_list(raw: str | None, provider: str) -> tuple[str, ...]:
    if raw is None:
        return _GEMINI_DEFAULT_FALLBACKS if provider == "gemini" else ()
    stripped = raw.strip()
    if not stripped or stripped.lower() in {"off", "none"}:
        return ()
    models: list[str] = []
    for item in stripped.split(","):
        if not item.strip():
            continue
        resolved = resolve_model_name(item, provider)
        if resolved not in models:
            models.append(resolved)
    return tuple(models)


def _load_system_prompt(raw_prompt: str | None, prompt_file_raw: str | None, default: str) -> str:
    if prompt_file_raw and prompt_file_raw.strip():
        file_path = Path(prompt_file_raw.strip())
        if file_path.is_file():
            content = file_path.read_text(encoding="utf-8").strip()
            if content:
                return content
    cleaned = (raw_prompt or "").strip()
    return cleaned or default


def _parse_log_level(raw: str | None) -> str:
    cleaned = (raw or "INFO").strip().upper()
    if cleaned not in {"DEBUG", "INFO", "WARNING", "WARN", "ERROR", "CRITICAL"}:
        raise ConfigError(f"LOG_LEVEL must be one of DEBUG, INFO, WARNING, ERROR, CRITICAL; got {raw!r}.")
    return "WARNING" if cleaned == "WARN" else cleaned


def _parse_log_file(raw: str | None) -> Path | None:
    if raw is None:
        return Path("data/logs/telebot.log")
    stripped = raw.strip()
    if not stripped:
        return Path("data/logs/telebot.log")
    if stripped.lower() in {"off", "none", "false"}:
        return None
    return Path(stripped)


@dataclass(frozen=True, slots=True)
class Settings:
    """Validated runtime settings loaded from environment variables and `.env`."""

    api_id: int
    api_hash: str
    session_name: str = "userbot"
    session_string: str = ""
    phone_number: str = ""
    bot_mode: str = "auto"
    bot_token: str = ""
    bot_sync_commands: bool = True
    command_prefix: str = "."
    command_prefixes: tuple[str, ...] = (".", "/")
    database_path: Path = Path("data/userbot.db")
    memory_database_path: Path = Path("data/memory.db")
    workspace_root: Path = Path(".")
    log_level: str = "INFO"
    log_file: Path | None = Path("data/logs/telebot.log")
    log_max_bytes: int = 5 * 1024 * 1024
    log_backup_count: int = 5
    log_channel_verbose: bool = False
    owner_ids: tuple[int, ...] = ()
    afk_cooldown_seconds: int = 300
    afk_auto_clear: bool = True
    alert_target: str = "me"
    archive_target: str = "me"
    ai_provider: str = "openai"
    ai_api_key: str = ""
    ai_base_url: str = "https://api.openai.com/v1"
    ai_model: str = "gpt-4o-mini"
    ai_fallback_models: tuple[str, ...] = ()
    ai_embedding_model: str = "gemini-embedding-001"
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
    auto_default_hourly_limit: int = 0
    auto_global_hourly_limit: int = 0
    auto_group_cooldown_seconds: int = 0
    auto_reactions_enabled: bool = False
    auto_memory_digest_every: int = 12
    auto_ai_authorized_participants: frozenset[tuple[int, int]] = frozenset()

    @property
    def is_bot_mode(self) -> bool:
        """Return True when running as a standard Bot API account via BOT_TOKEN."""
        if self.bot_mode == "bot":
            return True
        if self.bot_mode == "userbot":
            return False
        return bool(self.bot_token)

    @property
    def session_path(self) -> Path:
        """Filesystem path for the local SQLite Telethon session file."""
        suffix = "_bot" if self.is_bot_mode else ""
        return Path("data") / f"{self.session_name}{suffix}"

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
        bot_mode = (merged.get("BOT_MODE") or "auto").strip().lower()
        if bot_mode not in {"auto", "userbot", "bot"}:
            raise ConfigError(f"BOT_MODE must be one of 'auto', 'userbot', 'bot'; got {bot_mode!r}.")
        bot_token = (merged.get("BOT_TOKEN") or merged.get("TELEGRAM_BOT_TOKEN") or "").strip()
        bot_sync_commands = _parse_bool(merged.get("BOT_SYNC_COMMANDS"), True, "BOT_SYNC_COMMANDS")
        owner_ids = _parse_int_tuple(merged.get("OWNER_IDS"), "OWNER_IDS")
        effective_bot = bot_mode == "bot" or (bot_mode == "auto" and bool(bot_token))
        if bot_mode == "bot" and not bot_token:
            raise ConfigError("BOT_TOKEN is required when BOT_MODE=bot.")
        if effective_bot and not owner_ids:
            raise ConfigError(
                "OWNER_IDS is required in Normal Bot mode so only trusted operators control NØX."
            )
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
        raw_model = (merged.get("AI_MODEL") or "").strip() or default_model
        ai_model = resolve_model_name(raw_model, ai_provider)
        ai_fallback_models = _parse_model_list(merged.get("AI_FALLBACK_MODELS"), ai_provider)
        ai_embedding_model = (merged.get("AI_EMBEDDING_MODEL") or "").strip() or "gemini-embedding-001"
        prompt_file_raw = (merged.get("AI_SYSTEM_PROMPT_FILE") or "").strip()
        if not prompt_file_raw and Path("prompts/system_prompt.md").is_file() and env_path is not None:
            prompt_file_raw = "prompts/system_prompt.md"
        prompt_file = Path(prompt_file_raw) if prompt_file_raw else None
        ai_system_prompt = _load_system_prompt(
            merged.get("AI_SYSTEM_PROMPT"),
            prompt_file_raw,
            str(cls.__dataclass_fields__["ai_system_prompt"].default),
        )

        return cls(
            api_id=api_id,
            api_hash=api_hash,
            session_name=session_name,
            session_string=(merged.get("SESSION_STRING") or "").strip(),
            phone_number=(merged.get("PHONE_NUMBER") or "").strip(),
            bot_mode=bot_mode,
            bot_token=bot_token,
            bot_sync_commands=bot_sync_commands,
            command_prefix=command_prefix,
            command_prefixes=command_prefixes,
            database_path=Path((merged.get("DATABASE_PATH") or "data/userbot.db").strip()),
            memory_database_path=Path((merged.get("MEMORY_DATABASE_PATH") or "data/memory.db").strip()),
            workspace_root=Path((merged.get("AGENT_WORKSPACE_DIR") or ".").strip()),
            log_level=_parse_log_level(merged.get("LOG_LEVEL")),
            log_file=_parse_log_file(merged.get("LOG_FILE")),
            log_max_bytes=_parse_int(
                merged.get("LOG_MAX_BYTES"), 5 * 1024 * 1024, "LOG_MAX_BYTES", min_value=1024
            ),
            log_backup_count=_parse_int(merged.get("LOG_BACKUP_COUNT"), 5, "LOG_BACKUP_COUNT", min_value=0),
            log_channel_verbose=_parse_bool(merged.get("LOG_CHANNEL_VERBOSE"), False, "LOG_CHANNEL_VERBOSE"),
            owner_ids=owner_ids,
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
            ai_fallback_models=ai_fallback_models,
            ai_embedding_model=ai_embedding_model,
            ai_system_prompt=ai_system_prompt,
            ai_system_prompt_file=prompt_file,
            env_file=loaded_env_file,
            ai_max_tokens=_parse_int(merged.get("AI_MAX_TOKENS"), 1200, "AI_MAX_TOKENS", min_value=1),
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
            auto_boot_on_start=_parse_bool(merged.get("AUTO_BOOT_ON_START"), True, "AUTO_BOOT_ON_START"),
            auto_default_hourly_limit=_parse_int(
                merged.get("AUTO_DEFAULT_HOURLY_LIMIT"), 0, "AUTO_DEFAULT_HOURLY_LIMIT", min_value=0
            ),
            auto_global_hourly_limit=_parse_int(
                merged.get("AUTO_GLOBAL_HOURLY_LIMIT"), 0, "AUTO_GLOBAL_HOURLY_LIMIT", min_value=0
            ),
            auto_reactions_enabled=_parse_bool(
                merged.get("AUTO_REACTIONS_ENABLED"), False, "AUTO_REACTIONS_ENABLED"
            ),
            auto_memory_digest_every=_parse_int(
                merged.get("AUTO_MEMORY_DIGEST_EVERY"),
                12,
                "AUTO_MEMORY_DIGEST_EVERY",
                min_value=0,
            ),
            auto_ai_authorized_participants=_parse_participant_pairs(
                merged.get("AUTO_AI_AUTHORIZED_PARTICIPANTS")
            ),
            auto_group_cooldown_seconds=_parse_int(
                merged.get("AUTO_GROUP_COOLDOWN_SECONDS"),
                0,
                "AUTO_GROUP_COOLDOWN_SECONDS",
                min_value=0,
            ),
        )
