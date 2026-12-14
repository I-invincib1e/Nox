"""Structured UTF-8 console and rotating file logging with secret redaction."""

from __future__ import annotations

import logging
import re
import sys
from collections import deque
from logging.handlers import RotatingFileHandler
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from telebot.config import Settings

_MANAGED_ATTR = "_telebot_managed"
_VALID_LEVELS = frozenset({"DEBUG", "INFO", "WARNING", "ERROR", "CRITICAL"})

_SECRET_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"AIza[0-9A-Za-z_-]{20,}"),
    re.compile(r"\bsk-[0-9A-Za-z_-]{16,}"),
    re.compile(r"\b\d{8,12}:[A-Za-z0-9_-]{30,}\b"),
    re.compile(r"(?i)\b(bearer\s+)[0-9A-Za-z._-]{12,}"),
    re.compile(r"(?i)(x-goog-api-key['\":=\s]+)[0-9A-Za-z_-]{8,}"),
)

_REGISTERED_SECRETS: set[str] = set()

_ANSI_RESET = "\033[0m"
_ANSI_COLORS = {
    logging.DEBUG: "\033[36m",  # Cyan
    logging.INFO: "\033[32m",  # Green
    logging.WARNING: "\033[33m",  # Yellow
    logging.ERROR: "\033[31m",  # Red
    logging.CRITICAL: "\033[1;31m",
}


def register_secret(value: str | None) -> None:
    """Register a sensitive literal (>= 8 chars) to scrub from logs."""
    if not value:
        return
    cleaned = value.strip()
    if len(cleaned) >= 8:
        _REGISTERED_SECRETS.add(cleaned)


def register_settings_secrets(settings: Settings) -> None:
    """Register credential fields from Settings for redaction."""
    register_secret(settings.api_hash)
    register_secret(settings.ai_api_key)
    register_secret(settings.bot_token)
    register_secret(settings.session_string)
    register_secret(settings.phone_number)


def clear_registered_secrets() -> None:
    """Clear registered secret literals (primarily for isolated tests)."""
    _REGISTERED_SECRETS.clear()


def redact_secrets(text: str) -> str:
    """Scrub registered credentials and common API key patterns from text."""
    if not text:
        return text
    result = text
    for secret in sorted(_REGISTERED_SECRETS, key=len, reverse=True):
        if secret in result:
            result = result.replace(secret, "[REDACTED]")
    result = _SECRET_PATTERNS[0].sub("[REDACTED]", result)
    result = _SECRET_PATTERNS[1].sub("[REDACTED]", result)
    result = _SECRET_PATTERNS[2].sub("[REDACTED]", result)
    result = _SECRET_PATTERNS[3].sub(r"\1[REDACTED]", result)
    result = _SECRET_PATTERNS[4].sub(r"\1[REDACTED]", result)
    return result


def sanitize_preview(text: str | None, max_len: int = 96) -> str:
    """Collapse whitespace/control chars into a safe single-line log preview."""
    if not text:
        return ""
    cleaned = "".join(ch if ch >= " " else " " for ch in text)
    collapsed = redact_secrets(" ".join(cleaned.split()).strip())
    if len(collapsed) <= max_len:
        return collapsed
    return collapsed[: max(1, max_len - 3)].rstrip() + "..."


def short_logger_name(name: str) -> str:
    """Trim the 'telebot.' package prefix for concise log columns."""
    if name.startswith("telebot."):
        return name[len("telebot.") :]
    return name


class _RedactingFormatter(logging.Formatter):
    """Formats records with short logger names, optional TTY color, and secret redaction."""

    def __init__(
        self,
        fmt: str,
        *,
        datefmt: str | None = None,
        use_color: bool = False,
    ) -> None:
        super().__init__(fmt=fmt, datefmt=datefmt)
        self._use_color = use_color

    def format(self, record: logging.LogRecord) -> str:
        record.short_name = short_logger_name(record.name)
        formatted = redact_secrets(super().format(record))
        if self._use_color:
            color = _ANSI_COLORS.get(record.levelno)
            if color:
                level_tag = f"{record.levelname:<7}"
                formatted = formatted.replace(level_tag, f"{color}{level_tag}{_ANSI_RESET}", 1)
        return formatted


def _tune_third_party_loggers(level: int) -> None:
    """Keep verbose transport libraries quiet unless DEBUG logging is active."""
    noisy_level = logging.INFO if level <= logging.DEBUG else logging.WARNING
    for name in ("telethon", "httpx", "httpcore"):
        logging.getLogger(name).setLevel(noisy_level)


def _supports_color(stream: object) -> bool:
    isatty = getattr(stream, "isatty", None)
    return bool(callable(isatty) and isatty())


def configure_logging(settings: Settings, *, root_logger: logging.Logger | None = None) -> Path | None:
    """Configure UTF-8 console logging and optional rotating file logging."""
    register_settings_secrets(settings)
    level = getattr(logging, settings.log_level.upper(), logging.INFO)
    target_root = root_logger or logging.getLogger()
    target_root.setLevel(level)

    # Remove previously installed managed handlers without disturbing test/external handlers.
    for existing in list(target_root.handlers):
        if getattr(existing, _MANAGED_ATTR, False):
            target_root.removeHandler(existing)
            try:
                existing.close()
            except Exception:
                pass

    reconfigure = getattr(sys.stderr, "reconfigure", None)
    if callable(reconfigure):
        try:
            reconfigure(encoding="utf-8", errors="replace")
        except Exception:
            pass

    console_handler = logging.StreamHandler(sys.stderr)
    console_handler.setLevel(level)
    setattr(console_handler, _MANAGED_ATTR, True)
    console_handler.setFormatter(
        _RedactingFormatter(
            "%(asctime)s | %(levelname)-7s | %(short_name)-22s | %(message)s",
            datefmt="%H:%M:%S",
            use_color=_supports_color(sys.stderr),
        )
    )
    target_root.addHandler(console_handler)

    configured_path: Path | None = None
    if settings.log_file is not None:
        log_path = Path(settings.log_file)
        log_path.parent.mkdir(parents=True, exist_ok=True)
        file_handler = RotatingFileHandler(
            log_path,
            maxBytes=settings.log_max_bytes,
            backupCount=settings.log_backup_count,
            encoding="utf-8",
        )
        file_handler.setLevel(level)
        setattr(file_handler, _MANAGED_ATTR, True)
        file_handler.setFormatter(
            _RedactingFormatter(
                "%(asctime)s.%(msecs)03d | %(levelname)-8s | %(name)s | %(message)s",
                datefmt="%Y-%m-%d %H:%M:%S",
                use_color=False,
            )
        )
        target_root.addHandler(file_handler)
        configured_path = log_path

    _tune_third_party_loggers(level)
    return configured_path


def set_runtime_log_level(level_name: str, *, root_logger: logging.Logger | None = None) -> str:
    """Validate and apply a new log level across root and managed handlers."""
    cleaned = level_name.strip().upper()
    if cleaned == "WARN":
        cleaned = "WARNING"
    if cleaned not in _VALID_LEVELS:
        raise ValueError("Log level must be one of: DEBUG, INFO, WARNING, ERROR, CRITICAL.")

    numeric = getattr(logging, cleaned)
    target_root = root_logger or logging.getLogger()
    target_root.setLevel(numeric)
    for handler in target_root.handlers:
        if getattr(handler, _MANAGED_ATTR, False):
            handler.setLevel(numeric)
    _tune_third_party_loggers(numeric)
    return cleaned


def get_runtime_log_level(*, root_logger: logging.Logger | None = None) -> str:
    """Return the active root logger level name."""
    target_root = root_logger or logging.getLogger()
    return logging.getLevelName(target_root.getEffectiveLevel())


def read_recent_logs(
    log_path: Path | None,
    *,
    lines: int = 25,
    level_filter: str | None = None,
) -> list[str]:
    """Read the most recent lines from log_path with optional severity filtering."""
    if log_path is None or not log_path.is_file():
        return []
    limit = max(1, min(lines, 200))
    filt = (level_filter or "").strip().upper()
    if filt == "WARN":
        filt = "WARNING"

    tail: deque[str] = deque(maxlen=limit)
    with log_path.open("r", encoding="utf-8", errors="replace") as fh:
        for raw_line in fh:
            line = redact_secrets(raw_line.rstrip("\r\n"))
            if not line:
                continue
            if filt == "WARN_OR_ERROR":
                if "| WARNING" not in line and "| ERROR" not in line and "| CRITICAL" not in line:
                    continue
            elif filt:
                if f"| {filt}" not in line:
                    continue
            tail.append(line)
    return list(tail)


def clear_log_file(log_path: Path | None, *, root_logger: logging.Logger | None = None) -> bool:
    """Truncate the active log file while keeping open file handlers valid."""
    if log_path is None or not log_path.is_file():
        return False
    target_root = root_logger or logging.getLogger()
    resolved_target = log_path.resolve()
    for handler in target_root.handlers:
        if isinstance(handler, RotatingFileHandler):
            try:
                if Path(handler.baseFilename).resolve() == resolved_target:
                    handler.acquire()
                    try:
                        handler.flush()
                        if handler.stream is not None:
                            handler.stream.seek(0)
                            handler.stream.truncate(0)
                    finally:
                        handler.release()
                    return True
            except Exception:
                pass
    log_path.write_text("", encoding="utf-8")
    return True
