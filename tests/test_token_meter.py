"""TokenMeter independent accounting tests."""
from __future__ import annotations

from entelechy.core.token_meter import TokenMeter


def test_token_meter_accumulates_usage_cost_and_estimate_error():
    meter = TokenMeter()
    assert meter.record_usage(
        {"prompt_tokens": 100, "completion_tokens": 50, "total_tokens": 150},
        input_estimate=80,
        cost_per_1k_input=0.01,
        cost_per_1k_output=0.02,
    ) == {"input": 100, "output": 50, "total": 150}

    assert meter.estimate_error == 1.25
    assert meter.cost_usd == 0.002
    assert meter.tokens == {"input": 100, "output": 50, "total": 150}
    assert meter.record_usage(None) is None
    assert meter.record_usage({}) is None


def test_token_meter_budget_error_thresholds():
    meter = TokenMeter()
    meter.record_usage({"prompt_tokens": 100, "completion_tokens": 20, "total_tokens": 120})

    assert meter.budget_error(max_total_tokens=100, max_cost_usd=None) == (
        "budget_exceeded: token 预算耗尽（120/100 tokens）",
        "max_total_tokens",
    )
    assert meter.budget_error(max_total_tokens=200, max_cost_usd=0.01) is None
