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
    cache_hit_tokens: int = 0
    cache_miss_tokens: int = 0

    @property
    def tokens(self) -> dict[str, int]:
        return {
            "input": self.input_tokens,
            "output": self.output_tokens,
            "total": self.total_tokens,
        }

    @property
    def cache_stats(self) -> dict[str, Any]:
        denom = self.cache_hit_tokens + self.cache_miss_tokens
        return {
            "hit": self.cache_hit_tokens,
            "miss": self.cache_miss_tokens,
            "hit_rate": round(self.cache_hit_tokens / denom, 4) if denom else 0.0,
        }

    def record_usage(
        self,
        usage: Any,
        *,
        input_estimate: int | None = None,
        cost_per_1k_input: float = 0.0,
        cost_per_1k_output: float = 0.0,
        cache_hit_per_1k: float | None = None,
        cache_miss_per_1k: float | None = None,
    ) -> dict[str, int] | None:
        if not isinstance(usage, dict) or not usage:
            return None
        input_tokens = int(usage.get("input_tokens", usage.get("prompt_tokens", 0)) or 0)
        output_tokens = int(usage.get("output_tokens", usage.get("completion_tokens", 0)) or 0)
        total = int(usage.get("total_tokens", input_tokens + output_tokens) or 0)
        if total < input_tokens + output_tokens:
            total = input_tokens + output_tokens
        cache_hit = int(
            usage.get("prompt_cache_hit_tokens", usage.get("cache_hit_tokens", 0)) or 0
        )
        cache_miss = int(
            usage.get("prompt_cache_miss_tokens", usage.get("cache_miss_tokens", 0)) or 0
        )
        if not cache_hit and not cache_miss:
            details = usage.get("prompt_tokens_details")
            if isinstance(details, dict):
                cached = int(details.get("cached_tokens", 0) or 0)
                if cached:
                    cache_hit = min(cached, input_tokens)
                    cache_miss = max(0, input_tokens - cache_hit)
        if cache_hit or cache_miss:
            if not cache_miss and cache_hit < input_tokens:
                cache_miss = input_tokens - cache_hit
            elif not cache_hit and cache_miss:
                cache_hit = max(0, input_tokens - cache_miss)
            self.cache_hit_tokens += cache_hit
            self.cache_miss_tokens += cache_miss
        if input_estimate and input_tokens > 0:
            self.estimate_error = round(input_tokens / input_estimate, 3)
        self.input_tokens += input_tokens
        self.output_tokens += output_tokens
        self.total_tokens += total
        rate_in = float(cost_per_1k_input or 0.0)
        rate_out = float(cost_per_1k_output or 0.0)
        r_hit = float(cache_hit_per_1k if cache_hit_per_1k is not None else rate_in)
        r_miss = float(cache_miss_per_1k if cache_miss_per_1k is not None else rate_in)
        if r_hit or r_miss or rate_out:
            if cache_hit or cache_miss:
                self.cost_usd += (
                    (cache_hit / 1000.0) * r_hit
                    + (cache_miss / 1000.0) * r_miss
                    + (output_tokens / 1000.0) * rate_out
                )
            else:
                self.cost_usd += (
                    (input_tokens / 1000.0) * r_miss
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
