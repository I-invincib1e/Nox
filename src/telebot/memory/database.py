"""SQLite persistence for layered memories, group settings, and autonomy state."""

from __future__ import annotations

import json
import sqlite3
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    """Single stored memory item with scope, provenance, confidence, lifecycle state, and embedding."""

    id: int
    scope: str
    chat_id: int | None
    source_chat_id: int | None
    source_title: str
    content: str
    topic: str
    confidence: float
    provenance: str
    embedding: tuple[float, ...]
    created_at: str
    updated_at: str
    memory_kind: str = "semantic"
    status: str = "active"
    subject_key: str = ""
    reinforce_count: int = 1
    access_count: int = 0
    last_accessed_at: str = ""
    superseded_by: int | None = None
    decay_rate: float = 0.02


@dataclass(frozen=True, slots=True)
class MountedContext:
    """Explicitly mounted memory, digest, or Telegram log-channel excerpt for request injection."""

    id: int
    chat_id: int
    source_ref: str
    label: str
    content: str
    scope: str
    memory_id: int | None
    created_at: str


@dataclass(frozen=True, slots=True)
class AutonomyGlobalState:
    """Persisted global autonomous mode configuration."""

    enabled: bool
    mode: str
    paused_until: str
    quiet_start: str
    quiet_end: str
    default_hourly_limit: int
    global_hourly_limit: int
    updated_at: str


@dataclass(frozen=True, slots=True)
class GroupSetting:
    """Persisted per-group autonomous participation settings."""

    chat_id: int
    title: str
    enabled: bool
    muted: bool
    hourly_limit: int | None
    style: str
    updated_at: str


@dataclass(frozen=True, slots=True)
class ModelUsageRow:
    """Aggregated token/cost telemetry for one model."""

    model_used: str
    calls: int
    fallback_calls: int
    prompt_tokens: int
    completion_tokens: int
    thought_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    unpriced_calls: int
    avg_latency_ms: float


@dataclass(frozen=True, slots=True)
class ScopeUsageRow:
    """Aggregated token/cost telemetry for a single call scope."""

    scope: str
    calls: int
    total_tokens: int
    estimated_cost_usd: float


@dataclass(frozen=True, slots=True)
class AIUsageSummary:
    """Aggregated token, cost, fallback, and latency telemetry across AI requests."""

    calls: int
    failed_calls: int
    fallback_calls: int
    prompt_tokens: int
    completion_tokens: int
    thought_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    unpriced_calls: int
    avg_latency_ms: float
    by_model: tuple[ModelUsageRow, ...]
    by_scope: tuple[ScopeUsageRow, ...]


class MemoryDatabase:
    """SQLite database backing the agent's memory and autonomy configuration."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        if str(db_path) != ":memory:":
            self._conn.execute("PRAGMA journal_mode=WAL")
        self._conn.execute("PRAGMA busy_timeout=5000")
        self._init_schema()

    def _init_schema(self) -> None:
        now = _utc_now_iso()
        with self._conn:
            self._conn.executescript(
                f"""
                CREATE TABLE IF NOT EXISTS memories (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    scope TEXT NOT NULL CHECK (scope IN ('personal', 'group', 'global')),
                    chat_id INTEGER,
                    source_chat_id INTEGER,
                    source_title TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    topic TEXT NOT NULL DEFAULT '',
                    confidence REAL NOT NULL DEFAULT 0.7,
                    provenance TEXT NOT NULL DEFAULT '',
                    embedding_json TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    memory_kind TEXT NOT NULL DEFAULT 'semantic',
                    status TEXT NOT NULL DEFAULT 'active',
                    subject_key TEXT NOT NULL DEFAULT '',
                    reinforce_count INTEGER NOT NULL DEFAULT 1,
                    access_count INTEGER NOT NULL DEFAULT 0,
                    last_accessed_at TEXT NOT NULL DEFAULT '',
                    superseded_by INTEGER,
                    decay_rate REAL NOT NULL DEFAULT 0.02
                );
                CREATE INDEX IF NOT EXISTS idx_memories_scope_chat
                    ON memories (scope, chat_id);

                CREATE TABLE IF NOT EXISTS mounted_contexts (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    source_ref TEXT NOT NULL,
                    label TEXT NOT NULL DEFAULT '',
                    content TEXT NOT NULL,
                    scope TEXT NOT NULL DEFAULT 'mounted',
                    memory_id INTEGER,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_mounted_chat
                    ON mounted_contexts (chat_id, id);

                CREATE TABLE IF NOT EXISTS autonomy_global (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    enabled INTEGER NOT NULL DEFAULT 1,
                    mode TEXT NOT NULL DEFAULT 'active_participant',
                    paused_until TEXT NOT NULL DEFAULT '',
                    quiet_start TEXT NOT NULL DEFAULT '',
                    quiet_end TEXT NOT NULL DEFAULT '',
                    default_hourly_limit INTEGER NOT NULL DEFAULT 0,
                    global_hourly_limit INTEGER NOT NULL DEFAULT 0,
                    updated_at TEXT NOT NULL
                );
                INSERT OR IGNORE INTO autonomy_global
                    (id, enabled, mode, paused_until, quiet_start, quiet_end,
                     default_hourly_limit, global_hourly_limit, updated_at)
                VALUES (1, 1, 'active_participant', '', '', '', 0, 0, '{now}');

                CREATE TABLE IF NOT EXISTS group_settings (
                    chat_id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 0,
                    muted INTEGER NOT NULL DEFAULT 0,
                    hourly_limit INTEGER,
                    style TEXT NOT NULL DEFAULT 'adaptive',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS ai_usage_logs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    provider TEXT NOT NULL,
                    operation TEXT NOT NULL,
                    requested_model TEXT NOT NULL,
                    model_used TEXT NOT NULL,
                    fallback_used INTEGER NOT NULL DEFAULT 0,
                    scope TEXT NOT NULL DEFAULT '',
                    chat_id INTEGER,
                    prompt_tokens INTEGER NOT NULL DEFAULT 0,
                    completion_tokens INTEGER NOT NULL DEFAULT 0,
                    thought_tokens INTEGER NOT NULL DEFAULT 0,
                    total_tokens INTEGER NOT NULL DEFAULT 0,
                    estimated_cost_usd REAL,
                    latency_ms REAL NOT NULL DEFAULT 0.0,
                    success INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_ai_usage_created_at
                    ON ai_usage_logs (created_at);
                CREATE INDEX IF NOT EXISTS idx_ai_usage_model
                    ON ai_usage_logs (model_used);
                """
            )
            self._ensure_memory_lifecycle_columns()
            self._conn.executescript(
                """
                CREATE INDEX IF NOT EXISTS idx_memories_status_scope
                    ON memories (status, scope, chat_id);
                CREATE INDEX IF NOT EXISTS idx_memories_subject
                    ON memories (scope, chat_id, subject_key);
                """
            )

    def _ensure_memory_lifecycle_columns(self) -> None:
        existing = {str(row["name"]) for row in self._conn.execute("PRAGMA table_info(memories)").fetchall()}
        migrations = (
            ("memory_kind", "TEXT NOT NULL DEFAULT 'semantic'"),
            ("status", "TEXT NOT NULL DEFAULT 'active'"),
            ("subject_key", "TEXT NOT NULL DEFAULT ''"),
            ("reinforce_count", "INTEGER NOT NULL DEFAULT 1"),
            ("access_count", "INTEGER NOT NULL DEFAULT 0"),
            ("last_accessed_at", "TEXT NOT NULL DEFAULT ''"),
            ("superseded_by", "INTEGER"),
            ("decay_rate", "REAL NOT NULL DEFAULT 0.02"),
        )
        for col, definition in migrations:
            if col not in existing:
                self._conn.execute(f"ALTER TABLE memories ADD COLUMN {col} {definition}")

    def ping(self) -> bool:
        """Verify SQLite memory store is reachable and responsive."""
        row = self._conn.execute("SELECT 1").fetchone()
        return row is not None and row[0] == 1

    def close(self) -> None:
        self._conn.close()

    # -- Memories -------------------------------------------------------------

    def insert_memory(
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
        embedding: list[float] | None = None,
        memory_kind: str = "semantic",
        status: str = "active",
        subject_key: str = "",
        reinforce_count: int = 1,
        superseded_by: int | None = None,
        decay_rate: float = 0.02,
    ) -> MemoryRecord:
        if scope not in {"personal", "group", "global"}:
            raise ValueError(f"Invalid memory scope: {scope!r}")
        if status not in {"active", "superseded", "consolidated", "archived"}:
            raise ValueError(f"Invalid memory status: {status!r}")
        now = _utc_now_iso()
        emb_json = json.dumps(embedding) if embedding else ""
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO memories
                    (scope, chat_id, source_chat_id, source_title, content, topic,
                     confidence, provenance, embedding_json, created_at, updated_at,
                     memory_kind, status, subject_key, reinforce_count, access_count,
                     last_accessed_at, superseded_by, decay_rate)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    scope,
                    chat_id,
                    source_chat_id,
                    source_title,
                    content.strip(),
                    topic.strip(),
                    max(0.0, min(1.0, confidence)),
                    provenance.strip(),
                    emb_json,
                    now,
                    now,
                    memory_kind.strip() or "semantic",
                    status,
                    subject_key.strip()[:120],
                    max(1, int(reinforce_count)),
                    0,
                    now,
                    superseded_by,
                    max(0.0, float(decay_rate)),
                ),
            )
        row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._row_to_memory(row)

    def get_memory(self, memory_id: int) -> MemoryRecord | None:
        row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (memory_id,)).fetchone()
        return self._row_to_memory(row) if row else None

    def fetch_memories(
        self,
        *,
        scopes: tuple[str, ...],
        chat_id: int | None = None,
        limit: int = 200,
        include_inactive: bool = False,
    ) -> list[MemoryRecord]:
        if not scopes:
            return []
        clauses: list[str] = []
        params: list[object] = []
        for scope in scopes:
            if scope == "group" and chat_id is not None:
                clauses.append("(scope = 'group' AND chat_id = ?)")
                params.append(chat_id)
            else:
                clauses.append("scope = ?")
                params.append(scope)
        where = "(" + " OR ".join(clauses) + ")"
        if not include_inactive:
            where += " AND status = 'active'"
        params.append(limit)
        rows = self._conn.execute(
            f"SELECT * FROM memories WHERE {where} ORDER BY id DESC LIMIT ?",
            params,
        ).fetchall()
        return [self._row_to_memory(r) for r in rows]

    def reinforce_memory(
        self,
        memory_id: int,
        *,
        confidence_boost: float = 0.05,
        content: str | None = None,
        topic: str | None = None,
        subject_key: str | None = None,
        embedding: list[float] | None = None,
    ) -> MemoryRecord | None:
        existing = self.get_memory(memory_id)
        if existing is None:
            return None
        now = _utc_now_iso()
        next_conf = min(0.98, round(existing.confidence + max(0.0, confidence_boost), 4))
        next_content = content.strip() if content and content.strip() else existing.content
        next_topic = topic.strip() if topic and topic.strip() else existing.topic
        next_subject = (
            subject_key.strip()[:120] if subject_key and subject_key.strip() else existing.subject_key
        )
        next_emb = (
            json.dumps(embedding)
            if embedding
            else json.dumps(list(existing.embedding))
            if existing.embedding
            else ""
        )
        with self._conn:
            self._conn.execute(
                """
                UPDATE memories
                SET content = ?,
                    topic = ?,
                    subject_key = ?,
                    confidence = ?,
                    embedding_json = ?,
                    reinforce_count = reinforce_count + 1,
                    updated_at = ?,
                    last_accessed_at = ?
                WHERE id = ?
                """,
                (
                    next_content,
                    next_topic,
                    next_subject,
                    next_conf,
                    next_emb,
                    now,
                    now,
                    memory_id,
                ),
            )
        return self.get_memory(memory_id)

    def mark_memories_status(
        self,
        memory_ids: Sequence[int],
        *,
        status: str,
        superseded_by: int | None = None,
    ) -> int:
        if status not in {"active", "superseded", "consolidated", "archived"}:
            raise ValueError(f"Invalid memory status: {status!r}")
        ids = [int(mid) for mid in memory_ids if int(mid) > 0]
        if not ids:
            return 0
        now = _utc_now_iso()
        placeholders = ", ".join("?" for _ in ids)
        with self._conn:
            cur = self._conn.execute(
                f"UPDATE memories SET status = ?, superseded_by = ?, updated_at = ? "
                f"WHERE id IN ({placeholders})",
                [status, superseded_by, now, *ids],
            )
        return cur.rowcount

    def touch_memory(
        self,
        memory_id: int,
        *,
        updated_at: str | None = None,
        last_accessed_at: str | None = None,
        created_at: str | None = None,
    ) -> MemoryRecord | None:
        existing = self.get_memory(memory_id)
        if existing is None:
            return None
        with self._conn:
            self._conn.execute(
                """
                UPDATE memories
                SET created_at = COALESCE(?, created_at),
                    updated_at = COALESCE(?, updated_at),
                    last_accessed_at = COALESCE(?, last_accessed_at)
                WHERE id = ?
                """,
                (created_at, updated_at, last_accessed_at, memory_id),
            )
        return self.get_memory(memory_id)

    def delete_memories_matching(
        self,
        query: str,
        *,
        scopes: tuple[str, ...] | None = None,
    ) -> int:
        like = f"%{query.strip()}%"
        params: list[object] = [like, like]
        sql = "DELETE FROM memories WHERE (content LIKE ? OR topic LIKE ? OR subject_key LIKE ?)"
        params.append(like)
        if scopes:
            placeholders = ", ".join("?" for _ in scopes)
            sql += f" AND scope IN ({placeholders})"
            params.extend(scopes)
        with self._conn:
            cur = self._conn.execute(sql, params)
        return cur.rowcount

    def memory_counts_by_scope(self, *, active_only: bool = True) -> dict[str, int]:
        counts = {"personal": 0, "group": 0, "global": 0}
        where = "WHERE status = 'active'" if active_only else ""
        rows = self._conn.execute(
            f"SELECT scope, COUNT(*) AS cnt FROM memories {where} GROUP BY scope"
        ).fetchall()
        for row in rows:
            counts[row["scope"]] = int(row["cnt"])
        return counts

    def lifecycle_stats(self) -> dict[str, int]:
        stats = {"active": 0, "superseded": 0, "consolidated": 0, "archived": 0, "mounted": 0}
        rows = self._conn.execute("SELECT status, COUNT(*) AS cnt FROM memories GROUP BY status").fetchall()
        for row in rows:
            stats[str(row["status"])] = int(row["cnt"])
        m_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM mounted_contexts").fetchone()
        stats["mounted"] = int(m_row["cnt"]) if m_row else 0
        return stats

    def list_memory_history(self, *, limit: int = 10) -> list[MemoryRecord]:
        rows = self._conn.execute(
            "SELECT * FROM memories WHERE status != 'active' ORDER BY updated_at DESC, id DESC LIMIT ?",
            (max(1, int(limit)),),
        ).fetchall()
        return [self._row_to_memory(r) for r in rows]

    # -- Mounted Contexts (.mount) -------------------------------------------

    def add_mount(
        self,
        *,
        chat_id: int,
        source_ref: str,
        content: str,
        label: str = "",
        scope: str = "mounted",
        memory_id: int | None = None,
        max_mounts_per_chat: int = 5,
    ) -> MountedContext:
        existing = self._conn.execute(
            "SELECT COUNT(*) AS cnt FROM mounted_contexts WHERE chat_id = ?",
            (chat_id,),
        ).fetchone()
        if existing and int(existing["cnt"]) >= max_mounts_per_chat:
            raise ValueError(
                f"Mount limit ({max_mounts_per_chat} per chat) reached; run `.mount clear` first."
            )
        now = _utc_now_iso()
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO mounted_contexts
                    (chat_id, source_ref, label, content, scope, memory_id, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    chat_id,
                    source_ref.strip()[:240],
                    label.strip()[:120],
                    content.strip()[:2500],
                    scope,
                    memory_id,
                    now,
                ),
            )
        row = self._conn.execute("SELECT * FROM mounted_contexts WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._row_to_mount(row)

    def list_mounts(
        self,
        chat_id: int,
        *,
        include_personal: bool = False,
        limit: int = 5,
    ) -> list[MountedContext]:
        lim = max(1, min(10, int(limit)))
        if include_personal:
            rows = self._conn.execute(
                "SELECT * FROM mounted_contexts WHERE chat_id = ? ORDER BY id DESC LIMIT ?",
                (chat_id, lim),
            ).fetchall()
        else:
            rows = self._conn.execute(
                "SELECT * FROM mounted_contexts WHERE chat_id = ? AND scope != 'personal' "
                "ORDER BY id DESC LIMIT ?",
                (chat_id, lim),
            ).fetchall()
        rows.reverse()
        return [self._row_to_mount(r) for r in rows]

    def clear_mounts(self, chat_id: int, *, mount_id: int | None = None) -> int:
        with self._conn:
            if mount_id is not None:
                cur = self._conn.execute(
                    "DELETE FROM mounted_contexts WHERE chat_id = ? AND id = ?",
                    (chat_id, mount_id),
                )
            else:
                cur = self._conn.execute(
                    "DELETE FROM mounted_contexts WHERE chat_id = ?",
                    (chat_id,),
                )
        return cur.rowcount

    @staticmethod
    def _row_to_mount(row: sqlite3.Row) -> MountedContext:
        return MountedContext(
            id=row["id"],
            chat_id=row["chat_id"],
            source_ref=row["source_ref"],
            label=row["label"],
            content=row["content"],
            scope=row["scope"],
            memory_id=row["memory_id"],
            created_at=row["created_at"],
        )

    @staticmethod
    def _row_to_memory(row: sqlite3.Row) -> MemoryRecord:
        raw_emb = row["embedding_json"]
        emb = tuple(float(x) for x in json.loads(raw_emb)) if raw_emb else ()
        keys = set(row.keys())
        return MemoryRecord(
            id=row["id"],
            scope=row["scope"],
            chat_id=row["chat_id"],
            source_chat_id=row["source_chat_id"],
            source_title=row["source_title"],
            content=row["content"],
            topic=row["topic"],
            confidence=float(row["confidence"]),
            provenance=row["provenance"],
            embedding=emb,
            created_at=row["created_at"],
            updated_at=row["updated_at"],
            memory_kind=str(row["memory_kind"]) if "memory_kind" in keys else "semantic",
            status=str(row["status"]) if "status" in keys else "active",
            subject_key=str(row["subject_key"]) if "subject_key" in keys else "",
            reinforce_count=int(row["reinforce_count"]) if "reinforce_count" in keys else 1,
            access_count=int(row["access_count"]) if "access_count" in keys else 0,
            last_accessed_at=str(row["last_accessed_at"]) if "last_accessed_at" in keys else "",
            superseded_by=row["superseded_by"] if "superseded_by" in keys else None,
            decay_rate=float(row["decay_rate"]) if "decay_rate" in keys else 0.02,
        )

    # -- Global Autonomy State ------------------------------------------------

    def get_global_state(self) -> AutonomyGlobalState:
        row = self._conn.execute("SELECT * FROM autonomy_global WHERE id = 1").fetchone()
        return AutonomyGlobalState(
            enabled=bool(row["enabled"]),
            mode=row["mode"],
            paused_until=row["paused_until"],
            quiet_start=row["quiet_start"],
            quiet_end=row["quiet_end"],
            default_hourly_limit=int(row["default_hourly_limit"]),
            global_hourly_limit=int(row["global_hourly_limit"]),
            updated_at=row["updated_at"],
        )

    def update_global_state(
        self,
        *,
        enabled: bool | None = None,
        mode: str | None = None,
        paused_until: str | None = None,
        quiet_start: str | None = None,
        quiet_end: str | None = None,
        default_hourly_limit: int | None = None,
        global_hourly_limit: int | None = None,
    ) -> AutonomyGlobalState:
        cur = self.get_global_state()
        now = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                UPDATE autonomy_global SET
                    enabled = ?,
                    mode = ?,
                    paused_until = ?,
                    quiet_start = ?,
                    quiet_end = ?,
                    default_hourly_limit = ?,
                    global_hourly_limit = ?,
                    updated_at = ?
                WHERE id = 1
                """,
                (
                    int(cur.enabled if enabled is None else enabled),
                    cur.mode if mode is None else mode,
                    cur.paused_until if paused_until is None else paused_until,
                    cur.quiet_start if quiet_start is None else quiet_start,
                    cur.quiet_end if quiet_end is None else quiet_end,
                    cur.default_hourly_limit if default_hourly_limit is None else default_hourly_limit,
                    cur.global_hourly_limit if global_hourly_limit is None else global_hourly_limit,
                    now,
                ),
            )
        return self.get_global_state()

    # -- Group Settings -------------------------------------------------------

    def get_group_setting(self, chat_id: int) -> GroupSetting | None:
        row = self._conn.execute("SELECT * FROM group_settings WHERE chat_id = ?", (chat_id,)).fetchone()
        return self._row_to_group(row) if row else None

    def upsert_group_setting(
        self,
        chat_id: int,
        *,
        title: str | None = None,
        enabled: bool | None = None,
        muted: bool | None = None,
        hourly_limit: int | None = None,
        style: str | None = None,
    ) -> GroupSetting:
        existing = self.get_group_setting(chat_id)
        now = _utc_now_iso()
        next_title = title if title is not None else (existing.title if existing else str(chat_id))
        next_enabled = bool(enabled) if enabled is not None else (existing.enabled if existing else False)
        next_muted = bool(muted) if muted is not None else (existing.muted if existing else False)
        next_limit = (
            hourly_limit if hourly_limit is not None else (existing.hourly_limit if existing else None)
        )
        next_style = style if style is not None else (existing.style if existing else "adaptive")
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO group_settings
                    (chat_id, title, enabled, muted, hourly_limit, style, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(chat_id) DO UPDATE SET
                    title = excluded.title,
                    enabled = excluded.enabled,
                    muted = excluded.muted,
                    hourly_limit = excluded.hourly_limit,
                    style = excluded.style,
                    updated_at = excluded.updated_at
                """,
                (
                    chat_id,
                    next_title,
                    int(next_enabled),
                    int(next_muted),
                    next_limit,
                    next_style,
                    now,
                ),
            )
        return self.get_group_setting(chat_id)  # type: ignore[return-value]

    def list_group_settings(self) -> list[GroupSetting]:
        rows = self._conn.execute("SELECT * FROM group_settings ORDER BY title ASC").fetchall()
        return [self._row_to_group(r) for r in rows]

    def reset_group_settings(self) -> None:
        with self._conn:
            self._conn.execute("DELETE FROM group_settings")

    @staticmethod
    def _row_to_group(row: sqlite3.Row) -> GroupSetting:
        return GroupSetting(
            chat_id=row["chat_id"],
            title=row["title"],
            enabled=bool(row["enabled"]),
            muted=bool(row["muted"]),
            hourly_limit=row["hourly_limit"],
            style=row["style"],
            updated_at=row["updated_at"],
        )

    # -- AI Token & Cost Telemetry -------------------------------------------

    def record_ai_usage(
        self,
        *,
        provider: str,
        operation: str,
        requested_model: str,
        model_used: str,
        fallback_used: bool,
        prompt_tokens: int,
        completion_tokens: int,
        thought_tokens: int,
        total_tokens: int,
        estimated_cost_usd: float | None,
        latency_ms: float,
        scope: str = "",
        chat_id: int | None = None,
        success: bool = True,
    ) -> None:
        """Persist a single AI call telemetry row."""
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO ai_usage_logs (
                    provider, operation, requested_model, model_used, fallback_used,
                    scope, chat_id, prompt_tokens, completion_tokens, thought_tokens,
                    total_tokens, estimated_cost_usd, latency_ms, success, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    provider,
                    operation,
                    requested_model,
                    model_used,
                    int(bool(fallback_used)),
                    scope,
                    chat_id,
                    max(0, int(prompt_tokens)),
                    max(0, int(completion_tokens)),
                    max(0, int(thought_tokens)),
                    max(0, int(total_tokens)),
                    estimated_cost_usd,
                    max(0.0, float(latency_ms)),
                    int(bool(success)),
                    _utc_now_iso(),
                ),
            )

    def get_ai_usage_summary(self, *, since_iso: str | None = None) -> AIUsageSummary:
        """Aggregate token, cost, fallback, and latency statistics."""
        where_clause = "WHERE created_at >= ?" if since_iso else ""
        params: tuple[str, ...] = (since_iso,) if since_iso else ()

        totals = self._conn.execute(
            f"""
            SELECT
                COUNT(*) AS calls,
                COALESCE(SUM(CASE WHEN success = 0 THEN 1 ELSE 0 END), 0) AS failed_calls,
                COALESCE(SUM(fallback_used), 0) AS fallback_calls,
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                COALESCE(SUM(thought_tokens), 0) AS thought_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(COALESCE(estimated_cost_usd, 0.0)), 0.0) AS cost_usd,
                COALESCE(SUM(CASE WHEN success = 1 AND estimated_cost_usd IS NULL THEN 1 ELSE 0 END), 0)
                    AS unpriced_calls,
                COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms
            FROM ai_usage_logs
            {where_clause}
            """,
            params,
        ).fetchone()

        model_rows = self._conn.execute(
            f"""
            SELECT
                model_used,
                COUNT(*) AS calls,
                COALESCE(SUM(fallback_used), 0) AS fallback_calls,
                COALESCE(SUM(prompt_tokens), 0) AS prompt_tokens,
                COALESCE(SUM(completion_tokens), 0) AS completion_tokens,
                COALESCE(SUM(thought_tokens), 0) AS thought_tokens,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(COALESCE(estimated_cost_usd, 0.0)), 0.0) AS cost_usd,
                COALESCE(SUM(CASE WHEN success = 1 AND estimated_cost_usd IS NULL THEN 1 ELSE 0 END), 0)
                    AS unpriced_calls,
                COALESCE(AVG(latency_ms), 0.0) AS avg_latency_ms
            FROM ai_usage_logs
            {where_clause}
            GROUP BY model_used
            ORDER BY total_tokens DESC, calls DESC
            """,
            params,
        ).fetchall()

        scope_rows = self._conn.execute(
            f"""
            SELECT
                CASE WHEN scope = '' THEN operation ELSE scope END AS scope_label,
                COUNT(*) AS calls,
                COALESCE(SUM(total_tokens), 0) AS total_tokens,
                COALESCE(SUM(COALESCE(estimated_cost_usd, 0.0)), 0.0) AS cost_usd
            FROM ai_usage_logs
            {where_clause}
            GROUP BY scope_label
            ORDER BY total_tokens DESC, calls DESC
            """,
            params,
        ).fetchall()

        return AIUsageSummary(
            calls=int(totals["calls"]),
            failed_calls=int(totals["failed_calls"]),
            fallback_calls=int(totals["fallback_calls"]),
            prompt_tokens=int(totals["prompt_tokens"]),
            completion_tokens=int(totals["completion_tokens"]),
            thought_tokens=int(totals["thought_tokens"]),
            total_tokens=int(totals["total_tokens"]),
            estimated_cost_usd=round(float(totals["cost_usd"]), 6),
            unpriced_calls=int(totals["unpriced_calls"]),
            avg_latency_ms=round(float(totals["avg_latency_ms"]), 1),
            by_model=tuple(
                ModelUsageRow(
                    model_used=str(r["model_used"]),
                    calls=int(r["calls"]),
                    fallback_calls=int(r["fallback_calls"]),
                    prompt_tokens=int(r["prompt_tokens"]),
                    completion_tokens=int(r["completion_tokens"]),
                    thought_tokens=int(r["thought_tokens"]),
                    total_tokens=int(r["total_tokens"]),
                    estimated_cost_usd=round(float(r["cost_usd"]), 6),
                    unpriced_calls=int(r["unpriced_calls"]),
                    avg_latency_ms=round(float(r["avg_latency_ms"]), 1),
                )
                for r in model_rows
            ),
            by_scope=tuple(
                ScopeUsageRow(
                    scope=str(r["scope_label"]),
                    calls=int(r["calls"]),
                    total_tokens=int(r["total_tokens"]),
                    estimated_cost_usd=round(float(r["cost_usd"]), 6),
                )
                for r in scope_rows
            ),
        )

    def reset_ai_usage(self) -> int:
        """Delete persisted AI usage rows and return the number deleted."""
        with self._conn:
            cur = self._conn.execute("DELETE FROM ai_usage_logs")
            return cur.rowcount
