"""Aggregated observability dashboard data for the desktop workbench."""
from __future__ import annotations

import time
from typing import Any

from entelechy.core.budget_guard import budget_status, local_day_bounds


def _summary_dict(summary: Any) -> dict[str, Any]:
    return {
        "calls": int(getattr(summary, "total_calls", 0) or 0),
        "prompt_tokens": int(getattr(summary, "total_prompt_tokens", 0) or 0),
        "completion_tokens": int(getattr(summary, "total_completion_tokens", 0) or 0),
        "total_tokens": int(getattr(summary, "total_tokens", 0) or 0),
        "cost_usd": round(float(getattr(summary, "total_cost_usd", 0.0) or 0.0), 6),
        "cache_hit_tokens": int(getattr(summary, "cache_hit_tokens", 0) or 0),
        "cache_miss_tokens": int(getattr(summary, "cache_miss_tokens", 0) or 0),
        "cache_hit_rate": float(getattr(summary, "cache_hit_rate", 0.0) or 0.0),
        "by_model": dict(getattr(summary, "by_model", {}) or {}),
        "by_session": dict(getattr(summary, "by_session", {}) or {}),
    }


def _run_progress(store: Any, run_id: str) -> dict[str, Any]:
    try:
        events = store.get_events(run_id, limit=5000)
    except Exception:  # noqa: BLE001
        return {}
    for event in reversed(events):
        if event.get("type") == "run.progress":
            payload = event.get("payload")
            return payload if isinstance(payload, dict) else {}
    return {}


def build_observability_summary(
    store: Any,
    tracker: Any,
    config: Any,
    *,
    session_id: str | None = None,
    now: float | None = None,
    recent_limit: int = 8,
) -> dict[str, Any]:
    """Build cost/cache/budget/run aggregates for /observability/summary."""
    current = float(now if now is not None else time.time())
    day_start, day_end = local_day_bounds(current)
    overall = _summary_dict(tracker.summary(session_id=session_id))
    today = _summary_dict(tracker.summary(since=day_start, until=day_end, session_id=session_id))
    budget = budget_status(config, tracker=tracker, now=current)
    budget["today"] = today

    runs: list[dict[str, Any]] = []
    status_counts: dict[str, int] = {}
    try:
        all_runs = store.list_runs(session_id=session_id, limit=100)
    except Exception:  # noqa: BLE001
        all_runs = []
    for run in all_runs:
        status = str(run.get("status") or "unknown")
        status_counts[status] = status_counts.get(status, 0) + 1
    for run in all_runs[: max(1, int(recent_limit))]:
        spec = run.get("spec") if isinstance(run.get("spec"), dict) else {}
        progress = _run_progress(store, str(run.get("run_id") or ""))
        runs.append({
            "run_id": run.get("run_id"),
            "session_id": run.get("session_id"),
            "status": run.get("status"),
            "task": str(spec.get("task") or "")[:160],
            "created_at": run.get("created_at"),
            "updated_at": run.get("updated_at"),
            "total_tokens": int(progress.get("total_tokens") or 0),
            "cost_usd": float(progress.get("cost_usd") or 0.0),
            "cache_hit_rate": float(progress.get("cache_hit_rate") or 0.0),
            "iterations": int(progress.get("iteration") or 0),
        })

    scorecards = {"count": 0, "latest": None}
    try:
        from entelechy.core.trace_inspector import load_scorecards

        loaded = load_scorecards()
        cards = loaded.get("cards") if isinstance(loaded, dict) else []
        scorecards["count"] = len(cards or [])
        if cards:
            latest = cards[0]
            scorecards["latest"] = {
                "label": latest.get("label"),
                "overall_score": latest.get("overall_score"),
                "model": latest.get("model"),
                "finished_at": latest.get("finished_at"),
            }
    except Exception:  # noqa: BLE001
        pass

    return {
        "generated_at": current,
        "window": {"day_start": day_start, "day_end": day_end},
        "cost": {"total": overall, "today": today, "by_model": overall["by_model"], "by_session": overall["by_session"]},
        "budget": budget,
        "runs": {
            "total": len(all_runs),
            "by_status": status_counts,
            "recent": runs,
        },
        "scorecards": scorecards,
    }
