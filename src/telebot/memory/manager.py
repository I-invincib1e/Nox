"""High-level memory manager handling saving, searching, forgetting, and conversation logs."""

from __future__ import annotations

import json
import logging
import time
from datetime import datetime, timezone
from pathlib import Path

from telebot.memory.database import MemoryDatabase, MemoryRecord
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
        self.conversations_dir = Path(conversations_dir)

    def update_ai(self, ai: AIService | None) -> None:
        self.ai = ai
        self.retriever = MemoryRetriever(self.db, ai)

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
        compute_embedding: bool = True,
    ) -> MemoryRecord:
        """Persist a new memory record with provenance, confidence, and optional embedding."""
        embedding: list[float] | None = None
        if compute_embedding and self.ai is not None:
            embedding = await self.ai.embed(f"{topic}: {content}" if topic else content)
        rec = self.db.insert_memory(
            scope=scope,
            content=content,
            chat_id=chat_id,
            source_chat_id=source_chat_id,
            source_title=source_title,
            topic=topic,
            confidence=confidence,
            provenance=provenance,
            embedding=embedding,
        )
        logger.info(
            "Memory saved | id=#%d | scope=%s | chat=%s | topic=%r | embedded=%s",
            rec.id,
            rec.scope,
            rec.chat_id,
            rec.topic,
            bool(embedding),
        )
        return rec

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
        return self.db.memory_counts_by_scope()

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
            "ts": datetime.now(timezone.utc).isoformat(),
            "chat_title": chat_title,
            "is_private": is_private,
            "outgoing": outgoing,
            "sender": sender_name,
            "text": text[:2000],
        }
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(entry, ensure_ascii=False) + "\n")

