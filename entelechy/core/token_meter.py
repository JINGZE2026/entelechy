"""Replay-friendly token and cost accounting for one runner run."""
from __future__ import annotations

from dataclasses import dataclass
from typing import Any


@dataclass
class TokenMeter:
    input_tokens: int = 0
    output_tokens: int = 0
    total_tokens: int = 0
    cost_usd: float = 0.0
    estimate_error: float | None = None

    @property
    def tokens(self) -> dict[str, int]:
        return {
            "input": self.input_tokens,
            "output": self.output_tokens,
            "total": self.total_tokens,
        }

    def record_usage(
        self,
        usage: Any,
        *,
        input_estimate: int | None = None,
        cost_per_1k_input: float = 0.0,
        cost_per_1k_output: float = 0.0,
    ) -> dict[str, int] | None:
        if not isinstance(usage, dict) or not usage:
            return None
        input_tokens = int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0)
        output_tokens = int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0)
        total = int(usage.get("total_tokens", input_tokens + output_tokens) or 0)
        if total < input_tokens + output_tokens:
            total = input_tokens + output_tokens
        if input_estimate and input_tokens > 0:
            self.estimate_error = round(input_tokens / input_estimate, 3)
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.total_tokens += total
        rate_in = float(cost_per_1k_input or 0.0)
        rate_out = float(cost_per_1k_output or 0.0)
        if rate_in or rate_out:
            self.cost_usd += (
                (input_tokens / 1000.0) * rate_in
                + (output_tokens / 1000.0) * rate_out
            )
        return self.tokens

    def budget_error(
        self, *, max_total_tokens: int | None, max_cost_usd: float | None
    ) -> tuple[str, str] | None:
        if max_total_tokens and self.total_tokens >= int(max_total_tokens):
            return (
                f"budget_exceeded: token 预算耗尽（{self.total_tokens}/{max_total_tokens} tokens）",
                "max_total_tokens",
            )
        if max_cost_usd and self.cost_usd >= float(max_cost_usd):
            return (
                f"budget_exceeded: 费用预算耗尽（${self.cost_usd:.4f}/${float(max_cost_usd):.4f}）",
                "max_cost_usd",
            )
        return None
