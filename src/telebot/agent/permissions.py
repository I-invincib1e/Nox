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


_BLOCKED_NAMES = frozenset({".env", ".git"})
_BLOCKED_SUFFIXES = (".session", ".session-journal", ".db", ".sqlite", ".sqlite3")


def validate_workspace_path(raw_path: str, workspace_root: Path) -> Path:
    """Resolve a user/model-supplied path strictly within workspace_root, blocking secrets."""
    root = workspace_root.resolve()
    candidate = (root / raw_path.strip()).resolve()
    if not candidate.is_relative_to(root):
        raise PermissionDeniedError("Access denied: path escapes permitted workspace.")

    rel_parts = candidate.relative_to(root).parts
    for part in rel_parts:
        lower = part.lower()
        if lower in _BLOCKED_NAMES or (lower.startswith(".env.") and lower != ".env.example"):
            raise PermissionDeniedError(f"Access denied to protected path segment {part!r}.")
    if candidate.name.lower().endswith(_BLOCKED_SUFFIXES):
        raise PermissionDeniedError(f"Access denied to protected file type {candidate.name!r}.")
    return candidate

