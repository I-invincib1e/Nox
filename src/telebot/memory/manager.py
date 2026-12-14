"""High-level memory manager handling saving, searching, forgetting, and conversation logs."""

from __future__ import annotations

import json
import logging
import time
from collections import deque
from collections.abc import Sequence
from datetime import UTC, datetime
from pathlib import Path

from telebot.memory.database import MemoryDatabase, MemoryRecord, MountedContext
from telebot.memory.lifecycle import (
    ConsolidationReport,
    MemoryLifecycleEngine,
    MemoryWriteResult,
)
from telebot.memory.retrieval import MemoryRetriever, ScoredMemory
from telebot.services.ai import AIService

logger = logging.getLogger(__name__)


class MemoryManager:
    """Coordinates scoped memories, embeddings, and conversation transcript files."""

    def __init__(
        self,
        db: MemoryDatabase,
        *,
        ai: AIService | None = None,
        conversations_dir: str | Path = "data/conversations",
    ) -> None:
        self.db = db
        self.ai = ai
        self.retriever = MemoryRetriever(db, ai)
        self.lifecycle = MemoryLifecycleEngine(db, ai=ai)
        self.conversations_dir = Path(conversations_dir)

    def update_ai(self, ai: AIService | None) -> None:
        self.ai = ai
        self.retriever = MemoryRetriever(self.db, ai)
        self.lifecycle.update_ai(ai)

    async def save_with_lifecycle(
        self,
        *,
        scope: str,
        content: str,
        chat_id: int | None = None,
        source_chat_id: int | None = None,
        source_title: str = "",
        topic: str = "",
        confidence: float = 0.7,
        provenance: str = "",
        memory_kind: str = "semantic",
        subject_key: str = "",
        decay_tier: str = "standard",
        compute_embedding: bool = True,
        dedup: bool = True,
    ) -> MemoryWriteResult:
        """Persist or reconcile a memory item through deduplication and conflict resolution."""
        result = await self.lifecycle.reconcile_and_save(
            scope=scope,
            content=content,
            chat_id=chat_id,
            source_chat_id=source_chat_id,
            source_title=source_title,
            topic=topic,
            confidence=confidence,
            provenance=provenance,
            memory_kind=memory_kind,
            subject_key=subject_key,
            decay_tier=decay_tier,
            compute_embedding=compute_embedding,
            dedup=dedup,
        )
        if result.record is not None:
            rec = result.record
            logger.info(
                "Memory %s | id=#%d | scope=%s | chat=%s | topic=%r | conf=%.2f | x%d",
                result.action,
                rec.id,
                rec.scope,
                rec.chat_id,
                rec.topic,
                rec.confidence,
                rec.reinforce_count,
            )
        return result

    async def save(
        self,
        *,
        scope: str,
        content: str,
        chat_id: int | None = None,
        source_chat_id: int | None = None,
        source_title: str = "",
        topic: str = "",
        confidence: float = 0.7,
        provenance: str = "",
        memory_kind: str = "semantic",
        subject_key: str = "",
        decay_tier: str = "standard",
        compute_embedding: bool = True,
        dedup: bool = True,
    ) -> MemoryRecord:
        """Save memory (deduplicating/reconciling when dedup=True) and return the resulting record."""
        result = await self.save_with_lifecycle(
            scope=scope,
            content=content,
            chat_id=chat_id,
            source_chat_id=source_chat_id,
            source_title=source_title,
            topic=topic,
            confidence=confidence,
            provenance=provenance,
            memory_kind=memory_kind,
            subject_key=subject_key,
            decay_tier=decay_tier,
            compute_embedding=compute_embedding,
            dedup=dedup,
        )
        if result.record is None:
            raise ValueError(f"Rejected memory save ({result.reason}).")
        return result.record

    async def digest_turns(
        self,
        turns: Sequence[str],
        *,
        scope: str,
        chat_id: int | None,
        chat_title: str = "",
        provenance: str = "auto_digest",
    ) -> list[MemoryWriteResult]:
        """Extract and reconcile durable memories from conversation turns."""
        return await self.lifecycle.digest_turns(
            turns,
            scope=scope,
            chat_id=chat_id,
            chat_title=chat_title,
            provenance=provenance,
        )

    async def consolidate(
        self,
        *,
        scope: str,
        chat_id: int | None = None,
        min_cluster_size: int = 3,
        archive_after_days: float = 45.0,
    ) -> ConsolidationReport:
        """Consolidate related active memories and archive severely decayed items."""
        report = await self.lifecycle.consolidate(
            scope=scope,
            chat_id=chat_id,
            min_cluster_size=min_cluster_size,
            archive_after_days=archive_after_days,
        )
        logger.info(
            "Memory consolidation | scope=%s | chat=%s | clusters=%d | consolidated=%d | archived=%d",
            scope,
            chat_id,
            report.clusters_merged,
            report.records_consolidated,
            report.records_archived,
        )
        return report

    async def search(
        self,
        query: str,
        *,
        chat_id: int | None = None,
        include_personal: bool = False,
        scopes: tuple[str, ...] | None = None,
        limit: int = 5,
    ) -> list[ScoredMemory]:
        t0 = time.perf_counter()
        hits = await self.retriever.search(
            query,
            chat_id=chat_id,
            include_personal=include_personal,
            scopes=scopes,
            limit=limit,
        )
        logger.debug(
            "Memory search | chat=%s | personal=%s | hits=%d | elapsed=%.1fms",
            chat_id,
            include_personal,
            len(hits),
            (time.perf_counter() - t0) * 1000.0,
        )
        return hits

    def forget(self, query: str, *, scopes: tuple[str, ...] | None = None) -> int:
        if not query.strip():
            return 0
        deleted = self.db.delete_memories_matching(query, scopes=scopes)
        logger.info("Memory forget | query=%r | deleted=%d", query.strip()[:60], deleted)
        return deleted

    def stats(self) -> dict[str, int]:
        return self.db.memory_counts_by_scope(active_only=True)

    def lifecycle_stats(self) -> dict[str, int]:
        return self.db.lifecycle_stats()

    def list_history(self, *, limit: int = 10) -> list[MemoryRecord]:
        return self.db.list_memory_history(limit=limit)

    def add_mount(
        self,
        *,
        chat_id: int,
        source_ref: str,
        content: str,
        label: str = "",
        scope: str = "mounted",
        memory_id: int | None = None,
    ) -> MountedContext:
        return self.db.add_mount(
            chat_id=chat_id,
            source_ref=source_ref,
            content=content,
            label=label,
            scope=scope,
            memory_id=memory_id,
        )

    def list_mounts(self, chat_id: int, *, include_personal: bool = False) -> list[MountedContext]:
        return self.db.list_mounts(chat_id, include_personal=include_personal)

    def clear_mounts(self, chat_id: int, *, mount_id: int | None = None) -> int:
        return self.db.clear_mounts(chat_id, mount_id=mount_id)

    def record_turn(
        self,
        *,
        chat_id: int,
        chat_title: str,
        sender_name: str,
        text: str,
        is_private: bool,
        outgoing: bool,
    ) -> None:
        """Append a conversation line into per-chat JSONL history under data/conversations/."""
        if not text.strip():
            return
        self.conversations_dir.mkdir(parents=True, exist_ok=True)
        path = self.conversations_dir / f"{chat_id}.jsonl"
        entry = {
            "ts": datetime.now(UTC).isoformat(),
            "chat_title": chat_title,
            "is_private": is_private,
            "outgoing": outgoing,
            "sender": sender_name,
            "text": text[:2000],
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

    def read_recent_turns(self, chat_id: int, *, limit: int = 20) -> list[str]:
        """Read up to the last `limit` formatted turns from the chat's JSONL transcript."""
        path = self.conversations_dir / f"{chat_id}.jsonl"
        if not path.is_file():
            return []
        cap = max(1, min(200, int(limit)))
        tail: deque[str] = deque(maxlen=cap)
        with path.open("r", encoding="utf-8", errors="replace") as fh:
            for raw_line in fh:
                try:
                    item = json.loads(raw_line)
                except json.JSONDecodeError:
                    continue
                if isinstance(item, dict) and item.get("text"):
                    sender = str(item.get("sender") or "Unknown")
                    tail.append(f"{sender}: {item['text']}")
        return list(tail)
