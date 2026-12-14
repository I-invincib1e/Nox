"""SQLite persistence for AFK state, forwarding/watch/archive rules, and AI auto-reply."""

from __future__ import annotations

import sqlite3
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

_RULE_TABLES = frozenset({"forward_rules", "watch_rules", "archive_rules"})


def _utc_now_iso() -> str:
    return datetime.now(UTC).isoformat()


@dataclass(frozen=True, slots=True)
class AfkState:
    """Persisted AFK status."""

    enabled: bool
    reason: str
    since: datetime | None


@dataclass(frozen=True, slots=True)
class ForwardRule:
    """Auto-forward rule from source chat to target chat."""

    id: int
    source_chat_id: int
    source_title: str
    target_chat_id: int
    target_title: str
    keyword_filter: str
    enabled: bool
    created_at: str


@dataclass(frozen=True, slots=True)
class WatchRule:
    """Keyword or regex monitoring rule."""

    id: int
    pattern: str
    is_regex: bool
    chat_id: int | None
    chat_title: str
    enabled: bool
    created_at: str


@dataclass(frozen=True, slots=True)
class ArchiveRule:
    """Auto-archive rule for a source chat."""

    id: int
    source_chat_id: int
    source_title: str
    target: str
    target_title: str
    enabled: bool
    created_at: str


@dataclass(frozen=True, slots=True)
class ArchivedMessage:
    """Archived message stored locally for search and recovery."""

    id: int
    chat_id: int
    chat_title: str
    message_id: int
    sender_name: str
    text: str
    media_type: str
    archived_at: str


@dataclass(frozen=True, slots=True)
class AutoReplyRule:
    """AI auto-reply configuration for a chat or private DM scope."""

    scope: str
    enabled: bool
    system_prompt: str
    updated_at: str


class Storage:
    """Lightweight SQLite state store for the userbot."""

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
        with self._conn:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS afk_state (
                    id INTEGER PRIMARY KEY CHECK (id = 1),
                    enabled INTEGER NOT NULL DEFAULT 0,
                    reason TEXT NOT NULL DEFAULT '',
                    since TEXT
                );
                INSERT OR IGNORE INTO afk_state (id, enabled, reason, since)
                VALUES (1, 0, '', NULL);

                CREATE TABLE IF NOT EXISTS forward_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_chat_id INTEGER NOT NULL,
                    source_title TEXT NOT NULL,
                    target_chat_id INTEGER NOT NULL,
                    target_title TEXT NOT NULL,
                    keyword_filter TEXT NOT NULL DEFAULT '',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS watch_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    pattern TEXT NOT NULL,
                    is_regex INTEGER NOT NULL DEFAULT 0,
                    chat_id INTEGER,
                    chat_title TEXT NOT NULL DEFAULT 'All Chats',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS archive_rules (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_chat_id INTEGER NOT NULL UNIQUE,
                    source_title TEXT NOT NULL,
                    target TEXT NOT NULL DEFAULT 'me',
                    target_title TEXT NOT NULL DEFAULT 'Saved Messages',
                    enabled INTEGER NOT NULL DEFAULT 1,
                    created_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS archived_messages (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    chat_id INTEGER NOT NULL,
                    chat_title TEXT NOT NULL,
                    message_id INTEGER NOT NULL,
                    sender_name TEXT NOT NULL,
                    text TEXT NOT NULL,
                    media_type TEXT NOT NULL DEFAULT '',
                    archived_at TEXT NOT NULL,
                    UNIQUE(chat_id, message_id)
                );

                CREATE TABLE IF NOT EXISTS autoreply_rules (
                    scope TEXT PRIMARY KEY,
                    enabled INTEGER NOT NULL DEFAULT 0,
                    system_prompt TEXT NOT NULL DEFAULT '',
                    updated_at TEXT NOT NULL
                );

                CREATE TABLE IF NOT EXISTS bot_settings (
                    key TEXT PRIMARY KEY,
                    value TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                """
            )

    def ping(self) -> bool:
        """Verify SQLite state database is reachable and responsive."""
        row = self._conn.execute("SELECT 1").fetchone()
        return row is not None and row[0] == 1

    def close(self) -> None:
        """Close the underlying SQLite connection."""
        self._conn.close()

    # -- AFK ------------------------------------------------------------------

    def get_afk(self) -> AfkState:
        row = self._conn.execute("SELECT enabled, reason, since FROM afk_state WHERE id = 1").fetchone()
        since = datetime.fromisoformat(row["since"]) if row["since"] else None
        return AfkState(enabled=bool(row["enabled"]), reason=row["reason"], since=since)

    def set_afk(self, enabled: bool, reason: str = "") -> AfkState:
        now = _utc_now_iso() if enabled else None
        with self._conn:
            self._conn.execute(
                "UPDATE afk_state SET enabled = ?, reason = ?, since = ? WHERE id = 1",
                (int(enabled), reason.strip(), now),
            )
        return self.get_afk()

    # -- Shared rule helpers --------------------------------------------------

    def _delete_rule(self, table: str, rule_id: int) -> bool:
        if table not in _RULE_TABLES:
            raise ValueError(f"Unsupported rule table: {table}")
        with self._conn:
            cur = self._conn.execute(f"DELETE FROM {table} WHERE id = ?", (rule_id,))
        return cur.rowcount > 0

    def _toggle_rule(self, table: str, rule_id: int) -> bool | None:
        if table not in _RULE_TABLES:
            raise ValueError(f"Unsupported rule table: {table}")
        row = self._conn.execute(f"SELECT enabled FROM {table} WHERE id = ?", (rule_id,)).fetchone()
        if row is None:
            return None
        new_state = not bool(row["enabled"])
        with self._conn:
            self._conn.execute(
                f"UPDATE {table} SET enabled = ? WHERE id = ?",
                (int(new_state), rule_id),
            )
        return new_state

    # -- Forward rules --------------------------------------------------------

    def add_forward_rule(
        self,
        source_chat_id: int,
        source_title: str,
        target_chat_id: int,
        target_title: str,
        keyword_filter: str = "",
    ) -> ForwardRule:
        now = _utc_now_iso()
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO forward_rules
                    (
                        source_chat_id,
                        source_title,
                        target_chat_id,
                        target_title,
                        keyword_filter,
                        enabled,
                        created_at
                    )
                VALUES (?, ?, ?, ?, ?, 1, ?)
                """,
                (source_chat_id, source_title, target_chat_id, target_title, keyword_filter.strip(), now),
            )
        return self.get_forward_rule(cur.lastrowid)  # type: ignore[return-value]

    def get_forward_rule(self, rule_id: int) -> ForwardRule | None:
        row = self._conn.execute("SELECT * FROM forward_rules WHERE id = ?", (rule_id,)).fetchone()
        return self._row_to_forward_rule(row) if row else None

    def list_forward_rules(self, *, enabled_only: bool = False) -> list[ForwardRule]:
        query = "SELECT * FROM forward_rules"
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY id ASC"
        rows = self._conn.execute(query).fetchall()
        return [self._row_to_forward_rule(r) for r in rows]

    def toggle_forward_rule(self, rule_id: int) -> bool | None:
        return self._toggle_rule("forward_rules", rule_id)

    def delete_forward_rule(self, rule_id: int) -> bool:
        return self._delete_rule("forward_rules", rule_id)

    @staticmethod
    def _row_to_forward_rule(row: sqlite3.Row) -> ForwardRule:
        return ForwardRule(
            id=row["id"],
            source_chat_id=row["source_chat_id"],
            source_title=row["source_title"],
            target_chat_id=row["target_chat_id"],
            target_title=row["target_title"],
            keyword_filter=row["keyword_filter"],
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
        )

    # -- Watch rules ----------------------------------------------------------

    def add_watch_rule(
        self,
        pattern: str,
        *,
        is_regex: bool = False,
        chat_id: int | None = None,
        chat_title: str = "All Chats",
    ) -> WatchRule:
        now = _utc_now_iso()
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT INTO watch_rules (pattern, is_regex, chat_id, chat_title, enabled, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                """,
                (pattern, int(is_regex), chat_id, chat_title, now),
            )
        row = self._conn.execute("SELECT * FROM watch_rules WHERE id = ?", (cur.lastrowid,)).fetchone()
        return self._row_to_watch_rule(row)

    def list_watch_rules(self, *, enabled_only: bool = False) -> list[WatchRule]:
        query = "SELECT * FROM watch_rules"
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY id ASC"
        return [self._row_to_watch_rule(r) for r in self._conn.execute(query).fetchall()]

    def toggle_watch_rule(self, rule_id: int) -> bool | None:
        return self._toggle_rule("watch_rules", rule_id)

    def delete_watch_rule(self, rule_id: int) -> bool:
        return self._delete_rule("watch_rules", rule_id)

    @staticmethod
    def _row_to_watch_rule(row: sqlite3.Row) -> WatchRule:
        return WatchRule(
            id=row["id"],
            pattern=row["pattern"],
            is_regex=bool(row["is_regex"]),
            chat_id=row["chat_id"],
            chat_title=row["chat_title"],
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
        )

    # -- Archive rules & archived messages ------------------------------------

    def upsert_archive_rule(
        self,
        source_chat_id: int,
        source_title: str,
        target: str,
        target_title: str,
    ) -> ArchiveRule:
        now = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO archive_rules
                    (source_chat_id, source_title, target, target_title, enabled, created_at)
                VALUES (?, ?, ?, ?, 1, ?)
                ON CONFLICT(source_chat_id) DO UPDATE SET
                    source_title = excluded.source_title,
                    target = excluded.target,
                    target_title = excluded.target_title,
                    enabled = 1
                """,
                (source_chat_id, source_title, target, target_title, now),
            )
        row = self._conn.execute(
            "SELECT * FROM archive_rules WHERE source_chat_id = ?", (source_chat_id,)
        ).fetchone()
        return self._row_to_archive_rule(row)

    def list_archive_rules(self, *, enabled_only: bool = False) -> list[ArchiveRule]:
        query = "SELECT * FROM archive_rules"
        if enabled_only:
            query += " WHERE enabled = 1"
        query += " ORDER BY id ASC"
        return [self._row_to_archive_rule(r) for r in self._conn.execute(query).fetchall()]

    def get_archive_rule_for_chat(self, source_chat_id: int) -> ArchiveRule | None:
        row = self._conn.execute(
            "SELECT * FROM archive_rules WHERE source_chat_id = ? AND enabled = 1",
            (source_chat_id,),
        ).fetchone()
        return self._row_to_archive_rule(row) if row else None

    def toggle_archive_rule(self, rule_id: int) -> bool | None:
        return self._toggle_rule("archive_rules", rule_id)

    def delete_archive_rule(self, rule_id: int) -> bool:
        return self._delete_rule("archive_rules", rule_id)

    def save_archived_message(
        self,
        *,
        chat_id: int,
        chat_title: str,
        message_id: int,
        sender_name: str,
        text: str,
        media_type: str = "",
    ) -> bool:
        now = _utc_now_iso()
        with self._conn:
            cur = self._conn.execute(
                """
                INSERT OR IGNORE INTO archived_messages
                    (chat_id, chat_title, message_id, sender_name, text, media_type, archived_at)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (chat_id, chat_title, message_id, sender_name, text, media_type, now),
            )
        return cur.rowcount > 0

    def search_archived_messages(self, query: str, *, limit: int = 10) -> list[ArchivedMessage]:
        like = f"%{query}%"
        rows = self._conn.execute(
            """
            SELECT * FROM archived_messages
            WHERE text LIKE ? OR sender_name LIKE ? OR chat_title LIKE ?
            ORDER BY id DESC
            LIMIT ?
            """,
            (like, like, like, limit),
        ).fetchall()
        return [
            ArchivedMessage(
                id=r["id"],
                chat_id=r["chat_id"],
                chat_title=r["chat_title"],
                message_id=r["message_id"],
                sender_name=r["sender_name"],
                text=r["text"],
                media_type=r["media_type"],
                archived_at=r["archived_at"],
            )
            for r in rows
        ]

    @staticmethod
    def _row_to_archive_rule(row: sqlite3.Row) -> ArchiveRule:
        return ArchiveRule(
            id=row["id"],
            source_chat_id=row["source_chat_id"],
            source_title=row["source_title"],
            target=row["target"],
            target_title=row["target_title"],
            enabled=bool(row["enabled"]),
            created_at=row["created_at"],
        )

    # -- AI auto-reply rules --------------------------------------------------

    def get_autoreply_rule(self, scope: str) -> AutoReplyRule | None:
        row = self._conn.execute("SELECT * FROM autoreply_rules WHERE scope = ?", (scope,)).fetchone()
        return self._row_to_autoreply_rule(row) if row else None

    def set_autoreply_rule(
        self,
        scope: str,
        *,
        enabled: bool | None = None,
        system_prompt: str | None = None,
    ) -> AutoReplyRule:
        existing = self.get_autoreply_rule(scope)
        next_enabled = existing.enabled if (enabled is None and existing) else bool(enabled)
        next_prompt = (
            existing.system_prompt if (system_prompt is None and existing) else (system_prompt or "").strip()
        )
        now = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO autoreply_rules (scope, enabled, system_prompt, updated_at)
                VALUES (?, ?, ?, ?)
                ON CONFLICT(scope) DO UPDATE SET
                    enabled = excluded.enabled,
                    system_prompt = excluded.system_prompt,
                    updated_at = excluded.updated_at
                """,
                (scope, int(next_enabled), next_prompt, now),
            )
        return self.get_autoreply_rule(scope)  # type: ignore[return-value]

    def list_autoreply_rules(self) -> list[AutoReplyRule]:
        rows = self._conn.execute("SELECT * FROM autoreply_rules ORDER BY scope ASC").fetchall()
        return [self._row_to_autoreply_rule(r) for r in rows]

    @staticmethod
    def _row_to_autoreply_rule(row: sqlite3.Row) -> AutoReplyRule:
        return AutoReplyRule(
            scope=row["scope"],
            enabled=bool(row["enabled"]),
            system_prompt=row["system_prompt"],
            updated_at=row["updated_at"],
        )

    # -- Bot Settings (Log channel, etc.) -------------------------------------

    def get_log_chat(self) -> tuple[int, str] | None:
        """Return configured (chat_id, title) for operational log channel, or None."""
        id_row = self._conn.execute("SELECT value FROM bot_settings WHERE key = 'log_chat_id'").fetchone()
        if id_row is None or not str(id_row["value"]).strip():
            return None
        title_row = self._conn.execute(
            "SELECT value FROM bot_settings WHERE key = 'log_chat_title'"
        ).fetchone()
        title = str(title_row["value"]) if title_row else str(id_row["value"])
        return int(id_row["value"]), title

    def set_log_chat(self, chat_id: int, title: str) -> None:
        """Persist operational log channel ID and title."""
        now = _utc_now_iso()
        with self._conn:
            for key, value in (
                ("log_chat_id", str(chat_id)),
                ("log_chat_title", title.strip() or str(chat_id)),
            ):
                self._conn.execute(
                    """
                    INSERT INTO bot_settings (key, value, updated_at)
                    VALUES (?, ?, ?)
                    ON CONFLICT(key) DO UPDATE SET
                        value = excluded.value,
                        updated_at = excluded.updated_at
                    """,
                    (key, value, now),
                )

    def clear_log_chat(self) -> bool:
        """Clear configured log channel; returns True if one was set."""
        with self._conn:
            cur = self._conn.execute(
                "DELETE FROM bot_settings WHERE key IN ('log_chat_id', 'log_chat_title')"
            )
        return cur.rowcount > 0

    def get_log_verbose(self, default: bool = False) -> bool:
        """Return whether verbose operational telemetry is mirrored to the log channel."""
        row = self._conn.execute(
            "SELECT value FROM bot_settings WHERE key = 'log_channel_verbose'"
        ).fetchone()
        if row is None:
            return default
        return str(row["value"]).strip().lower() in {"1", "true", "yes", "on"}

    def set_log_verbose(self, enabled: bool) -> None:
        """Persist verbose log-channel mirroring setting."""
        now = _utc_now_iso()
        with self._conn:
            self._conn.execute(
                """
                INSERT INTO bot_settings (key, value, updated_at)
                VALUES ('log_channel_verbose', ?, ?)
                ON CONFLICT(key) DO UPDATE SET
                    value = excluded.value,
                    updated_at = excluded.updated_at
                """,
                ("1" if enabled else "0", now),
            )
