"""Permission levels, workspace boundaries, and execution guards for agent tools."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import IntEnum
from pathlib import Path


class PermissionLevel(IntEnum):
    """Tool permission tiers enforced outside the AI model."""

    AUTOMATIC = 1
    RESTRICTED = 2
    APPROVAL_REQUIRED = 3


class PermissionDeniedError(PermissionError):
    """Raised when a tool call exceeds current execution permissions or workspace bounds."""


@dataclass(slots=True)
class ToolRunContext:
    """Per-invocation security context supplied by Python (never controllable by the LLM)."""

    chat_id: int
    chat_title: str
    is_private_owner: bool
    max_permission_level: PermissionLevel
    workspace_root: Path
    approved_tools: frozenset[str] = field(default_factory=frozenset)
    untrusted_sources: set[str] = field(default_factory=set)
    write_counts: dict[str, int] = field(default_factory=dict)


_BLOCKED_NAMES = frozenset({".env", ".git"})
_BLOCKED_SUFFIXES = (
    ".session",
    ".session-journal",
    ".db",
    ".db-wal",
    ".db-shm",
    ".db-journal",
    ".sqlite",
    ".sqlite3",
    ".sqlite-wal",
    ".sqlite-shm",
    ".jsonl",
    ".log",
    ".key",
    ".pem",
)


def validate_workspace_path(raw_path: str, workspace_root: Path) -> Path:
    """Resolve a user/model-supplied path strictly within workspace_root, blocking secrets and chat logs."""
    root = workspace_root.resolve()
    candidate = (root / raw_path.strip()).resolve()
    if not candidate.is_relative_to(root):
        raise PermissionDeniedError("Access denied: path escapes permitted workspace.")

    rel_parts = candidate.relative_to(root).parts
    if rel_parts and rel_parts[0].lower() == "data":
        # Protect database files, logs, sessions, and data/conversations/*.jsonl while permitting data/notes/.
        if len(rel_parts) < 2 or rel_parts[1].lower() != "notes":
            raise PermissionDeniedError(
                "Access denied to protected data/ directory (only data/notes/ is permitted)."
            )

    for part in rel_parts:
        lower = part.lower()
        if lower in _BLOCKED_NAMES or (lower.startswith(".env.") and lower != ".env.example"):
            raise PermissionDeniedError(f"Access denied to protected path segment {part!r}.")
    if candidate.name.lower().endswith(_BLOCKED_SUFFIXES):
        raise PermissionDeniedError(f"Access denied to protected file type {candidate.name!r}.")
    return candidate

