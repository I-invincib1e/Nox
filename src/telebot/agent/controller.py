"""Model-independent autonomy controller enforcing ON/OFF, pause, quiet hours, and rate limits."""

from __future__ import annotations

import asyncio
import hashlib
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

from telebot.config import Settings
from telebot.memory.database import AutonomyGlobalState, GroupSetting, MemoryDatabase

_DURATION_RE = re.compile(r"^\s*(\d+)\s*([smhd])\s*$", re.IGNORECASE)
_HHMM_RE = re.compile(r"^(?:[01]?\d|2[0-3]):[0-5]\d$")


def parse_duration(raw: str) -> timedelta:
    """Parse durations like '30m', '2h', '45s', '1d'."""
    match = _DURATION_RE.match(raw)
    if not match:
        raise ValueError("Duration must look like '30m', '2h', '45s', or '1d'.")
    amount = int(match.group(1))
    unit = match.group(2).lower()
    if amount <= 0:
        raise ValueError("Duration must be greater than zero.")
    multipliers = {"s": 1, "m": 60, "h": 3600, "d": 86400}
    return timedelta(seconds=amount * multipliers[unit])


def parse_hhmm(raw: str) -> tuple[int, int]:
    """Validate and parse 24-hour HH:MM time strings."""
    cleaned = raw.strip()
    if not _HHMM_RE.match(cleaned):
        raise ValueError(f"Invalid time {raw!r}; expected 24-hour HH:MM (e.g. 23:00).")
    hour_str, min_str = cleaned.split(":")
    return int(hour_str), int(min_str)


def _normalize_for_dedup(text: str) -> str:
    collapsed = re.sub(r"\s+", " ", text.strip().lower())
    return hashlib.sha256(collapsed.encode("utf-8")).hexdigest()[:16]


@dataclass(frozen=True, slots=True)
class DecisionTrace:
    """Recorded explanation of the agent's latest evaluation for /auto think."""

    chat_id: int
    chat_title: str
    should_respond: bool
    reason: str
    style: str
    relevance_score: float
    memories_used: int
    tools_used: tuple[str, ...]
    timestamp: str
    action: str = ""
    model_used: str = ""
    fallback_used: bool = False
    signal_tier: str = ""
    social_state: str = ""
    addressed_to: str = ""
    gate_reason: str = ""


@dataclass(frozen=True, slots=True)
class EligibilityResult:
    """Outcome of checking whether autonomous processing/sending is allowed."""

    allowed: bool
    reason: str


class AutonomyController:
    """Enforces autonomous permissions, rate limits, quiet hours, and immediate cancellation."""

    def __init__(self, db: MemoryDatabase, settings: Settings) -> None:
        self._db = db
        self._settings = settings
        self._epoch: int = 0
        self._group_reply_times: dict[int, deque[float]] = defaultdict(deque)
        self._global_reply_times: deque[float] = deque()
        self._last_group_reply_mono: dict[int, float] = {}
        self._recent_reply_hashes: dict[int, deque[str]] = defaultdict(lambda: deque(maxlen=20))
        self._active_tasks: dict[int, set[asyncio.Task[object]]] = defaultdict(set)
        self._last_decision: DecisionTrace | None = None

    @property
    def epoch(self) -> int:
        return self._epoch

    def update_settings(self, settings: Settings) -> None:
        self._settings = settings

    def state(self) -> AutonomyGlobalState:
        return self._db.get_global_state()

    def last_decision(self) -> DecisionTrace | None:
        return self._last_decision

    def record_decision(self, trace: DecisionTrace) -> None:
        self._last_decision = trace

    # -- Global Controls ------------------------------------------------------

    def enable(self) -> AutonomyGlobalState:
        return self._db.update_global_state(enabled=True, paused_until="")

    def cancel_pending_tasks(self) -> int:
        """Invalidate in-flight evaluations and cancel active tasks without changing persisted enabled state."""
        self._epoch += 1
        cancelled = 0
        for tasks in self._active_tasks.values():
            for task in list(tasks):
                if not task.done():
                    task.cancel()
                    cancelled += 1
        return cancelled

    def stop_immediately(self) -> int:
        """Disable autonomy immediately, invalidate pending generations, and cancel queued tasks."""
        cancelled = self.cancel_pending_tasks()
        self._db.update_global_state(enabled=False, paused_until="")
        return cancelled

    def pause(self, duration: timedelta, *, now: datetime | None = None) -> AutonomyGlobalState:
        self._epoch += 1
        base = now or datetime.now(timezone.utc)
        until = (base + duration).isoformat()
        for tasks in self._active_tasks.values():
            for task in list(tasks):
                if not task.done():
                    task.cancel()
        return self._db.update_global_state(paused_until=until)

    def resume(self) -> AutonomyGlobalState:
        return self._db.update_global_state(enabled=True, paused_until="")

    def set_hourly_limit(self, limit: int) -> AutonomyGlobalState:
        if limit < 0 or limit > 1000:
            raise ValueError("Hourly limit must be 0 (unlimited) or between 1 and 1000.")
        return self._db.update_global_state(default_hourly_limit=limit)

    def set_quiet_hours(self, start: str, end: str) -> AutonomyGlobalState:
        sh, sm = parse_hhmm(start)
        eh, em = parse_hhmm(end)
        return self._db.update_global_state(
            quiet_start=f"{sh:02d}:{sm:02d}",
            quiet_end=f"{eh:02d}:{em:02d}",
        )

    def clear_quiet_hours(self) -> AutonomyGlobalState:
        return self._db.update_global_state(quiet_start="", quiet_end="")

    def reset_all(self) -> AutonomyGlobalState:
        self.stop_immediately()
        self._group_reply_times.clear()
        self._global_reply_times.clear()
        self._last_group_reply_mono.clear()
        self._recent_reply_hashes.clear()
        self._last_decision = None
        self._db.reset_group_settings()
        return self._db.update_global_state(
            enabled=True,
            mode="active_participant",
            paused_until="",
            quiet_start="",
            quiet_end="",
            default_hourly_limit=self._settings.auto_default_hourly_limit,
            global_hourly_limit=self._settings.auto_global_hourly_limit,
        )

    # -- Group Controls -------------------------------------------------------

    def get_group(self, chat_id: int) -> GroupSetting | None:
        return self._db.get_group_setting(chat_id)

    def list_groups(self) -> list[GroupSetting]:
        return self._db.list_group_settings()

    def set_group_enabled(self, chat_id: int, title: str, enabled: bool) -> GroupSetting:
        return self._db.upsert_group_setting(chat_id, title=title, enabled=enabled)

    def set_group_muted(self, chat_id: int, title: str, muted: bool) -> GroupSetting:
        return self._db.upsert_group_setting(chat_id, title=title, muted=muted)

    # -- Task Tracking --------------------------------------------------------

    def register_task(self, chat_id: int, task: asyncio.Task[object]) -> None:
        self._active_tasks[chat_id].add(task)
        task.add_done_callback(lambda t: self._active_tasks[chat_id].discard(t))

    # -- Policy Checks --------------------------------------------------------

    def is_quiet_now(self, *, now: datetime | None = None) -> bool:
        st = self._db.get_global_state()
        if not st.quiet_start or not st.quiet_end:
            return False
        sh, sm = parse_hhmm(st.quiet_start)
        eh, em = parse_hhmm(st.quiet_end)
        current = (now or datetime.now()).time()
        cur_minutes = current.hour * 60 + current.minute
        start_minutes = sh * 60 + sm
        end_minutes = eh * 60 + em
        if start_minutes == end_minutes:
            return False
        if start_minutes < end_minutes:
            return start_minutes <= cur_minutes < end_minutes
        return cur_minutes >= start_minutes or cur_minutes < end_minutes

    def check_group_eligibility(
        self,
        chat_id: int,
        *,
        expected_epoch: int | None = None,
        now_utc: datetime | None = None,
        now_local: datetime | None = None,
        now_mono: float | None = None,
    ) -> EligibilityResult:
        """Evaluate every controller restriction outside the AI model."""
        if expected_epoch is not None and expected_epoch != self._epoch:
            return EligibilityResult(False, "Cancelled by autonomy state change.")

        st = self._db.get_global_state()
        if not st.enabled:
            return EligibilityResult(False, "Global autonomous mode is OFF.")

        if st.paused_until:
            until_dt = datetime.fromisoformat(st.paused_until)
            current_utc = now_utc or datetime.now(timezone.utc)
            if current_utc < until_dt:
                return EligibilityResult(False, f"Paused until {st.paused_until}.")
            self._db.update_global_state(paused_until="")

        if self.is_quiet_now(now=now_local):
            return EligibilityResult(False, f"Quiet hours active ({st.quiet_start}-{st.quiet_end}).")

        group = self._db.get_group_setting(chat_id)
        if group is None or not group.enabled:
            return EligibilityResult(False, "Autonomous mode is not enabled for this group.")
        if group.muted:
            return EligibilityResult(False, "Group is muted.")

        mono = time.monotonic() if now_mono is None else now_mono
        cooldown = self._settings.auto_group_cooldown_seconds
        last_sent = self._last_group_reply_mono.get(chat_id)
        if cooldown > 0 and last_sent is not None and (mono - last_sent) < cooldown:
            return EligibilityResult(False, "Group cooldown active.")

        self._prune_hour_windows(chat_id, mono)
        group_limit = group.hourly_limit if group.hourly_limit is not None else st.default_hourly_limit
        if group_limit > 0 and len(self._group_reply_times[chat_id]) >= group_limit:
            return EligibilityResult(False, f"Group hourly reply limit ({group_limit}) reached.")
        if st.global_hourly_limit > 0 and len(self._global_reply_times) >= st.global_hourly_limit:
            return EligibilityResult(
                False, f"Global hourly reply limit ({st.global_hourly_limit}) reached."
            )
        return EligibilityResult(True, "Eligible")

    def is_duplicate_reply(self, chat_id: int, text: str) -> bool:
        digest = _normalize_for_dedup(text)
        return digest in self._recent_reply_hashes[chat_id]

    def record_sent_reply(self, chat_id: int, text: str, *, now_mono: float | None = None) -> None:
        mono = time.monotonic() if now_mono is None else now_mono
        self.record_sent_reaction(chat_id, now_mono=mono)
        self._recent_reply_hashes[chat_id].append(_normalize_for_dedup(text))

    def record_sent_reaction(self, chat_id: int, *, now_mono: float | None = None) -> None:
        """Count reactions against the same shared activity budget as replies."""
        mono = time.monotonic() if now_mono is None else now_mono
        self._group_reply_times[chat_id].append(mono)
        self._global_reply_times.append(mono)
        self._last_group_reply_mono[chat_id] = mono

    def group_replies_this_hour(self, chat_id: int, *, now_mono: float | None = None) -> int:
        mono = time.monotonic() if now_mono is None else now_mono
        self._prune_hour_windows(chat_id, mono)
        return len(self._group_reply_times[chat_id])

    def _prune_hour_windows(self, chat_id: int, mono: float) -> None:
        cutoff = mono - 3600.0
        g_q = self._group_reply_times[chat_id]
        while g_q and g_q[0] < cutoff:
            g_q.popleft()
        while self._global_reply_times and self._global_reply_times[0] < cutoff:
            self._global_reply_times.popleft()

