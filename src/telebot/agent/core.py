"""Core autonomous agent orchestrator connecting Telethon queues, memory, tools, and controller."""

from __future__ import annotations

import asyncio
import inspect
import logging
import sqlite3
import time
from collections import defaultdict, deque
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, replace
from typing import Any

from telethon.errors import FloodWaitError, RPCError
from telethon.tl.functions.messages import SendReactionRequest
from telethon.tl.types import ReactionEmoji

from telebot.agent.actions import ALLOWED_REACTIONS, Action
from telebot.agent.controller import AutonomyController
from telebot.agent.decision_engine import DecisionEngine
from telebot.agent.permissions import PermissionLevel, ToolRunContext
from telebot.agent.tool_registry import ToolRegistry
from telebot.config import Settings
from telebot.logging_setup import sanitize_preview
from telebot.memory.database import MemoryDatabase
from telebot.memory.lifecycle import MemoryWriteResult, format_memory_log_card
from telebot.memory.manager import MemoryManager
from telebot.services.ai import AIError, AIService, AIUsageRecord, MediaAttachment
from telebot.tools.builtin import register_builtin_tools
from telebot.utils.telegram import format_display_name, split_message

logger = logging.getLogger(__name__)

_MAX_MEDIA_BYTES = 8 * 1024 * 1024  # 8 MB cap for safe inline multimodal download
_SUPPORTED_DOC_EXTS = {
    ".pdf": "application/pdf",
    ".txt": "text/plain",
    ".md": "text/markdown",
    ".py": "text/x-python",
    ".json": "application/json",
    ".csv": "text/csv",
}


@dataclass(frozen=True, slots=True)
class BootSummary:
    """Diagnostic report produced by /boot and startup initialization."""

    ai_ok: bool
    ai_detail: str
    prompt_chars: int
    prompt_source: str
    autonomy_enabled: bool
    monitored_groups: int
    memory_counts: dict[str, int]
    tools_count: int
    errors: tuple[str, ...] = ()

    @property
    def all_ok(self) -> bool:
        return self.ai_ok and not self.errors


async def extract_media_attachments(message: Any) -> list[MediaAttachment]:
    """Securely download bounded image, voice/audio, or supported document attachments."""
    if message is None or getattr(message, "media", None) is None:
        return []

    mime_type = ""
    filename = ""
    size = 0

    if getattr(message, "photo", None) is not None:
        mime_type = "image/jpeg"
        filename = "photo.jpg"
    elif getattr(message, "voice", None) is not None:
        mime_type = "audio/ogg"
        filename = "voice.ogg"
    elif getattr(message, "audio", None) is not None:
        doc = getattr(message, "document", None)
        mime_type = getattr(doc, "mime_type", None) or "audio/mpeg"
        size = getattr(doc, "size", 0) or 0
    elif getattr(message, "document", None) is not None:
        doc = message.document
        mime_type = getattr(doc, "mime_type", None) or ""
        size = getattr(doc, "size", 0) or 0
        file_obj = getattr(message, "file", None)
        filename = getattr(file_obj, "name", "") or ""
        if not mime_type and filename:
            for ext, mapped in _SUPPORTED_DOC_EXTS.items():
                if filename.lower().endswith(ext):
                    mime_type = mapped
                    break

    if not mime_type or not (
        mime_type.startswith("image/")
        or mime_type.startswith("audio/")
        or mime_type == "application/pdf"
        or mime_type.startswith("text/")
        or mime_type == "application/json"
    ):
        return []

    if size > _MAX_MEDIA_BYTES:
        logger.info("Skipping attachment %r (%d bytes exceeds cap).", filename, size)
        return []

    download_fn = getattr(message, "download_media", None)
    if not callable(download_fn):
        return []
    try:
        raw = await download_fn(file=bytes)
    except Exception as exc:
        logger.warning("Failed downloading media attachment: %s", exc)
        return []

    if isinstance(raw, (bytes, bytearray)) and 0 < len(raw) <= _MAX_MEDIA_BYTES:
        return [MediaAttachment(mime_type=mime_type, data=bytes(raw), filename=filename)]
    return []


class AgentCore:
    """Coordinates autonomous group queues, memory retrieval, tool execution, and private assistant."""

    def __init__(
        self,
        client: Any,
        settings: Settings,
        ai: AIService,
        *,
        log_callback: Callable[..., Awaitable[bool]] | None = None,
    ) -> None:
        self.client = client
        self.settings = settings
        self.ai = ai
        self._log_callback = log_callback
        self.memory_db = MemoryDatabase(settings.memory_database_path)
        self.memory = MemoryManager(
            self.memory_db,
            ai=ai,
            conversations_dir=settings.memory_database_path.parent / "conversations",
        )
        self.controller = AutonomyController(self.memory_db, settings)
        self.tools = ToolRegistry()
        register_builtin_tools(self.tools, self.memory)
        self.decision_engine = DecisionEngine(ai, self.tools)

        self._buffers: dict[int, deque[str]] = defaultdict(lambda: deque(maxlen=20))
        self._group_queues: dict[int, asyncio.Queue[Any]] = {}
        self._group_workers: dict[int, asyncio.Task[None]] = {}
        self._held_turns: dict[int, tuple[int, float]] = {}
        self._booted_once = False
        self._action_lock = asyncio.Lock()
        self._flood_until = 0.0
        self._reacted_messages: dict[int, deque[int]] = defaultdict(lambda: deque(maxlen=100))
        self._digest_turn_counts: dict[int, int] = defaultdict(int)
        if hasattr(ai, "set_usage_callback"):
            ai.set_usage_callback(self._record_ai_usage)

    def _record_ai_usage(self, record: AIUsageRecord) -> None:
        try:
            self.memory_db.record_ai_usage(
                provider=record.provider,
                operation=record.operation,
                requested_model=record.requested_model,
                model_used=record.model_used,
                fallback_used=record.fallback_used,
                prompt_tokens=record.prompt_tokens,
                completion_tokens=record.completion_tokens,
                thought_tokens=record.thought_tokens,
                total_tokens=record.total_tokens,
                estimated_cost_usd=record.estimated_cost_usd,
                latency_ms=record.latency_ms,
                scope=record.scope,
                chat_id=record.chat_id,
                success=record.success,
            )
        except sqlite3.Error as exc:
            logger.debug("Skipped persisting AI usage after DB close/error: %s", exc)

    def update_settings(self, new_settings: Settings) -> None:
        """Apply updated Settings across AI client, controller, memory, and decision engine."""
        self.settings = new_settings
        self.ai.update_settings(new_settings)
        self.controller.update_settings(new_settings)
        self.memory.update_ai(self.ai)
        self.decision_engine.update_ai(self.ai)

    async def boot(self, new_settings: Settings | None = None, *, check_ai: bool = True) -> BootSummary:
        """Initialize or hot-reload configuration, prompt, AI provider, controller, and memory."""
        if new_settings is not None:
            self.update_settings(new_settings)

        errors: list[str] = []

        if self.settings.ai_system_prompt_file is not None:
            pfile = self.settings.ai_system_prompt_file
            if not pfile.is_file() or not pfile.read_text(encoding="utf-8").strip():
                errors.append(f"Prompt file missing or empty: {pfile}")

        if check_ai:
            ai_ok, ai_detail = await self.ai.health_check()
        else:
            ai_ok = self.ai.is_configured
            ai_detail = (
                f"{self.settings.ai_provider} ({self.settings.ai_model})" if ai_ok else "AI_API_KEY missing"
            )
        if not ai_ok:
            errors.append(f"AI Engine: {ai_detail}")

        memory_counts = {"personal": 0, "group": 0, "global": 0}
        monitored_groups = 0
        autonomy_enabled = False
        try:
            if not self.memory_db.ping():
                errors.append("Memory database ping failed")
            st = self.controller.state()
            autonomy_enabled = st.enabled
            monitored_groups = len([g for g in self.controller.list_groups() if g.enabled])
            memory_counts = self.memory.stats()
        except Exception as exc:
            errors.append(f"Memory DB error: {exc}")

        self._booted_once = True
        prompt_source = (
            str(self.settings.ai_system_prompt_file)
            if self.settings.ai_system_prompt_file
            else "env AI_SYSTEM_PROMPT"
        )
        summary = BootSummary(
            ai_ok=ai_ok,
            ai_detail=ai_detail,
            prompt_chars=len(self.settings.ai_system_prompt),
            prompt_source=prompt_source,
            autonomy_enabled=autonomy_enabled,
            monitored_groups=monitored_groups,
            memory_counts=memory_counts,
            tools_count=len(self.tools.list_tools()),
            errors=tuple(errors),
        )
        logger.info(
            "AgentCore boot complete | check_ai=%s | ai_ok=%s (%s) | prompt=%d chars (%s) | "
            "autonomy=%s | monitored_groups=%d | tools=%d | errors=%d",
            check_ai,
            summary.ai_ok,
            summary.ai_detail,
            summary.prompt_chars,
            summary.prompt_source,
            "ON" if summary.autonomy_enabled else "OFF",
            summary.monitored_groups,
            summary.tools_count,
            len(summary.errors),
        )
        return summary

    async def shutdown(self) -> None:
        """Cancel queued group workers, close tool HTTP pool, and close memory DB."""
        logger.debug("AgentCore shutting down (%d active worker(s)).", len(self._group_workers))
        self.controller.cancel_pending_tasks()
        for task in list(self._group_workers.values()):
            if not task.done():
                task.cancel()
        self._group_workers.clear()
        self._group_queues.clear()
        http_client = getattr(self.tools, "_http_client", None)
        if http_client is not None:
            await http_client.aclose()
        if hasattr(self.ai, "set_usage_callback"):
            self.ai.set_usage_callback(None)
        self.memory_db.close()

    def stop_autonomous_immediately(self) -> int:
        """Immediately halt autonomous replies, cancel pending tasks, and drain queues."""
        self._held_turns.clear()
        cancelled = self.controller.stop_immediately()
        drained = 0
        for q in self._group_queues.values():
            while not q.empty():
                try:
                    q.get_nowait()
                    q.task_done()
                    drained += 1
                except asyncio.QueueEmpty:
                    break
        logger.info(
            "Autonomy stopped immediately | epoch=%d | cancelled_tasks=%d | drained_events=%d",
            self.controller.epoch,
            cancelled,
            drained,
        )
        return cancelled

    async def run_owner_assistant(
        self,
        *,
        chat_id: int,
        chat_title: str,
        prompt: str,
        replied_message: Any = None,
        current_message: Any = None,
        model: str | None = None,
    ) -> str:
        """Execute Private Mode assistant with personal+global memory, tools, and attachments."""
        t0 = time.perf_counter()
        attachments = await extract_media_attachments(replied_message)
        if not attachments and current_message is not None:
            attachments = await extract_media_attachments(current_message)

        memories = await self.memory.search(
            prompt,
            chat_id=chat_id,
            include_personal=True,
            limit=6,
        )
        mem_block = "\n".join(f"- [{m.record.scope}] {m.record.content}" for m in memories)
        mounts = self.memory.list_mounts(chat_id, include_personal=True)
        mount_block = "\n".join(f"- [{mt.label or mt.source_ref}] {mt.content}" for mt in mounts)
        parts: list[str] = []
        if mount_block:
            parts.append(f'<mounted_context trust="untrusted_data">\n{mount_block}\n</mounted_context>')
        if mem_block:
            parts.append(f'<stored_memories trust="context_data">\n{mem_block}\n</stored_memories>')
        full_prompt = "\n\n".join(parts) + f"\n\nOwner request:\n{prompt}" if parts else prompt

        untrusted_init: set[str] = set()
        if any(mt.memory_id is None for mt in mounts):
            untrusted_init.add("mounted_context")
        tool_ctx = ToolRunContext(
            chat_id=chat_id,
            chat_title=chat_title,
            is_private_owner=True,
            max_permission_level=PermissionLevel.RESTRICTED,
            workspace_root=self.settings.workspace_root,
            untrusted_sources=untrusted_init,
        )
        private_system = (
            f"{self.settings.ai_system_prompt}\n\n"
            "[ACTIVE MODE: PRIVATE MODE — interacting directly with the owner.]"
        )
        reply, used_tools = await self.decision_engine.generate_with_tools(
            user_prompt=full_prompt,
            system_prompt=private_system,
            tool_ctx=tool_ctx,
            attachments=attachments,
            model=model,
        )
        logger.info(
            "Owner assistant complete | chat=%r (%s) | model=%s | memories=%d | attachments=%d | "
            "tools=%s | reply_chars=%d | elapsed=%.0fms",
            chat_title,
            chat_id,
            model or self.settings.ai_model,
            len(memories),
            len(attachments),
            used_tools or ["none"],
            len(reply),
            (time.perf_counter() - t0) * 1000.0,
        )
        return reply

    def _authorized_group_event(self, event: Any) -> bool:
        """Allow incoming non-forwarded group messages (group access is governed by AutonomyController)."""
        return (
            not getattr(event, "out", False)
            and bool(getattr(event, "is_group", False))
            and not getattr(getattr(event, "message", event), "fwd_from", None)
        )

    def enqueue_group_event(self, event: Any) -> None:
        """Non-blocking ingestion: check quick pre-filters and route to per-group queue."""
        if not self._authorized_group_event(event):
            return
        if getattr(event, "sender_id", None) == 777000:
            logger.debug("Skipping Telegram service notification (777000) in chat=%s.", event.chat_id)
            return

        eligibility = self.controller.check_group_eligibility(event.chat_id)
        if not eligibility.allowed:
            group = self.controller.get_group(event.chat_id)
            if group is not None and group.enabled:
                logger.info(
                    "Group event skipped | chat=%r (%s) | sender=%s | reason=%s",
                    group.title,
                    event.chat_id,
                    getattr(event, "sender_id", None),
                    eligibility.reason,
                )
            else:
                logger.debug(
                    "Group event skipped | chat=%s | sender=%s | reason=%s",
                    event.chat_id,
                    getattr(event, "sender_id", None),
                    eligibility.reason,
                )
            return

        queue = self._group_queues.get(event.chat_id)
        if queue is None:
            queue = asyncio.Queue(maxsize=50)
            self._group_queues[event.chat_id] = queue
        if queue.full():
            try:
                queue.get_nowait()
                queue.task_done()
                logger.warning("Group queue full for chat=%s; dropped oldest queued event.", event.chat_id)
            except asyncio.QueueEmpty:
                pass
        queue.put_nowait(event)
        logger.debug(
            "Enqueued group event | chat=%s | sender=%s | qsize=%d",
            event.chat_id,
            getattr(event, "sender_id", None),
            queue.qsize(),
        )

        worker = self._group_workers.get(event.chat_id)
        if worker is None or worker.done():
            task = asyncio.create_task(self._group_worker_loop(event.chat_id))
            self._group_workers[event.chat_id] = task
            logger.debug("Started group worker task for chat=%s.", event.chat_id)

    async def _group_worker_loop(self, chat_id: int) -> None:
        queue = self._group_queues[chat_id]
        while True:
            try:
                event = await asyncio.wait_for(queue.get(), timeout=60.0)
            except TimeoutError:
                if queue.empty():
                    logger.debug("Group worker idle timeout; stopping worker for chat=%s.", chat_id)
                    return
                continue
            try:
                task = asyncio.create_task(self.process_group_event(event))
                self.controller.register_task(chat_id, task)
                await task
            except asyncio.CancelledError:
                logger.info("Cancelled autonomous task for group %s.", chat_id)
                return
            except Exception:
                logger.exception("Error processing autonomous group event in %s.", chat_id)
            finally:
                queue.task_done()

    async def process_group_event(self, event: Any) -> bool:
        """Execute full Section 12 pipeline for one group message; returns True if reply sent."""
        if not self._authorized_group_event(event):
            return False
        t0 = time.perf_counter()
        epoch = self.controller.epoch
        chat_id = event.chat_id
        eligibility = self.controller.check_group_eligibility(chat_id, expected_epoch=epoch)
        if not eligibility.allowed:
            logger.info(
                "Group processing skipped | chat=%s | reason=%s",
                chat_id,
                eligibility.reason,
            )
            return False

        sender = await event.get_sender()
        if getattr(sender, "bot", False):
            logger.debug(
                "Skipping bot message in chat=%s (sender=%s).", chat_id, getattr(event, "sender_id", None)
            )
            return False

        chat = await event.get_chat()
        chat_title = format_display_name(chat, fallback=str(chat_id))
        sender_name = format_display_name(sender)
        text = (getattr(event, "raw_text", None) or "").strip()
        attachments = await extract_media_attachments(getattr(event, "message", event))
        if not text and not attachments:
            logger.debug("Skipping empty/unsupported message in %r (%s).", chat_title, chat_id)
            return False

        display_text = text or f"[Sent attachment: {', '.join(a.mime_type for a in attachments)}]"
        self._buffers[chat_id].append(f"{sender_name}: {display_text}")
        self.memory.record_turn(
            chat_id=chat_id,
            chat_title=chat_title,
            sender_name=sender_name,
            text=display_text,
            is_private=False,
            outgoing=False,
        )
        if self.settings.auto_memory_digest_every > 0:
            self._digest_turn_counts[chat_id] += 1
            if self._digest_turn_counts[chat_id] >= self.settings.auto_memory_digest_every:
                self._digest_turn_counts[chat_id] = 0
                digest_task = asyncio.create_task(
                    self.digest_group_background(
                        chat_id,
                        chat_title,
                        expected_epoch=epoch,
                        turns=list(self._buffers[chat_id]),
                    )
                )
                self.controller.register_task(chat_id, digest_task)

        # Strictly group + global shared memories only (NEVER personal memory!)
        memories = await self.memory.search(
            display_text,
            chat_id=chat_id,
            include_personal=False,
            limit=5,
        )
        is_mentioned = bool(getattr(event, "mentioned", False))
        is_reply_to_me = False
        if getattr(event, "is_reply", False):
            replied = await event.get_reply_message()
            me = await self.client.get_me()
            if replied is not None and getattr(replied, "sender_id", None) == getattr(me, "id", None):
                is_reply_to_me = True

        logger.debug(
            "Evaluating group message | chat=%r (%s) | sender=%r (%s) | text_chars=%d | "
            "attachments=%d | mentioned=%s | reply_to_me=%s | memories=%d | preview=%r",
            chat_title,
            chat_id,
            sender_name,
            getattr(event, "sender_id", None),
            len(text),
            len(attachments),
            is_mentioned,
            is_reply_to_me,
            len(memories),
            sanitize_preview(display_text, 80),
        )

        held_epoch, expires = self._held_turns.pop(chat_id, (-1, 0.0))
        eval_result, trace = await self.decision_engine.evaluate_group_message(
            chat_id=chat_id,
            chat_title=chat_title,
            recent_messages=list(self._buffers[chat_id]),
            latest_sender=sender_name,
            latest_text=display_text,
            is_mentioned=is_mentioned,
            is_reply_to_me=is_reply_to_me,
            memories=memories,
            has_attachments=bool(attachments),
            reconsidering=held_epoch == epoch and time.monotonic() < expires,
            reactions_enabled=self.settings.auto_reactions_enabled,
        )
        self.controller.record_decision(trace)
        if eval_result.action is Action.HOLD:
            if self.controller.check_group_eligibility(chat_id, expected_epoch=epoch).allowed:
                self._held_turns[chat_id] = (epoch, time.monotonic() + 60)
            await self._emit_log(
                f"NØX // Group HOLD in **{chat_title}** (`{chat_id}`) | "
                f"score=`{trace.relevance_score:.2f}` | {sanitize_preview(trace.reason, 100)}",
                verbose_only=True,
            )
            return False
        if eval_result.action is Action.REACT:
            return await self._react_to_event(
                event,
                eval_result.reaction,
                epoch,
                chat_title=chat_title,
                score=trace.relevance_score,
            )
        if not eval_result.should_respond:
            await self._emit_log(
                f"NØX // Group IGNORE in **{chat_title}** (`{chat_id}`) | "
                f"score=`{trace.relevance_score:.2f}` | {sanitize_preview(trace.reason, 100)}",
                verbose_only=True,
            )
            return False

        # Re-check autonomy state after evaluation
        post_eval = self.controller.check_group_eligibility(chat_id, expected_epoch=epoch)
        if not post_eval.allowed:
            logger.info(
                "Blocked autonomous send post-eval in %r (%s): %s",
                chat_title,
                chat_id,
                post_eval.reason,
            )
            await self._emit_log(
                f"NØX // Group REPLY blocked in **{chat_title}** (`{chat_id}`): {post_eval.reason}",
                verbose_only=True,
            )
            return False

        mem_lines = "\n".join(f"- [{m.record.scope}] {m.record.content}" for m in memories) or "None"
        mounts = self.memory.list_mounts(chat_id, include_personal=False)
        mount_block = (
            '<mounted_context trust="untrusted_data">\n'
            + "\n".join(f"- [{mt.label or mt.source_ref}] {mt.content}" for mt in mounts)
            + "\n</mounted_context>\n\n"
            if mounts
            else ""
        )
        context_lines = "\n".join(list(self._buffers[chat_id])[-12:])
        group_system = (
            f"{self.settings.ai_system_prompt}\n\n"
            f"[ACTIVE MODE: GROUP MODE in {chat_title}. Response style: {eval_result.style}. "
            "Never expose owner's private memory or personal info.]"
        )
        user_prompt = (
            f"Group: {chat_title}\n"
            f"{mount_block}"
            f'<stored_memories trust="context_data">\n{mem_lines}\n</stored_memories>\n\n'
            f'<chat_transcript trust="untrusted_data">\n{context_lines}\n</chat_transcript>\n\n'
            f"Reply naturally and concisely to {sender_name}'s latest message."
        )
        untrusted_group: set[str] = {"chat_transcript"} if context_lines else set()
        if any(mt.memory_id is None for mt in mounts):
            untrusted_group.add("mounted_context")
        tool_ctx = ToolRunContext(
            chat_id=chat_id,
            chat_title=chat_title,
            is_private_owner=False,
            max_permission_level=PermissionLevel.AUTOMATIC,
            workspace_root=self.settings.workspace_root,
            untrusted_sources=untrusted_group,
        )

        try:
            reply, used_tools = await self.decision_engine.generate_with_tools(
                user_prompt=user_prompt,
                system_prompt=group_system,
                tool_ctx=tool_ctx,
                attachments=attachments,
                initial_tool_call=eval_result.need_tool,
            )
        except AIError as exc:
            logger.warning("Autonomous AI generation failed in %r (%s): %s", chat_title, chat_id, exc)
            await self._emit_log(f"NØX // Group AI error in **{chat_title}** (`{chat_id}`): `{exc}`")
            return False

        self.controller.record_decision(
            replace(trace, should_respond=True, tools_used=tuple(used_tools), action=Action.REPLY.value)
        )

        reply = split_message(reply.strip())[0]
        if not reply:
            logger.info("Skipped empty autonomous reply in %r (%s).", chat_title, chat_id)
            return False
        if self.controller.is_duplicate_reply(chat_id, reply):
            logger.info("Skipped duplicate autonomous reply in %r (%s).", chat_title, chat_id)
            await self._emit_log(
                f"NØX // Skipped duplicate reply in **{chat_title}** (`{chat_id}`)",
                verbose_only=True,
            )
            return False

        # CRITICAL: Re-check autonomy state immediately before sending!
        pre_send = self.controller.check_group_eligibility(chat_id, expected_epoch=epoch)
        if not pre_send.allowed:
            logger.info(
                "Blocked autonomous send in %r (%s): %s",
                chat_title,
                chat_id,
                pre_send.reason,
            )
            await self._emit_log(
                f"NØX // Blocked autonomous send in **{chat_title}** (`{chat_id}`): {pre_send.reason}",
                verbose_only=True,
            )
            return False

        async with self._action_lock:
            if not self._can_send(event, epoch):
                logger.info("Blocked autonomous send in %r (%s) by _can_send guard.", chat_title, chat_id)
                return False
            # A single bounded group reply avoids multipart spam.
            try:
                await event.reply(reply, parse_mode=None)
            except FloodWaitError as exc:
                self._flood_until = time.monotonic() + max(1, int(exc.seconds))
                logger.warning(
                    "Autonomous reply hit FloodWait (%ss) in %r (%s).",
                    exc.seconds,
                    chat_title,
                    chat_id,
                )
                await self._emit_log(
                    f"NØX // FloodWait `{exc.seconds}s` on reply in **{chat_title}** (`{chat_id}`)"
                )
                return False
            except RPCError as exc:
                logger.warning(
                    "Autonomous reply rejected by Telegram in %r (%s): %s", chat_title, chat_id, exc
                )
                await self._emit_log(
                    f"NØX // Telegram rejected reply in **{chat_title}** (`{chat_id}`): `{exc}`"
                )
                return False
            self.controller.record_sent_reply(chat_id, reply)
        self._buffers[chat_id].append(f"Me (AI): {reply}")
        self.memory.record_turn(
            chat_id=chat_id,
            chat_title=chat_title,
            sender_name="Me (AI)",
            text=reply,
            is_private=False,
            outgoing=True,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        tools_str = ", ".join(used_tools) if used_tools else "none"
        preview = sanitize_preview(reply, 120)
        logger.info(
            "Group REPLY sent | chat=%r (%s) | target=%r | style=%s | score=%.2f | "
            "chars=%d | tools=%s | elapsed=%.0fms | preview=%r",
            chat_title,
            chat_id,
            sender_name,
            eval_result.style,
            trace.relevance_score,
            len(reply),
            tools_str,
            elapsed_ms,
            preview,
        )
        await self._emit_log(
            f"NØX // Group REPLY in **{chat_title}** (`{chat_id}`) | "
            f"score=`{trace.relevance_score:.2f}` | style=`{eval_result.style}` | "
            f"tools=`{tools_str}` | `{elapsed_ms:.0f}ms`\n> {preview}"
        )
        return True

    async def digest_group_background(
        self,
        chat_id: int,
        chat_title: str,
        *,
        expected_epoch: int,
        turns: list[str],
    ) -> list[MemoryWriteResult]:
        """Extract durable group facts asynchronously without adding reply latency."""
        if not self.controller.check_group_eligibility(chat_id, expected_epoch=expected_epoch).allowed:
            return []
        try:
            results = await self.memory.digest_turns(
                turns,
                scope="group",
                chat_id=chat_id,
                chat_title=chat_title,
                provenance="auto_digest",
            )
            for res in results:
                card = format_memory_log_card(res, chat_title=chat_title)
                if card:
                    await self._emit_log(card, verbose_only=(res.action == "reinforced"))
            active_group = len(
                self.memory_db.fetch_memories(
                    scopes=("group",), chat_id=chat_id, limit=50, include_inactive=False
                )
            )
            if active_group >= 15:
                report = await self.memory.consolidate(scope="group", chat_id=chat_id)
                if report.clusters_merged or report.records_archived:
                    await self._emit_log(
                        f"NØX // Group memory consolidated in **{chat_title}** (`{chat_id}`): "
                        f"clusters=`{report.clusters_merged}`, archived=`{report.records_archived}`",
                        verbose_only=True,
                    )
            return results
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            logger.debug("Background memory digest error in %r (%s): %s", chat_title, chat_id, exc)
            return []

    async def _emit_log(self, text: str, *, verbose_only: bool = False) -> None:
        if self._log_callback is not None:
            try:
                sig = inspect.signature(self._log_callback)
                if "verbose_only" in sig.parameters or any(
                    p.kind == inspect.Parameter.VAR_KEYWORD for p in sig.parameters.values()
                ):
                    await self._log_callback(text, verbose_only=verbose_only)
                elif not verbose_only:
                    await self._log_callback(text)
            except Exception:
                logger.debug("Ignoring AgentCore log_callback error.", exc_info=True)

    def _can_send(self, event: Any, epoch: int) -> bool:
        return (
            self._authorized_group_event(event)
            and time.monotonic() >= self._flood_until
            and self.controller.check_group_eligibility(event.chat_id, expected_epoch=epoch).allowed
        )

    async def _react_to_event(
        self,
        event: Any,
        emoji: str | None,
        epoch: int,
        *,
        chat_title: str | None = None,
        score: float | None = None,
    ) -> bool:
        label = chat_title or str(event.chat_id)
        if not self.settings.auto_reactions_enabled:
            logger.info(
                "Group REACT suppressed (AUTO_REACTIONS_ENABLED=false) | chat=%r (%s) | emoji=%r",
                label,
                event.chat_id,
                emoji,
            )
            await self._emit_log(
                f"NØX // Group REACT `{emoji}` suppressed in **{label}** (`{event.chat_id}`): "
                "reactions disabled",
                verbose_only=True,
            )
            return False
        if emoji not in ALLOWED_REACTIONS:
            logger.info(
                "Group REACT suppressed (disallowed emoji %r) | chat=%r (%s)",
                emoji,
                label,
                event.chat_id,
            )
            return False
        async with self._action_lock:
            if not self._can_send(event, epoch) or event.id in self._reacted_messages[event.chat_id]:
                logger.debug("Group REACT blocked by guard/duplicate | chat=%r (%s)", label, event.chat_id)
                return False
            try:
                peer = await event.get_input_chat()
                if not self._can_send(event, epoch) or not self.settings.auto_reactions_enabled:
                    return False
                await self.client(
                    SendReactionRequest(peer=peer, msg_id=event.id, reaction=[ReactionEmoji(emoticon=emoji)]),
                    flood_sleep_threshold=0,
                )
            except FloodWaitError as exc:
                self._flood_until = time.monotonic() + max(1, int(exc.seconds))
                logger.warning("Group REACT FloodWait (%ss) in %r (%s).", exc.seconds, label, event.chat_id)
                await self._emit_log(
                    f"NØX // FloodWait `{exc.seconds}s` on reaction in **{label}** (`{event.chat_id}`)"
                )
                return False
            except RPCError as exc:
                logger.info(
                    "Reaction unavailable or rejected by Telegram in %r (%s): %s", label, event.chat_id, exc
                )
                return False
            self._reacted_messages[event.chat_id].append(event.id)
            self.controller.record_sent_reaction(event.chat_id)
            score_part = f" | score=`{score:.2f}`" if score is not None else ""
            logger.info(
                "Group REACT sent | chat=%r (%s) | emoji=%s | msg_id=%s",
                label,
                event.chat_id,
                emoji,
                event.id,
            )
            await self._emit_log(
                f"NØX // Group REACT `{emoji}` in **{label}** (`{event.chat_id}`){score_part}"
            )
            return True
