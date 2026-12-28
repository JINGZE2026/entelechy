"""Usage pricing and progress payload helpers for NativeAgentRunner."""
from __future__ import annotations

from typing import Any


def resolve_usage_rates(
    policy: Any, response: Any, model_info: dict[str, Any], executor: Any
) -> dict[str, float | None]:
    """Explicit policy rates win; otherwise derive per-1k rates from model pricing."""
    rate_in = float(getattr(policy, "cost_per_1k_input", 0.0) or 0.0)
    rate_out = float(getattr(policy, "cost_per_1k_output", 0.0) or 0.0)
    if rate_in or rate_out:
        return {"cost_per_1k_input": rate_in, "cost_per_1k_output": rate_out}
    try:
        from entelechy.core.cost_tracker import get_pricing

        model = (
            getattr(response, "model", None)
            or model_info.get("model")
            or getattr(getattr(executor, "config", None), "llm", None)
        )
        model_name = str(getattr(model, "model", model) or "")
        if not model_name:
            return {"cost_per_1k_input": rate_in, "cost_per_1k_output": rate_out}
        pricing = get_pricing(model_name)
        prompt = float(pricing.get("prompt", 0.0) or 0.0)
        completion = float(pricing.get("completion", 0.0) or 0.0)
        cache_hit = float(pricing.get("cache_hit", prompt) or 0.0)
        cache_miss = float(pricing.get("cache_miss", prompt) or 0.0)
        return {
            "cost_per_1k_input": prompt / 1000.0,
            "cost_per_1k_output": completion / 1000.0,
            "cache_hit_per_1k": cache_hit / 1000.0 or None,
            "cache_miss_per_1k": cache_miss / 1000.0 or None,
        }
    except Exception:  # noqa: BLE001
        return {"cost_per_1k_input": rate_in, "cost_per_1k_output": rate_out}


def build_progress_payload(
    *,
    run_id: str,
    iteration: int,
    tokens: dict[str, int],
    cost_usd: float,
    elapsed_s: float,
    cache_stats: dict[str, Any],
    estimate_error: float | None,
    model_info: dict[str, Any],
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "run_id": run_id,
        "iteration": iteration,
        "input_tokens": tokens["input"],
        "output_tokens": tokens["output"],
        "total_tokens": tokens["total"],
        "cache_hit_tokens": cache_stats["hit"],
        "cache_miss_tokens": cache_stats["miss"],
        "cache_hit_rate": cache_stats["hit_rate"],
        "cost_usd": round(cost_usd, 6),
        "elapsed_s": round(elapsed_s, 1),
    }
    if estimate_error is not None:
        payload["estimate_error"] = estimate_error
    if model_info.get("model"):
        payload["model"] = model_info["model"]
    if model_info.get("fallback_from"):
        payload["fallback_from"] = model_info["fallback_from"]
    return payload


def static_budget_context(policy: Any) -> str:
    """Stable per-run budget limits shown once in the cached prefix."""
    max_tools = max(1, int(getattr(policy, "max_tool_calls", 0) or 1))
    max_iters = max(1, int(getattr(policy, "max_iterations", 0) or 1))
    explicit_cap = int(getattr(policy, "retrieval_tool_cap", 0) or 0)
    retrieval_cap = explicit_cap if explicit_cap > 0 else max(4, max_tools // 3)
    return (
        f"预算上限：工具调用 ≤{max_tools} 次，模型轮次 ≤{max_iters} 轮；"
        f"检索/取证类工具建议 ≤{retrieval_cap} 次。"
    )


def budget_alert_suffix(note: str) -> str:
    """Append budget alerts only once thresholds are crossed (rare, persisted)."""
    if "预算告急" in note or "预算过半" in note:
        return f"\n\n[运行状态] {note}"
    return ""
