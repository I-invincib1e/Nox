"""SQLite persistence for layered memories, group settings, and autonomy state."""

from __future__ import annotations

import json
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path


def _utc_now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


@dataclass(frozen=True, slots=True)
class MemoryRecord:
    """Single stored memory item with scope, provenance, confidence, and optional embedding."""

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


class MemoryDatabase:
    """SQLite database backing the agent's memory and autonomy configuration."""

    def __init__(self, db_path: str | Path) -> None:
        self.db_path = Path(db_path)
        if str(db_path) != ":memory:":
            self.db_path.parent.mkdir(parents=True, exist_ok=True)
        self._conn = sqlite3.connect(str(self.db_path), check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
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
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_memories_scope_chat
                    ON memories (scope, chat_id);

                CREATE TABLE IF NOT EXISTS autonomy_global (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    enabled INTEGER NOT NULL DEFAULT 1,
                    mode TEXT NOT NULL DEFAULT 'active_participant',
                    paused_until TEXT NOT NULL DEFAULT '',
                    quiet_start TEXT NOT NULL DEFAULT '',
                    quiet_end TEXT NOT NULL DEFAULT '',
                    default_hourly_limit INTEGER NOT NULL DEFAULT 5,
                    global_hourly_limit INTEGER NOT NULL DEFAULT 20,
                    updated_at TEXT NOT NULL
                );
                INSERT OR IGNORE INTO autonomy_global
                    (id, enabled, mode, paused_until, quiet_start, quiet_end,
                     default_hourly_limit, global_hourly_limit, updated_at)
                VALUES (1, 1, 'active_participant', '', '', '', 5, 20, '{now}');

                CREATE TABLE IF NOT EXISTS group_settings (
                    chat_id INTEGER PRIMARY KEY,
                    title TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 0,
                    muted INTEGER NOT NULL DEFAULT 0,
                    hourly_limit INTEGER,
                    style TEXT NOT NULL DEFAULT 'adaptive',
                    updated_at TEXT NOT NULL
                );
                """
            )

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
    ) -> MemoryRecord:
        if scope not in {"personal", "group", "global"}:
            raise ValueError(f"Invalid memory scope: {scope!r}")
        now = _utc_now_iso()
        emb_json = json.dumps(embedding) if embedding else ""
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO memories
                    (scope, chat_id, source_chat_id, source_title, content, topic,
                     confidence, provenance, embedding_json, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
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
                ),
            )
        row = self._conn.execute("SELECT * FROM memories WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._row_to_memory(row)

    def fetch_memories(
        self,
        *,
        scopes: tuple[str, ...],
        chat_id: int | None = None,
        limit: int = 200,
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
        where = " OR ".join(clauses)
        params.append(limit)
        rows = self._conn.execute(
            f"SELECT * FROM memories WHERE {where} ORDER BY id DESC LIMIT ?",
            params,
        ).fetchall()
        return [self._row_to_memory(r) for r in rows]

    def delete_memories_matching(
        self,
        query: str,
        *,
        scopes: tuple[str, ...] | None = None,
    ) -> int:
        like = f"%{query.strip()}%"
        params: list[object] = [like, like]
        sql = "DELETE FROM memories WHERE (content LIKE ? OR topic LIKE ?)"
        if scopes:
            placeholders = ", ".join("?" for _ in scopes)
            sql += f" AND scope IN ({placeholders})"
            params.extend(scopes)
        with self._conn:
            cur = self._conn.execute(sql, params)
        return cur.rowcount

    def memory_counts_by_scope(self) -> dict[str, int]:
        counts = {"personal": 0, "group": 0, "global": 0}
        rows = self._conn.execute(
            "SELECT scope, COUNT(*) AS cnt FROM memories GROUP BY scope"
        ).fetchall()
        for row in rows:
            counts[row["scope"]] = int(row["cnt"])
        return counts

    @staticmethod
    def _row_to_memory(row: sqlite3.Row) -> MemoryRecord:
        raw_emb = row["embedding_json"]
        emb = tuple(float(x) for x in json.loads(raw_emb)) if raw_emb else ()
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
                    cur.default_hourly_limit
                    if default_hourly_limit is None
                    else default_hourly_limit,
                    cur.global_hourly_limit if global_hourly_limit is None else global_hourly_limit,
                    now,
                ),
            )
        return self.get_global_state()

    # -- Group Settings -------------------------------------------------------

    def get_group_setting(self, chat_id: int) -> GroupSetting | None:
        row = self._conn.execute(
            "SELECT * FROM group_settings WHERE chat_id = ?", (chat_id,)
        ).fetchone()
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
        next_title = (
            title
            if title is not None
            else (existing.title if existing else str(chat_id))
        )
        next_enabled = (
            bool(enabled) if enabled is not None else (existing.enabled if existing else False)
        )
        next_muted = bool(muted) if muted is not None else (existing.muted if existing else False)
        next_limit = hourly_limit if hourly_limit is not None else (
            existing.hourly_limit if existing else None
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

