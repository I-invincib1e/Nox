"""Centralized tool registry with schema validation, permissions, timeouts, and output caps."""

from __future__ import annotations

import asyncio
import logging
import time
from collections.abc import Awaitable, Callable
from dataclasses import dataclass
from typing import Any

from telebot.agent.permissions import (
    PermissionDeniedError,
    PermissionLevel,
    ToolRunContext,
)

logger = logging.getLogger(__name__)
_UNTRUSTED_SOURCE_TOOLS = frozenset({"webpage_reader", "web_search", "workspace_file_reader"})


class ToolExecutionError(RuntimeError):
    """Raised when a tool input is invalid or execution fails."""


ToolHandler = Callable[[dict[str, Any], ToolRunContext], Awaitable[str]]


@dataclass(frozen=True, slots=True)
class ToolSpec:
    """Declarative specification for a registered agent tool."""

    name: str
    description: str
    input_schema: dict[str, Any]
    permission_level: PermissionLevel
    timeout_seconds: float
    max_output_chars: int
    handler: ToolHandler


class ToolRegistry:
    """Validates and executes tools strictly under Python-enforced policies."""

    def __init__(self) -> None:
        self._tools: dict[str, ToolSpec] = {}

    def register(self, spec: ToolSpec) -> None:
        name = spec.name.strip().lower()
        if not name:
            raise ValueError("Tool name cannot be empty.")
        if name in self._tools:
            raise ValueError(f"Duplicate tool registration: {name!r}")
        self._tools[name] = ToolSpec(
            name=name,
            description=spec.description,
            input_schema=spec.input_schema,
            permission_level=spec.permission_level,
            timeout_seconds=spec.timeout_seconds,
            max_output_chars=spec.max_output_chars,
            handler=spec.handler,
        )

    def get(self, name: str) -> ToolSpec | None:
        return self._tools.get(name.strip().lower())

    def list_tools(self) -> list[ToolSpec]:
        return sorted(self._tools.values(), key=lambda t: (t.permission_level, t.name))

    def describe_for_prompt(self, *, max_level: PermissionLevel) -> str:
        lines: list[str] = []
        for spec in self.list_tools():
            if spec.permission_level > max_level:
                continue
            props = spec.input_schema.get("properties", {})
            args_desc = ", ".join(
                f"{k}: {v.get('type', 'string')}" for k, v in props.items()
            )
            lines.append(f"- {spec.name}({args_desc}): {spec.description}")
        return "\n".join(lines)

    async def execute(
        self,
        name: str,
        arguments: dict[str, Any],
        ctx: ToolRunContext,
    ) -> str:
        spec = self.get(name)
        if spec is None:
            logger.warning("Tool rejected (unknown) | tool=%r | chat=%s", name, ctx.chat_id)
            raise ToolExecutionError(f"Unknown tool: {name!r}")

        if not ctx.is_private_owner and spec.name in {"workspace_file_reader", "note_writer", "memory_save", "webpage_reader"}:
            logger.warning(
                "Tool denied (private-only) | tool=%s | chat=%s", spec.name, ctx.chat_id
            )
            raise PermissionDeniedError("Tool is restricted to the private operator context.")
        if spec.permission_level > ctx.max_permission_level:
            if not (
                spec.permission_level == PermissionLevel.APPROVAL_REQUIRED
                and spec.name in ctx.approved_tools
            ):
                logger.warning(
                    "Tool denied (level %d > %d) | tool=%s | chat=%s",
                    int(spec.permission_level),
                    int(ctx.max_permission_level),
                    spec.name,
                    ctx.chat_id,
                )
                raise PermissionDeniedError(
                    f"Tool {spec.name!r} (Level {int(spec.permission_level)}) is not permitted in this context."
                )

        validated = _validate_arguments(spec.input_schema, arguments)
        t0 = time.perf_counter()
        logger.debug(
            "Tool executing | tool=%s | chat=%s | private=%s | args_keys=%s",
            spec.name,
            ctx.chat_id,
            ctx.is_private_owner,
            sorted(validated.keys()),
        )
        try:
            raw_output = await asyncio.wait_for(
                spec.handler(validated, ctx),
                timeout=spec.timeout_seconds,
            )
        except asyncio.TimeoutError as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            logger.warning(
                "Tool timed out | tool=%s | chat=%s | timeout=%.1fs | elapsed=%.0fms",
                spec.name,
                ctx.chat_id,
                spec.timeout_seconds,
                elapsed_ms,
            )
            raise ToolExecutionError(
                f"Tool {spec.name!r} timed out after {spec.timeout_seconds:g}s."
            ) from exc
        except Exception as exc:
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            logger.warning(
                "Tool error | tool=%s | chat=%s | elapsed=%.0fms | err=%s",
                spec.name,
                ctx.chat_id,
                elapsed_ms,
                exc,
            )
            raise

        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if spec.name in _UNTRUSTED_SOURCE_TOOLS:
            ctx.untrusted_sources.add(spec.name)
        text = str(raw_output)
        truncated = len(text) > spec.max_output_chars
        logger.info(
            "Tool ok | tool=%s | chat=%s | private=%s | out_chars=%d | truncated=%s | elapsed=%.0fms",
            spec.name,
            ctx.chat_id,
            ctx.is_private_owner,
            len(text),
            truncated,
            elapsed_ms,
        )
        if truncated:
            return text[: spec.max_output_chars] + "\n...[truncated]"
        return text


_TYPE_MAP: dict[str, tuple[type, ...]] = {
    "string": (str,),
    "integer": (int,),
    "number": (int, float),
    "boolean": (bool,),
}


def _validate_arguments(schema: dict[str, Any], arguments: dict[str, Any]) -> dict[str, Any]:
    if not isinstance(arguments, dict):
        raise ToolExecutionError("Tool arguments must be a JSON object.")

    required = schema.get("required", [])
    for key in required:
        if key not in arguments or arguments[key] is None:
            raise ToolExecutionError(f"Missing required argument: {key!r}")

    properties = schema.get("properties", {})
    cleaned: dict[str, Any] = {}
    for key, value in arguments.items():
        if key not in properties:
            continue
        expected_type = properties[key].get("type", "string")
        py_types = _TYPE_MAP.get(expected_type)
        if py_types is not None:
            if expected_type == "integer" and isinstance(value, bool):
                raise ToolExecutionError(f"Argument {key!r} must be an integer.")
            if not isinstance(value, py_types):
                raise ToolExecutionError(f"Argument {key!r} must be of type {expected_type}.")
        cleaned[key] = value
    return cleaned

