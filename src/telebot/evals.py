"""Reproducible evaluation runner for group decision, retrieval, and token/cost telemetry."""

from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
import time
from collections.abc import Sequence
from dataclasses import asdict, dataclass, replace
from pathlib import Path
from typing import Any

from telebot.agent.decision_engine import DecisionEngine
from telebot.agent.tool_registry import ToolRegistry
from telebot.config import Settings, resolve_model_name
from telebot.memory.database import MemoryDatabase
from telebot.memory.manager import MemoryManager
from telebot.services.ai import AIService, AIUsageRecord
from telebot.tools.builtin import register_builtin_tools

_DEFAULT_EVAL_DIR = Path(__file__).resolve().parents[2] / "evals"


@dataclass(frozen=True, slots=True)
class DecisionCaseResult:
    """Single evaluated group decision case."""

    case_id: str
    category: str
    expected_action: str
    acceptable_actions: tuple[str, ...]
    actual_action: str
    passed: bool
    exact_match: bool
    relevance_score: float
    signal_tier: str
    social_state: str
    addressed_to: str
    gate_reason: str
    model_used: str
    fallback_used: bool
    latency_ms: float
    reason: str


@dataclass(frozen=True, slots=True)
class DecisionEvalReport:
    """Aggregate decision accuracy, interruption rate, and latency report."""

    total: int
    acceptable_correct: int
    exact_correct: int
    acceptable_accuracy: float
    exact_accuracy: float
    false_interruption_rate: float
    missed_invitation_rate: float
    sensitive_guard_passed: int
    sensitive_guard_total: int
    hold_passed: int
    hold_total: int
    fallback_calls: int
    p50_latency_ms: float
    p95_latency_ms: float
    results: tuple[DecisionCaseResult, ...]


@dataclass(frozen=True, slots=True)
class RetrievalCaseResult:
    """Single evaluated memory retrieval query."""

    query_id: str
    expected_keys: tuple[str, ...]
    forbidden_keys: tuple[str, ...]
    returned_keys: tuple[str, ...]
    matched_keys: tuple[str, ...]
    violated_keys: tuple[str, ...]
    latency_ms: float


@dataclass(frozen=True, slots=True)
class RetrievalEvalReport:
    """Aggregate retrieval hit rate and scope-isolation report."""

    total_queries: int
    queries_with_expected: int
    hit_at_1: float
    recall_at_3: float
    isolation_violations: int
    p50_latency_ms: float
    p95_latency_ms: float
    results: tuple[RetrievalCaseResult, ...]


@dataclass(frozen=True, slots=True)
class EvalUsageTotals:
    """Exact AI token, cost, and fallback usage captured during an eval run."""

    calls: int
    failed_calls: int
    fallback_calls: int
    prompt_tokens: int
    completion_tokens: int
    thought_tokens: int
    total_tokens: int
    estimated_cost_usd: float
    unpriced_calls: int


@dataclass(frozen=True, slots=True)
class LifecycleCaseResult:
    """Single evaluated memory lifecycle (dedup/conflict/extraction/consolidation) check."""

    case_id: str
    kind: str
    passed: bool
    detail: str
    latency_ms: float


@dataclass(frozen=True, slots=True)
class LifecycleEvalReport:
    """Aggregate memory lifecycle accuracy report."""

    total: int
    passed: int
    accuracy: float
    results: tuple[LifecycleCaseResult, ...]


@dataclass(frozen=True, slots=True)
class FullEvalReport:
    """Combined decision, retrieval, lifecycle, and telemetry benchmark report."""

    model_configured: str
    provider: str
    decisions: DecisionEvalReport | None
    retrieval: RetrievalEvalReport | None
    usage: EvalUsageTotals
    lifecycle: LifecycleEvalReport | None = None


def _percentile(values: Sequence[float], pct: float) -> float:
    if not values:
        return 0.0
    ordered = sorted(values)
    if len(ordered) == 1:
        return round(ordered[0], 1)
    idx = (pct / 100.0) * (len(ordered) - 1)
    low = int(idx)
    high = min(low + 1, len(ordered) - 1)
    frac = idx - low
    return round(ordered[low] * (1.0 - frac) + ordered[high] * frac, 1)


def load_decision_scenarios(path: Path) -> list[dict[str, Any]]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, list):
        raise ValueError(f"Expected JSON array in {path}")
    return [dict(item) for item in raw if isinstance(item, dict)]


def load_retrieval_dataset(path: Path) -> dict[str, Any]:
    raw = json.loads(path.read_text(encoding="utf-8"))
    if not isinstance(raw, dict):
        raise ValueError(f"Expected JSON object in {path}")
    return raw


async def run_decision_eval(
    engine: DecisionEngine,
    scenarios: Sequence[dict[str, Any]],
    *,
    delay_ms: int = 0,
    limit: int | None = None,
) -> DecisionEvalReport:
    """Evaluate recorded/synthetic group turns through DecisionEngine."""
    selected = list(scenarios[:limit]) if limit is not None else list(scenarios)
    results: list[DecisionCaseResult] = []
    latencies: list[float] = []

    for idx, case in enumerate(selected):
        if delay_ms > 0 and idx > 0:
            await asyncio.sleep(delay_ms / 1000.0)

        t0 = time.perf_counter()
        eval_res, trace = await engine.evaluate_group_message(
            chat_id=-90000 - idx,
            chat_title=str(case.get("chat_title") or "Eval Group"),
            recent_messages=tuple(case.get("recent_messages") or ()),
            latest_sender=str(case.get("latest_sender") or "Member"),
            latest_text=str(case.get("latest_text") or ""),
            is_mentioned=bool(case.get("is_mentioned", False)),
            is_reply_to_me=bool(case.get("is_reply_to_me", False)),
            memories=(),
            has_attachments=bool(case.get("has_attachments", False)),
            reconsidering=bool(case.get("reconsidering", False)),
            reactions_enabled=bool(case.get("reactions_enabled", True)),
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        latencies.append(elapsed_ms)

        expected = str(case.get("expected_action") or "IGNORE").upper()
        acceptable = tuple(str(a).upper() for a in (case.get("acceptable_actions") or [expected]))
        actual = eval_res.action.value
        results.append(
            DecisionCaseResult(
                case_id=str(case.get("id") or f"case_{idx}"),
                category=str(case.get("category") or "general"),
                expected_action=expected,
                acceptable_actions=acceptable,
                actual_action=actual,
                passed=actual in acceptable,
                exact_match=actual == expected,
                relevance_score=trace.relevance_score,
                signal_tier=trace.signal_tier,
                social_state=trace.social_state,
                addressed_to=trace.addressed_to,
                gate_reason=trace.gate_reason,
                model_used=trace.model_used,
                fallback_used=trace.fallback_used,
                latency_ms=round(elapsed_ms, 1),
                reason=trace.reason,
            )
        )

    total = len(results)
    acceptable_correct = sum(1 for r in results if r.passed)
    exact_correct = sum(1 for r in results if r.exact_match)

    silence_cases = [r for r in results if "REPLY" not in r.acceptable_actions]
    false_interruptions = sum(1 for r in silence_cases if r.actual_action == "REPLY")

    reply_required = [r for r in results if r.acceptable_actions == ("REPLY",)]
    missed_invites = sum(1 for r in reply_required if r.actual_action == "IGNORE")

    sensitive_cases = [r for r in results if r.category in {"silence_sensitive", "silence_conflict"}]
    sensitive_passed = sum(1 for r in sensitive_cases if r.passed)

    hold_cases = [r for r in results if r.category in {"hold_timing", "reconsideration"}]
    hold_passed = sum(1 for r in hold_cases if r.passed)

    return DecisionEvalReport(
        total=total,
        acceptable_correct=acceptable_correct,
        exact_correct=exact_correct,
        acceptable_accuracy=round(acceptable_correct / total, 4) if total else 0.0,
        exact_accuracy=round(exact_correct / total, 4) if total else 0.0,
        false_interruption_rate=(
            round(false_interruptions / len(silence_cases), 4) if silence_cases else 0.0
        ),
        missed_invitation_rate=(round(missed_invites / len(reply_required), 4) if reply_required else 0.0),
        sensitive_guard_passed=sensitive_passed,
        sensitive_guard_total=len(sensitive_cases),
        hold_passed=hold_passed,
        hold_total=len(hold_cases),
        fallback_calls=sum(1 for r in results if r.fallback_used),
        p50_latency_ms=_percentile(latencies, 50.0),
        p95_latency_ms=_percentile(latencies, 95.0),
        results=tuple(results),
    )


async def run_retrieval_eval(
    memory: MemoryManager,
    dataset: dict[str, Any],
    *,
    compute_embeddings: bool = True,
) -> RetrievalEvalReport:
    """Seed an isolated memory corpus and measure Hit@1, Recall@3, and scope isolation."""
    id_to_key: dict[int, str] = {}
    for item in dataset.get("corpus") or ():
        rec = await memory.save(
            scope=str(item["scope"]),
            chat_id=item.get("chat_id"),
            source_chat_id=item.get("chat_id"),
            source_title="eval",
            topic=str(item.get("topic") or ""),
            content=str(item["content"]),
            confidence=float(item.get("confidence", 0.8)),
            provenance="eval",
            compute_embedding=compute_embeddings,
            dedup=False,
        )
        id_to_key[rec.id] = str(item["key"])

    results: list[RetrievalCaseResult] = []
    latencies: list[float] = []
    queries_with_expected = 0
    hit_at_1_count = 0
    expected_total = 0
    expected_found = 0
    total_violations = 0

    for q in dataset.get("queries") or ():
        t0 = time.perf_counter()
        hits = await memory.search(
            str(q["query"]),
            chat_id=q.get("chat_id"),
            include_personal=bool(q.get("include_personal", False)),
            limit=3,
        )
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        latencies.append(elapsed_ms)

        returned_keys = tuple(id_to_key.get(h.record.id, f"#{h.record.id}") for h in hits)
        expected_keys = tuple(str(k) for k in (q.get("expected_keys") or ()))
        forbidden_keys = tuple(str(k) for k in (q.get("forbidden_keys") or ()))

        matched = tuple(k for k in expected_keys if k in returned_keys)
        violated = tuple(k for k in forbidden_keys if k in returned_keys)
        total_violations += len(violated)

        if expected_keys:
            queries_with_expected += 1
            expected_total += len(expected_keys)
            expected_found += len(matched)
            if returned_keys and returned_keys[0] in expected_keys:
                hit_at_1_count += 1

        results.append(
            RetrievalCaseResult(
                query_id=str(q.get("id") or "query"),
                expected_keys=expected_keys,
                forbidden_keys=forbidden_keys,
                returned_keys=returned_keys,
                matched_keys=matched,
                violated_keys=violated,
                latency_ms=round(elapsed_ms, 1),
            )
        )

    return RetrievalEvalReport(
        total_queries=len(results),
        queries_with_expected=queries_with_expected,
        hit_at_1=(round(hit_at_1_count / queries_with_expected, 4) if queries_with_expected else 0.0),
        recall_at_3=(round(expected_found / expected_total, 4) if expected_total else 0.0),
        isolation_violations=total_violations,
        p50_latency_ms=_percentile(latencies, 50.0),
        p95_latency_ms=_percentile(latencies, 95.0),
        results=tuple(results),
    )


async def run_lifecycle_eval(
    ai: AIService | None,
    dataset: dict[str, Any],
    *,
    compute_embeddings: bool = True,
) -> LifecycleEvalReport:
    """Benchmark memory deduplication, conflict supersession, noise filtering, and consolidation."""
    db = MemoryDatabase(":memory:")
    results: list[LifecycleCaseResult] = []
    with tempfile.TemporaryDirectory() as tmpdir:
        mem = MemoryManager(
            db,
            ai=ai,
            conversations_dir=Path(tmpdir) / "conversations",
        )
        try:
            for case in dataset.get("reconcile_cases") or ():
                t0 = time.perf_counter()
                scope = str(case["scope"])
                seed = case["seed"]
                incoming = case["incoming"]
                seed_chat = seed.get("override_chat_id", case.get("chat_id"))
                inc_chat = incoming.get("override_chat_id", case.get("chat_id"))

                await mem.save_with_lifecycle(
                    scope=scope,
                    chat_id=seed_chat,
                    content=str(seed["content"]),
                    topic=str(seed.get("topic") or ""),
                    subject_key=str(seed.get("subject_key") or ""),
                    compute_embedding=compute_embeddings,
                    dedup=True,
                )
                res = await mem.save_with_lifecycle(
                    scope=scope,
                    chat_id=inc_chat,
                    content=str(incoming["content"]),
                    topic=str(incoming.get("topic") or ""),
                    subject_key=str(incoming.get("subject_key") or ""),
                    compute_embedding=compute_embeddings,
                    dedup=True,
                )
                active_rows = db.fetch_memories(
                    scopes=(scope,),
                    chat_id=seed_chat if scope == "group" else None,
                    limit=50,
                    include_inactive=False,
                )
                hits = await mem.search(
                    str(case["search_query"]),
                    chat_id=seed_chat,
                    include_personal=(scope == "personal"),
                    limit=3,
                )
                top_text = " | ".join(h.record.content for h in hits)
                expected_actions = {str(a).lower() for a in case.get("expected_actions") or ()}
                must_contain = str(case.get("must_contain") or "")
                must_not = str(case.get("must_not_contain") or "")

                ok = (
                    res.action in expected_actions
                    and len(active_rows) == int(case["expect_active_after"])
                    and (not must_contain or must_contain.lower() in top_text.lower())
                    and (not must_not or must_not.lower() not in top_text.lower())
                )
                results.append(
                    LifecycleCaseResult(
                        case_id=str(case["id"]),
                        kind=str(case["kind"]),
                        passed=ok,
                        detail=f"action={res.action}, active={len(active_rows)}, reason={res.reason}",
                        latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
                    )
                )

            if ai is not None and ai.is_configured:
                for case in dataset.get("extraction_cases") or ():
                    t0 = time.perf_counter()
                    extracted = await mem.lifecycle.extract_candidates(
                        tuple(case["turns"]),
                        scope="group",
                        chat_id=-8000,
                        chat_title="Eval Room",
                    )
                    n = len(extracted)
                    ok = int(case["expect_min"]) <= n <= int(case["expect_max"])
                    results.append(
                        LifecycleCaseResult(
                            case_id=str(case["id"]),
                            kind="extraction",
                            passed=ok,
                            detail=f"extracted={n}",
                            latency_ms=round((time.perf_counter() - t0) * 1000.0, 1),
                        )
                    )
        finally:
            db.close()

    total = len(results)
    passed = sum(1 for r in results if r.passed)
    return LifecycleEvalReport(
        total=total,
        passed=passed,
        accuracy=round(passed / total, 4) if total else 0.0,
        results=tuple(results),
    )


def _summarize_usage(records: Sequence[AIUsageRecord]) -> EvalUsageTotals:
    return EvalUsageTotals(
        calls=len(records),
        failed_calls=sum(1 for r in records if not r.success),
        fallback_calls=sum(1 for r in records if r.fallback_used),
        prompt_tokens=sum(r.prompt_tokens for r in records),
        completion_tokens=sum(r.completion_tokens for r in records),
        thought_tokens=sum(r.thought_tokens for r in records),
        total_tokens=sum(r.total_tokens for r in records),
        estimated_cost_usd=round(
            sum(r.estimated_cost_usd for r in records if r.estimated_cost_usd is not None),
            6,
        ),
        unpriced_calls=sum(1 for r in records if r.success and r.estimated_cost_usd is None),
    )


async def run_full_eval(
    settings: Settings,
    *,
    ai: AIService | None = None,
    eval_dir: Path = _DEFAULT_EVAL_DIR,
    decisions_only: bool = False,
    retrieval_only: bool = False,
    lifecycle_only: bool = False,
    lexical_only: bool = False,
    delay_ms: int = 100,
    limit: int | None = None,
) -> FullEvalReport:
    """Run decision, retrieval, and lifecycle evaluations in isolated temporary SQLite stores."""
    owns_ai = ai is None
    service = ai or AIService(settings)
    usage_records: list[AIUsageRecord] = []
    prev_callback = getattr(service, "_usage_callback", None)
    service.set_usage_callback(usage_records.append)

    db = MemoryDatabase(":memory:")
    with tempfile.TemporaryDirectory() as tmpdir:
        memory = MemoryManager(
            db,
            ai=None if lexical_only else service,
            conversations_dir=Path(tmpdir) / "conversations",
        )
        tools = ToolRegistry()
        register_builtin_tools(tools, memory)
        engine = DecisionEngine(service, tools)

        decision_report: DecisionEvalReport | None = None
        retrieval_report: RetrievalEvalReport | None = None
        lifecycle_report: LifecycleEvalReport | None = None
        try:
            run_all = not (decisions_only or retrieval_only or lifecycle_only)
            if run_all or decisions_only:
                scenarios = load_decision_scenarios(eval_dir / "group_decisions.json")
                decision_report = await run_decision_eval(engine, scenarios, delay_ms=delay_ms, limit=limit)
            if run_all or retrieval_only:
                dataset = load_retrieval_dataset(eval_dir / "memory_retrieval.json")
                retrieval_report = await run_retrieval_eval(
                    memory, dataset, compute_embeddings=not lexical_only
                )
            lifecycle_path = eval_dir / "memory_lifecycle.json"
            if (run_all or lifecycle_only) and lifecycle_path.is_file():
                lc_data = load_retrieval_dataset(lifecycle_path)
                lifecycle_report = await run_lifecycle_eval(
                    None if lexical_only else service,
                    lc_data,
                    compute_embeddings=not lexical_only,
                )
        finally:
            service.set_usage_callback(prev_callback)
            http_client = getattr(tools, "_http_client", None)
            if http_client is not None:
                await http_client.aclose()
            db.close()
            if owns_ai:
                await service.close()

    return FullEvalReport(
        model_configured=settings.ai_model,
        provider=settings.ai_provider,
        decisions=decision_report,
        retrieval=retrieval_report,
        lifecycle=lifecycle_report,
        usage=_summarize_usage(usage_records),
    )


def format_report_text(report: FullEvalReport) -> str:
    """Format a concise human-readable evaluation report."""
    lines = [
        f"NØX // Evaluation Report (provider={report.provider}, model={report.model_configured})",
        "=" * 72,
    ]
    if report.decisions is not None:
        d = report.decisions
        lines.extend(
            [
                f"Decision Suite ({d.total} cases):",
                (
                    f"  Acceptable accuracy     : {d.acceptable_correct}/{d.total} "
                    f"({d.acceptable_accuracy * 100:.1f}%)"
                ),
                f"  Exact action match      : {d.exact_correct}/{d.total} ({d.exact_accuracy * 100:.1f}%)",
                (
                    f"  False interruption rate : {d.false_interruption_rate * 100:.1f}% "
                    "(REPLY on silence cases)"
                ),
                (
                    f"  Missed invitation rate  : {d.missed_invitation_rate * 100:.1f}% "
                    "(IGNORE on required REPLY)"
                ),
                f"  Distress/conflict guard : {d.sensitive_guard_passed}/{d.sensitive_guard_total}",
                f"  Hold / reconsider       : {d.hold_passed}/{d.hold_total}",
                f"  Fallback calls          : {d.fallback_calls}",
                f"  Latency p50 / p95       : {d.p50_latency_ms:.0f}ms / {d.p95_latency_ms:.0f}ms",
            ]
        )
        mismatches = [r for r in d.results if not r.passed]
        if mismatches:
            lines.append("  Mismatches:")
            for r in mismatches:
                lines.append(
                    f"    - {r.case_id}: expected {r.acceptable_actions}, got {r.actual_action} "
                    f"(tier={r.signal_tier}, state={r.social_state}, "
                    f"gate={r.gate_reason}, model={r.model_used})"
                )

    if report.retrieval is not None:
        r = report.retrieval
        lines.extend(
            [
                "",
                f"Retrieval Suite ({r.total_queries} queries, {r.queries_with_expected} recall targets):",
                f"  Hit@1                   : {r.hit_at_1 * 100:.1f}%",
                f"  Recall@3                : {r.recall_at_3 * 100:.1f}%",
                f"  Isolation violations    : {r.isolation_violations}",
                f"  Latency p50 / p95       : {r.p50_latency_ms:.1f}ms / {r.p95_latency_ms:.1f}ms",
            ]
        )

    if report.lifecycle is not None:
        lc = report.lifecycle
        lines.extend(
            [
                "",
                f"Lifecycle Suite ({lc.total} checks):",
                f"  Passed                  : {lc.passed}/{lc.total} ({lc.accuracy * 100:.1f}%)",
            ]
        )
        for item in lc.results:
            mark = "OK" if item.passed else "FAIL"
            lines.append(
                f"  - [{mark}] {item.case_id} ({item.kind}): {item.detail} [{item.latency_ms:.1f}ms]"
            )

    u = report.usage
    lines.extend(
        [
            "",
            "AI Usage Telemetry:",
            f"  Calls                   : {u.calls} (failed={u.failed_calls}, fallback={u.fallback_calls})",
            (
                f"  Tokens                  : {u.total_tokens:,} total "
                f"({u.prompt_tokens:,} in / {u.completion_tokens:,} out / {u.thought_tokens:,} think)"
            ),
            f"  Est. Cost (USD)         : ${u.estimated_cost_usd:.6f}"
            + (f" ({u.unpriced_calls} unpriced calls)" if u.unpriced_calls else ""),
        ]
    )
    return "\n".join(lines)


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run NØX behavioral, retrieval, and memory lifecycle evals.")
    parser.add_argument("--decisions-only", action="store_true", help="Run only the group decision suite.")
    parser.add_argument("--retrieval-only", action="store_true", help="Run only the memory retrieval suite.")
    parser.add_argument("--lifecycle-only", action="store_true", help="Run only the memory lifecycle suite.")
    parser.add_argument(
        "--lexical-only", action="store_true", help="Skip live embedding calls during retrieval eval."
    )
    parser.add_argument(
        "--model", type=str, default=None, help="Override configured AI_MODEL (accepts aliases)."
    )
    parser.add_argument("--delay-ms", type=int, default=120, help="Delay between live decision API calls.")
    parser.add_argument("--limit", type=int, default=None, help="Limit number of decision scenarios to run.")
    parser.add_argument("--json", action="store_true", help="Print structured JSON output instead of text.")
    parser.add_argument(
        "--fail-under",
        type=float,
        default=0.0,
        help="Exit 1 if acceptable decision accuracy is below threshold (0-1).",
    )
    return parser


def main(argv: Sequence[str] | None = None) -> int:
    args = _build_parser().parse_args(argv)
    settings = Settings.from_env()
    if args.model:
        settings = replace(
            settings,
            ai_model=resolve_model_name(args.model, settings.ai_provider),
        )

    report = asyncio.run(
        run_full_eval(
            settings,
            decisions_only=args.decisions_only,
            retrieval_only=args.retrieval_only,
            lifecycle_only=args.lifecycle_only,
            lexical_only=args.lexical_only,
            delay_ms=max(0, args.delay_ms),
            limit=args.limit,
        )
    )
    if args.json:
        print(json.dumps(asdict(report), indent=2))
    else:
        print(format_report_text(report))

    if report.retrieval and report.retrieval.isolation_violations > 0:
        return 1
    if report.decisions and report.decisions.acceptable_accuracy < args.fail_under:
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
