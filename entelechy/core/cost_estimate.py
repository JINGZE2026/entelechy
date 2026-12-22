"""C12: 任务成本/耗时预估（基于任务类型与预算的确定性启发式）。"""
from __future__ import annotations

from typing import Any

from entelechy.core.quality_rubric import infer_task_type

# task_type -> (估算模型轮次, 估算工具调用, 估算输入 tokens, 估算输出 tokens)
_PROFILES: dict[str, tuple[int, int, int, int]] = {
    "research": (18, 40, 140_000, 18_000),
    "data": (12, 22, 60_000, 10_000),
    "paper": (20, 45, 160_000, 24_000),
    "app": (10, 18, 45_000, 9_000),
    "ppt": (8, 12, 40_000, 7_000),
    "general": (5, 8, 20_000, 4_000),
}


def estimate_run(
    task_text: str,
    *,
    task_type: str | None = None,
    max_iterations: int | None = None,
    max_tool_calls: int | None = None,
    cost_per_1k_input: float = 0.0,
    cost_per_1k_output: float = 0.0,
) -> dict[str, Any]:
    """Return a deterministic cost/time estimate for a planned task."""
    text = str(task_text or "")
    key = str(task_type or "").strip().lower()
    if key not in _PROFILES:
        key = infer_task_type(text)
    iters, tools, in_tokens, out_tokens = _PROFILES.get(key, _PROFILES["general"])
    # 长任务文本/多交付物按长度温和放大估算。
    length_factor = 1.0 + min(1.0, max(0, len(text) - 120) / 600.0)
    iters = max(1, round(iters * (0.85 + 0.15 * length_factor)))
    tools = max(0, round(tools * length_factor))
    in_tokens = round(in_tokens * length_factor)
    out_tokens = round(out_tokens * length_factor)
    if max_iterations:
        iters = min(iters, int(max_iterations))
    if max_tool_calls is not None:
        tools = min(tools, int(max_tool_calls))
    total = in_tokens + out_tokens
    cost = round(
        (in_tokens / 1000.0) * float(cost_per_1k_input or 0.0)
        + (out_tokens / 1000.0) * float(cost_per_1k_output or 0.0),
        6,
    )
    return {
        "task_type": key,
        "estimated_iterations": iters,
        "estimated_tool_calls": tools,
        "estimated_input_tokens": in_tokens,
        "estimated_output_tokens": out_tokens,
        "estimated_total_tokens": total,
        "estimated_cost_usd": cost,
        "basis": "heuristic: task_type profile × text length",
        "review_interval_tokens": max(8000, round(total / max(1, iters))),
    }
