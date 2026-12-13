"""Hybrid semantic + lexical memory retrieval enforcing strict private/group boundaries."""

from __future__ import annotations

import math
import re
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import Sequence

from telebot.memory.database import MemoryDatabase, MemoryRecord
from telebot.services.ai import AIService

_TOKEN_RE = re.compile(r"[a-z0-9_]{2,}")


def _tokenize(text: str) -> set[str]:
    return set(_TOKEN_RE.findall(text.lower()))


def _cosine_similarity(a: Sequence[float], b: Sequence[float]) -> float:
    if not a or not b or len(a) != len(b):
        return 0.0
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(y * y for y in b))
    if norm_a == 0.0 or norm_b == 0.0:
        return 0.0
    return max(0.0, dot / (norm_a * norm_b))


def effective_recency(rec: MemoryRecord, *, now: datetime | None = None) -> float:
    """Compute bounded exponential temporal decay moderated by reinforcement stability."""
    current = now or datetime.now(timezone.utc)
    ts_raw = rec.last_accessed_at or rec.updated_at or rec.created_at
    try:
        ts = datetime.fromisoformat(ts_raw)
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
    except ValueError:
        return 1.0
    age_days = max(0.0, (current - ts).total_seconds() / 86400.0)
    stability = 1.0 + 0.35 * max(0, rec.reinforce_count - 1)
    eff_decay = max(0.0, rec.decay_rate) / stability
    return max(0.25, math.exp(-eff_decay * age_days))


def effective_strength(rec: MemoryRecord, *, now: datetime | None = None) -> float:
    """Combined confidence * recency strength used for ranking and archive pruning."""
    return max(0.0, min(1.0, rec.confidence)) * effective_recency(rec, now=now)


@dataclass(frozen=True, slots=True)
class ScoredMemory:
    """Memory record paired with its retrieval relevance score."""

    record: MemoryRecord
    score: float


class MemoryRetriever:
    """Retrieves relevant memories with strict private vs. group isolation."""

    def __init__(self, db: MemoryDatabase, ai: AIService | None = None) -> None:
        self._db = db
        self._ai = ai

    async def search(
        self,
        query: str,
        *,
        chat_id: int | None = None,
        include_personal: bool = False,
        scopes: tuple[str, ...] | None = None,
        limit: int = 5,
    ) -> list[ScoredMemory]:
        """Search memories within boundary-allowed scopes using hybrid semantic/lexical rank."""
        allowed_scopes = self._resolve_allowed_scopes(
            requested=scopes,
            chat_id=chat_id,
            include_personal=include_personal,
        )
        candidates = self._db.fetch_memories(
            scopes=allowed_scopes,
            chat_id=chat_id,
            limit=300,
            include_inactive=False,
        )
        if not candidates:
            return []

        now = datetime.now(timezone.utc)
        query_tokens = _tokenize(query)
        query_emb: list[float] | None = None
        if self._ai is not None and any(rec.embedding for rec in candidates):
            query_emb = await self._ai.embed(query)

        scored: list[ScoredMemory] = []
        for rec in candidates:
            if rec.status != "active":
                continue
            lexical = self._lexical_score(query, query_tokens, rec)
            semantic = (
                _cosine_similarity(query_emb, rec.embedding)
                if (query_emb and rec.embedding)
                else 0.0
            )
            recency = effective_recency(rec, now=now)
            if query.strip():
                if lexical == 0.0 and semantic < 0.25:
                    continue
                relevance = (0.65 * semantic + 0.35 * lexical) if semantic > 0 else lexical
                score = relevance * (0.55 + 0.30 * rec.confidence + 0.15 * recency)
            else:
                score = rec.confidence * (0.65 + 0.35 * recency)
            scored.append(ScoredMemory(record=rec, score=score))

        scored.sort(key=lambda item: (item.score, item.record.id), reverse=True)
        return scored[:limit]

    @staticmethod
    def _resolve_allowed_scopes(
        *,
        requested: tuple[str, ...] | None,
        chat_id: int | None,
        include_personal: bool,
    ) -> tuple[str, ...]:
        if requested is None:
            base = ["global"]
            if chat_id is not None:
                base.append("group")
            if include_personal:
                base.append("personal")
            return tuple(base)

        filtered = [s for s in requested if include_personal or s != "personal"]
        return tuple(filtered)

    @staticmethod
    def _lexical_score(query: str, query_tokens: set[str], rec: MemoryRecord) -> float:
        if not query.strip():
            return 1.0
        haystack = f"{rec.topic} {rec.content}".lower()
        q_lower = query.strip().lower()
        exact_boost = 0.45 if q_lower in haystack else 0.0
        rec_tokens = _tokenize(haystack)
        if not query_tokens or not rec_tokens:
            return exact_boost
        overlap = len(query_tokens & rec_tokens) / len(query_tokens)
        return min(1.0, overlap * 0.75 + exact_boost)

