"""Daily/budget guardrails shared by runner, settings and observability."""
from __future__ import annotations

import datetime as dt
import time
from typing import Any


def local_day_bounds(now: float | None = None) -> tuple[float, float]:
    current = dt.datetime.fromtimestamp(float(now if now is not None else time.time()))
    start = current.replace(hour=0, minute=0, second=0, microsecond=0)
    end = start + dt.timedelta(days=1)
    return start.timestamp(), end.timestamp()


def _limit(value: Any, cast: Any) -> Any:
    if value is None:
        return None
    try:
        out = cast(value)
    except (TypeError, ValueError):
        return None
    return out if out > 0 else None


def budget_settings(source: Any) -> dict[str, Any]:
    """Read budget settings from an AgentConfig or AgentRuntimePolicy-like object."""
    action = str(getattr(source, "budget_action", "warn") or "warn").strip().lower()
    if action not in {"warn", "block"}:
        action = "warn"
    try:
        warn_ratio = float(getattr(source, "budget_warn_ratio", 0.8) or 0.8)
    except (TypeError, ValueError):
        warn_ratio = 0.8
    warn_ratio = min(1.0, max(0.1, warn_ratio))
    return {
        "max_total_tokens": _limit(getattr(source, "max_total_tokens", None), int),
        "max_cost_usd": _limit(getattr(source, "max_cost_usd", None), float),
        "daily_cost_usd": _limit(getattr(source, "daily_cost_usd", None), float),
        "daily_token_limit": _limit(getattr(source, "daily_token_limit", None), int),
        "budget_action": action,
        "budget_warn_ratio": warn_ratio,
    }


def _tracker(tracker: Any | None) -> Any | None:
    if tracker is not None:
        return tracker
    try:
        from entelechy.core.cost_tracker import get_cost_tracker

        return get_cost_tracker()
    except Exception:  # noqa: BLE001
        return None


def budget_status(
    source: Any,
    *,
    token_meter: Any | None = None,
    tracker: Any | None = None,
    now: float | None = None,
) -> dict[str, Any]:
    """Return structured budget status: ok | warn | block."""
    settings = budget_settings(source)
    start, end = local_day_bounds(now)
    today = {
        "calls": 0, "cost_usd": 0.0, "tokens": 0,
        "cache_hit_tokens": 0, "cache_miss_tokens": 0, "cache_hit_rate": 0.0,
    }
    tr = _tracker(tracker)
    if tr is not None:
        try:
            summary = tr.summary(since=start, until=end)
            today = {
                "calls": int(summary.total_calls),
                "cost_usd": round(float(summary.total_cost_usd), 6),
                "tokens": int(summary.total_tokens),
                "cache_hit_tokens": int(getattr(summary, "cache_hit_tokens", 0) or 0),
                "cache_miss_tokens": int(getattr(summary, "cache_miss_tokens", 0) or 0),
                "cache_hit_rate": float(getattr(summary, "cache_hit_rate", 0.0) or 0.0),
            }
        except Exception:  # noqa: BLE001
            pass

    reasons: list[str] = []
    status = "ok"
    cost_limit = settings["daily_cost_usd"]
    token_limit = settings["daily_token_limit"]
    cost_ratio = (today["cost_usd"] / cost_limit) if cost_limit else 0.0
    token_ratio = (today["tokens"] / token_limit) if token_limit else 0.0
    if token_meter is not None:
        try:
            err = token_meter.budget_error(
                max_total_tokens=settings["max_total_tokens"],
                max_cost_usd=settings["max_cost_usd"],
            )
            if err:
                status = "block"
                reasons.append(str(err[1]))
        except Exception:  # noqa: BLE001
            pass
    daily_exceeded = (
        (cost_limit is not None and today["cost_usd"] >= cost_limit)
        or (token_limit is not None and today["tokens"] >= token_limit)
    )
    if daily_exceeded:
        if cost_limit is not None and today["cost_usd"] >= cost_limit:
            reasons.append("daily_cost_usd")
        if token_limit is not None and today["tokens"] >= token_limit:
            reasons.append("daily_token_limit")
        status = "block" if settings["budget_action"] == "block" else "warn"
    elif (
        (cost_limit is not None and cost_ratio >= settings["budget_warn_ratio"])
        or (token_limit is not None and token_ratio >= settings["budget_warn_ratio"])
    ):
        if status != "block":
            status = "warn"
        reasons.append("near_daily_limit")
    return {
        "status": status,
        "reasons": reasons,
        "today": today,
        "limits": {
            "max_total_tokens": settings["max_total_tokens"],
            "max_cost_usd": settings["max_cost_usd"],
            "daily_cost_usd": cost_limit,
            "daily_token_limit": token_limit,
            "budget_action": settings["budget_action"],
            "budget_warn_ratio": settings["budget_warn_ratio"],
        },
        "ratios": {
            "daily_cost": round(cost_ratio, 4) if cost_limit else 0.0,
            "daily_tokens": round(token_ratio, 4) if token_limit else 0.0,
        },
    }


def check_run_budget(
    policy: Any,
    token_meter: Any,
    *,
    tracker: Any | None = None,
    now: float | None = None,
) -> tuple[str, str] | None:
    """Per-run guard: check run limits first, then daily hard limits when blocking."""
    settings = budget_settings(policy)
    err = token_meter.budget_error(
        max_total_tokens=settings["max_total_tokens"],
        max_cost_usd=settings["max_cost_usd"],
    )
    if err:
        return err
    if not (settings["daily_cost_usd"] or settings["daily_token_limit"]):
        return None
    status = budget_status(policy, tracker=tracker, now=now)
    if status["status"] != "block":
        return None
    reasons = [r for r in status["reasons"] if r.startswith("daily_")]
    reason = reasons[0] if reasons else "daily_budget"
    today = status["today"]
    if reason == "daily_cost_usd":
        return (
            f"已超出每日费用预算（${today['cost_usd']:.4f} / ${settings['daily_cost_usd']:.4f}）："
            "请提高每日预算或等待次日重置",
            reason,
        )
    return (
        f"已超出每日 Token 预算（{today['tokens']} / {settings['daily_token_limit']}）："
        "请提高每日预算或等待次日重置",
        reason,
    )
