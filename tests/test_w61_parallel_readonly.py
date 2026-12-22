"""W61 / C5 只读工具并行执行契约测试（fake gateway/executor，无网络）。"""
from __future__ import annotations

import asyncio
import json
import time

import pytest

from entelechy.config import AgentConfig
from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import ToolCall


class FakeRegistry:
    def to_openai_functions(self, profile=None):
        return [{"type": "function", "function": {
            "name": "web_search", "description": "search", "parameters": {"type": "object", "properties": {}},
        }}]

    def get(self, name):
        return None


class TimedExecutor:
    def __init__(self, delay: float = 0.2):
        self.delay = delay
        self.registry = FakeRegistry()
        self.calls: list[dict] = []

    async def execute_tool(self, tool_name, arguments, context=None):
        started = time.monotonic()
        await asyncio.sleep(self.delay)
        ended = time.monotonic()
        self.calls.append({
            "tool": tool_name, "args": arguments, "start": started, "end": ended,
        })
        return ExecutionResult(True, {"success": True, "tool": tool_name}, tool_name, None)


class ScriptedGateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, messages, tools=None, **kwargs):
        response = self.responses[self.calls]
        self.calls += 1
        return response


def _call(call_id: str, name: str, **args) -> ToolCall:
    return ToolCall(id=call_id, name=name, arguments=json.dumps(args, ensure_ascii=False))


def _runner(tmp_path, gateway, executor, policy=None):
    return NativeAgentRunner(
        store=RunStore(tmp_path / "runs.db"),
        gateway=gateway,
        executor=executor,
        policy=policy or AgentRuntimePolicy(
            max_tool_calls=20, enable_planning=False, enable_rubric_gate=False,
        ),
        context={"workspace": str(tmp_path)},
    )


@pytest.mark.asyncio
async def test_readonly_batch_runs_in_parallel(tmp_path):
    executor = TimedExecutor(delay=0.25)
    gateway = ScriptedGateway([
        ModelResponse(content="", tool_calls=[
            _call("w1", "web_search", query="a"),
            _call("w2", "web_search", query="b"),
            _call("w3", "web_fetch", url="https://a.example"),
            _call("w4", "web_fetch", url="https://b.example"),
        ]),
        ModelResponse(content="检索完成"),
    ])
    runner = _runner(tmp_path, gateway, executor)
    started = time.monotonic()
    result = await runner.run("并行检索四个来源并汇总", session_id="s1")
    elapsed = time.monotonic() - started
    assert result.status == "succeeded"
    assert result.answer == "检索完成"
    assert len(executor.calls) == 4
    # 串行需 ≥1.0s；4 路并发约 0.25s。
    assert elapsed < 0.75, f"expected parallel execution, took {elapsed:.2f}s"
    statuses = [inv["status"] for inv in runner.store.list_tool_invocations(result.run_id)]
    assert statuses == ["succeeded"] * 4
    events = runner.store.get_events(result.run_id, limit=500)
    seqs = [e["seq"] for e in events]
    assert seqs == sorted(seqs) and len(seqs) == len(set(seqs))
    assert sum(1 for e in events if e["type"] == "tool.succeeded") == 4


@pytest.mark.asyncio
async def test_write_tool_breaks_parallel_group_and_stays_serial(tmp_path):
    executor = TimedExecutor(delay=0.15)
    gateway = ScriptedGateway([
        ModelResponse(content="", tool_calls=[
            _call("w1", "web_search", query="a"),
            _call("w2", "web_search", query="b"),
            _call("fw", "file_write", path="out.md", content="hi"),
            _call("w3", "web_search", query="c"),
        ]),
        ModelResponse(content="完成"),
    ])
    runner = _runner(tmp_path, gateway, executor)
    result = await runner.run("先检索再写文件再检索", session_id="s2")
    assert result.status == "succeeded"
    by_tool = {c["tool"]: c for c in executor.calls if c["tool"] == "file_write"}
    write_call = by_tool["file_write"]
    first_searches = [c for c in executor.calls if c["tool"] == "web_search"][:2]
    last_search = [c for c in executor.calls if c["tool"] == "web_search"][2]
    # 前两个只读并发，file_write 等它们都结束后才串行执行，之后才轮到第三个检索。
    assert write_call["start"] >= max(c["end"] for c in first_searches) - 0.01
    assert last_search["start"] >= write_call["end"] - 0.01


@pytest.mark.asyncio
async def test_limit_one_disables_parallel_group(tmp_path):
    executor = TimedExecutor(delay=0.15)
    gateway = ScriptedGateway([
        ModelResponse(content="", tool_calls=[
            _call("w1", "web_search", query="a"),
            _call("w2", "web_search", query="b"),
        ]),
        ModelResponse(content="完成"),
    ])
    policy = AgentRuntimePolicy(
        max_tool_calls=20, enable_planning=False, enable_rubric_gate=False,
        parallel_readonly_limit=1,
    )
    runner = _runner(tmp_path, gateway, executor, policy)
    started = time.monotonic()
    result = await runner.run("检索两个来源", session_id="s3")
    elapsed = time.monotonic() - started
    assert result.status == "succeeded"
    assert elapsed >= 0.28


def test_parallel_safe_predicate(tmp_path):
    runner = _runner(tmp_path, ScriptedGateway([]), TimedExecutor(0))
    assert runner._is_parallel_safe("r1", {"tool_name": "web_search", "status": "ready"})
    assert runner._is_parallel_safe("r1", {"tool_name": "file_read", "status": "ready"})
    assert not runner._is_parallel_safe("r1", {"tool_name": "file_write", "status": "ready"})
    assert not runner._is_parallel_safe("r1", {"tool_name": "shell_execute", "status": "ready"})
    assert not runner._is_parallel_safe("r1", {"tool_name": "plan_update", "status": "ready"})
    runner.policy.enable_parallel_readonly = False
    assert not runner._is_parallel_safe("r1", {"tool_name": "web_search", "status": "ready"})


def test_policy_from_config_reads_parallel_knobs():
    cfg = AgentConfig()
    cfg.enable_parallel_readonly = False
    cfg.parallel_readonly_limit = 3
    policy = AgentRuntimePolicy.from_config(cfg)
    assert policy.enable_parallel_readonly is False
    assert policy.parallel_readonly_limit == 3
    assert policy.enable_rubric_gate is True
    assert policy.rubric_repair_limit == 2
