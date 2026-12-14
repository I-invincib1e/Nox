"""Strict, model-independent validation of autonomous action proposals."""

from __future__ import annotations

from dataclasses import dataclass
from enum import StrEnum
from typing import Any


class Action(StrEnum):
    HOLD = "HOLD"
    IGNORE = "IGNORE"
    REPLY = "REPLY"
    REACT = "REACT"


# Standard, non-hostile reactions only; Telegram may restrict these per chat.
ALLOWED_REACTIONS = frozenset({"👍", "❤", "🔥", "👏", "😁", "🤔", "🎉", "👀"})


@dataclass(frozen=True, slots=True)
class ActionProposal:
    action: Action
    reaction: str | None = None


def parse_action(data: Any) -> ActionProposal:
    """Reject ambiguous or malformed model output; accept legacy strict booleans."""
    if not isinstance(data, dict):
        return ActionProposal(Action.IGNORE)
    if "action" not in data:
        return ActionProposal(Action.REPLY if data.get("should_respond") is True else Action.IGNORE)
    action = data["action"]
    if not isinstance(action, str):
        return ActionProposal(Action.IGNORE)
    if action == Action.HOLD.value:
        return ActionProposal(Action.HOLD)
    if action == Action.REPLY.value:
        return ActionProposal(Action.REPLY)
    if action == Action.REACT.value:
        emoji = data.get("reaction")
        if isinstance(emoji, str) and emoji in ALLOWED_REACTIONS:
            return ActionProposal(Action.REACT, emoji)
    return ActionProposal(Action.IGNORE)
