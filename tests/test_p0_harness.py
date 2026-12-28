"""P0: cache-friendly ordering/metrics, DeepSeek pricing, taint governance."""
from __future__ import annotations

import datetime as dt
import json
from types import SimpleNamespace

import pytest

from entelechy.core.cost_tracker import CostTracker, get_pricing
from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.task_planner import parse_plan
from entelechy.core.token_meter import TokenMeter
from entelechy.core.tool_trust import (
    resume_taint_state,
    tool_result_taints,
)
from entelechy.models.llm_adapter import ToolCall

PLAN_JSON = json.dumps({
    "task_type": "data",
    "goal": "分析销售数据并输出报告",
    "milestones": [
        {"id": "m1", "title": "读取数据", "acceptance": ["已读取"]},
        {"id": "m2", "title": "输出报告", "acceptance": ["report.md"], "status": "done"},
    ],
    "deliverables": [{"name": "报告", "kind": "md", "path_hint": "report.md"}],
})


class _Registry:
    def to_openai_functions(self, profile=None):
        return [{"type": "function", "function": {
            "name": "file_read", "description": "read",
            "parameters": {"type": "object", "properties": {}},
        }}]

    def get(self, name):
        return None


class _Executor:
    def __init__(self):
        self.registry = _Registry()
        self.calls = []

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls.append((tool_name, arguments))
        return ExecutionResult(True, {"tool": tool_name, "ok": True}, tool_name, None)


class _Gateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.n = 0
        self.messages = []
        self.schemas = []

    async def complete(self, messages, tools=None, **kwargs):
        self.messages.append(list(messages))
        self.schemas.append(tools)
        resp = self.responses[self.n]
        self.n += 1
        return resp(messages, tools) if callable(resp) else resp


def _runner(tmp_path, gateway, executor=None, **kwargs):
    on_event = kwargs.pop("on_event", None)
    policy = AgentRuntimePolicy(max_tool_calls=20, **kwargs)
    policy.enable_rubric_gate = False
    return NativeAgentRunner(
        store=RunStore(tmp_path / "entelechy.db"),
        gateway=gateway,
        executor=executor or _Executor(),
        policy=policy,
        context={"workspace": str(tmp_path)},
        on_event=on_event,
    )


def test_plan_context_is_append_only_prefix_for_prefix_cache(tmp_path):
    from entelechy.core.runner_metering import budget_alert_suffix

    runner = _runner(tmp_path, _Gateway([]), enable_planning=True)
    runner._plan = parse_plan(PLAN_JSON)  # noqa: SLF001
    rows = []

    def msgs():
        runner._derive_messages = lambda run_id: list(rows)  # noqa: SLF001
        return runner._messages("run_cache")  # noqa: SLF001

    first = msgs()
    assert [m.name for m in first] == [None, "task_planner"]
    assert "预算上限" in first[1].content
    static_plan = first[1].content

    rows.extend([
        {"role": "user", "content": "开始"},
        {"role": "assistant", "content": "", "tool_calls": [{
            "id": "t1", "name": "file_read", "arguments": "{}",
        }]},
        {"role": "tool", "content": "ok", "tool_call_id": "t1"},
    ])
    runner._plan.milestones[0].status = "done"  # noqa: SLF001
    second = msgs()
    assert second[:len(first)] == first
    assert second[1].content == static_plan
    assert not any(m.name == "task_planner_status" for m in second)

    rows.append({"role": "assistant", "content": "继续"})
    third = msgs()
    assert third[:len(second)] == second

    # plan_update schema appears with the plan and stays identical across turns.
    runner._plan = None  # noqa: SLF001
    assert [s["function"]["name"] for s in runner._tool_schemas()] == ["file_read"]  # noqa: SLF001
    runner._plan = parse_plan(PLAN_JSON)  # noqa: SLF001
    schemas = runner._tool_schemas()  # noqa: SLF001
    assert [s["function"]["name"] for s in schemas] == ["file_read", "plan_update"]
    runner._plan.milestones[0].status = "done"  # noqa: SLF001
    assert runner._tool_schemas() == schemas  # noqa: SLF001

    assert budget_alert_suffix("预算状态：预算过半，转入产出") == (
        "\n\n[运行状态] 预算状态：预算过半，转入产出"
    )
    assert budget_alert_suffix("预算状态：工具预算充足") == ""


def test_token_meter_tracks_cache_hit_and_cache_aware_cost():
    meter = TokenMeter()
    meter.record_usage(
        {
            "prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100,
            "prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200,
        },
        cost_per_1k_input=0.00030,
        cost_per_1k_output=0.00120,
        cache_hit_per_1k=0.000003,
        cache_miss_per_1k=0.00030,
    )
    assert meter.cache_stats == {"hit": 800, "miss": 200, "hit_rate": 0.8}
    expected = 800 / 1000 * 0.000003 + 200 / 1000 * 0.00030 + 100 / 1000 * 0.00120
    assert meter.cost_usd == pytest.approx(expected)
    assert meter.tokens == {"input": 1000, "output": 100, "total": 1100}


def test_deepseek_flash_peak_offpeak_pricing_and_usage_cost(monkeypatch):
    utc = dt.timezone.utc
    peak_ts = dt.datetime(2026, 12, 28, 8, 0, tzinfo=utc).timestamp()
    offpeak_ts = dt.datetime(2026, 12, 27, 8, 0, tzinfo=utc).timestamp()
    peak = get_pricing("deepseek-flash", ts=peak_ts)
    off = get_pricing("deepseek-flash", ts=offpeak_ts)
    assert peak == {"prompt": 0.30, "completion": 1.20, "cache_hit": 0.006, "cache_miss": 0.30}
    assert off == {"prompt": 0.15, "completion": 0.60, "cache_hit": 0.003, "cache_miss": 0.15}
    assert get_pricing("deepseek-v4-flash", ts=peak_ts) == peak

    import entelechy.core.cost_tracker as ct

    monkeypatch.setattr(ct.time, "time", lambda: peak_ts)
    tracker = CostTracker()
    rec = tracker.record_from_usage("deepseek-flash", {
        "prompt_tokens": 1000, "completion_tokens": 100,
        "prompt_cache_hit_tokens": 800, "prompt_cache_miss_tokens": 200,
    })
    assert rec is not None and rec.cost_usd > 0
    assert (rec.cache_hit_tokens, rec.cache_miss_tokens) == (800, 200)
    expected = (800 * 0.006 + 200 * 0.30 + 100 * 1.20) / 1_000_000
    assert rec.cost_usd == pytest.approx(expected)


def test_runner_record_usage_uses_model_pricing_when_policy_rates_zero(tmp_path):
    runner = _runner(tmp_path, _Gateway([]))
    response = ModelResponse(
        content="ok", model="deepseek-flash",
        usage={
            "prompt_tokens": 1000, "completion_tokens": 100, "total_tokens": 1100,
            "prompt_cache_hit_tokens": 600, "prompt_cache_miss_tokens": 400,
        },
    )
    runner._record_usage(response)  # noqa: SLF001
    assert runner._cost_usd > 0  # noqa: SLF001
    assert runner.token_meter.cache_stats["hit"] == 600
    assert runner.token_meter.cache_stats["miss"] == 400


def test_taint_only_for_external_custom_or_failed_results():
    for name in ("file_read", "file_write", "analyze_spreadsheet", "make_docx", "run_python_analysis"):
        assert tool_result_taints(name) is False, name
    for name in ("web_fetch", "web_search", "mcp_call_tool", "memory_search", "custom_tool"):
        assert tool_result_taints(name) is True, name
    store = SimpleNamespace(
        get_transcript=lambda run_id: [{"role": "tool", "invocation_id": "i1"}],
        list_tool_invocations=lambda run_id: [
            {"invocation_id": "i1", "tool_name": "file_read", "status": "succeeded"},
        ],
    )
    assert resume_taint_state(store, "r", {}) is False
    store.list_tool_invocations = lambda run_id: [
        {"invocation_id": "i1", "tool_name": "web_fetch", "status": "succeeded"},
    ]
    assert resume_taint_state(store, "r", {}) is True
    store.list_tool_invocations = lambda run_id: [
        {"invocation_id": "i1", "tool_name": "file_read", "status": "failed"},
    ]
    assert resume_taint_state(store, "r", {}) is True


@pytest.mark.asyncio
async def test_local_tool_result_does_not_taint_but_external_tool_does(tmp_path):
    seen: list[bool] = []

    class ProbeGateway(_Gateway):
        async def complete(self, messages, tools=None, **kwargs):
            self.messages.append(list(messages))
            self.schemas.append(tools)
            self.n += 1
            if self.n == 1:
                return ModelResponse(content="", tool_calls=[
                    ToolCall(id="c1", name="file_read", arguments='{"path": "a.txt"}')
                ])
            if self.n == 2:
                seen.append(self._runner._untrusted_content_seen)
                return ModelResponse(content="", tool_calls=[
                    ToolCall(id="c2", name="web_fetch", arguments='{"url": "https://example.com"}')
                ])
            seen.append(self._runner._untrusted_content_seen)
            return ModelResponse(content="完成")

    gateway = ProbeGateway([])
    runner = _runner(tmp_path, gateway)
    gateway._runner = runner  # type: ignore[attr-defined]
    runner._untrusted_content_seen = False  # noqa: SLF001

    result = await runner.run("读取并检查", session_id="s_taint")
    assert result.status == "succeeded"
    assert seen == [False, True]


@pytest.mark.asyncio
async def test_progress_event_reports_cache_metrics(tmp_path):
    events = []
    runner = _runner(
        tmp_path, _Gateway([]),
        on_event=lambda event: events.append(event),
    )
    runner._tokens = {"input": 1000, "output": 100, "total": 1100}  # noqa: SLF001
    runner._cost_usd = 0.0002  # noqa: SLF001
    runner._run_started = 0.0  # noqa: SLF001
    runner.token_meter.cache_hit_tokens = 800
    runner.token_meter.cache_miss_tokens = 200
    await runner._emit_progress("run1", 2)  # noqa: SLF001
    payload = events[-1]
    assert payload["type"] == "run.progress"
    assert payload["cache_hit_tokens"] == 800
    assert payload["cache_miss_tokens"] == 200
    assert payload["cache_hit_rate"] == 0.8
    assert payload["cost_usd"] == pytest.approx(0.0002)
