"""W68 / 1.3.0 收尾护栏：检索硬性配额与预算见底时停止修复拦回。"""
from __future__ import annotations

import json

import pytest

from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import ToolCall


class _Registry:
    def to_openai_functions(self, profile=None):
        return [{"type": "function", "function": {
            "name": "web_search", "description": "s", "parameters": {"type": "object", "properties": {}},
        }}]

    def get(self, name):
        return None


class Exec:
    def __init__(self, ws=None):
        self.registry = _Registry()
        self.calls: list[str] = []
        self.ws = ws

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls.append(tool_name)
        if tool_name == "file_write" and self.ws is not None:
            path = self.ws / str(arguments.get("path") or "out.md")
            path.write_text(str(arguments.get("content") or ""), encoding="utf-8")
        return ExecutionResult(True, {"success": True}, tool_name, None)


class Scripted:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, messages, tools=None, **kwargs):
        response = self.responses[self.calls]
        self.calls += 1
        return response


def _search(cid: str) -> ToolCall:
    return ToolCall(id=cid, name="web_search", arguments=json.dumps({"query": cid}))


@pytest.mark.asyncio
async def test_hard_retrieval_quota_blocks_and_prompts_production(tmp_path):
    gateway = Scripted([
        ModelResponse(content="", tool_calls=[_search("a"), _search("b"), _search("c")]),
        ModelResponse(content="", tool_calls=[_search("d")]),  # 第 4 次应被硬性拦截
        ModelResponse(content="已基于已有来源落盘报告"),
    ])
    executor = Exec()
    runner = NativeAgentRunner(
        store=RunStore(tmp_path / "runs.db"),
        gateway=gateway, executor=executor,
        policy=AgentRuntimePolicy(
            max_tool_calls=12, enable_planning=False, enable_rubric_gate=False,
            retrieval_tool_cap=3, hard_retrieval_quota=True,
        ),
        context={"workspace": str(tmp_path)},
    )
    result = await runner.run("深度调研某个主题并写报告", session_id="s1")
    assert result.status == "succeeded"
    assert executor.calls == ["web_search"] * 3
    invocations = runner.store.list_tool_invocations(result.run_id)
    assert len(invocations) == 4
    blocked = invocations[-1]
    assert blocked["status"] == "failed"
    assert "检索配额已用尽" in str(blocked.get("error") or "")
    assert "转入产出阶段" in str(blocked.get("error") or "")
    # 被拦截不计入连续失败预算：run 正常收尾
    assert result.answer.startswith("已基于已有来源落盘报告")


@pytest.mark.asyncio
async def test_quota_disabled_allows_extra_retrieval(tmp_path):
    gateway = Scripted([
        ModelResponse(content="", tool_calls=[_search("a"), _search("b")]),
        ModelResponse(content="done"),
    ])
    executor = Exec()
    runner = NativeAgentRunner(
        store=RunStore(tmp_path / "runs.db"),
        gateway=gateway, executor=executor,
        policy=AgentRuntimePolicy(
            max_tool_calls=12, enable_planning=False, enable_rubric_gate=False,
            retrieval_tool_cap=1, hard_retrieval_quota=False,
        ),
        context={"workspace": str(tmp_path)},
    )
    result = await runner.run("检索两个来源", session_id="s2")
    assert result.status == "succeeded"
    assert len(executor.calls) == 2


@pytest.mark.asyncio
async def test_auto_cap_and_budget_reserve_reasons(tmp_path):
    runner = NativeAgentRunner(
        store=RunStore(tmp_path / "runs.db"),
        gateway=Scripted([]), executor=Exec(),
        policy=AgentRuntimePolicy(max_tool_calls=30, enable_planning=False, enable_rubric_gate=False),
        context={"workspace": str(tmp_path)},
    )
    assert runner._retrieval_quota_cap() == 10  # 30 // 3
    assert runner._retrieval_block_reason("missing-run") == ""


def test_gate_attempts_restored_on_resume(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    run = store.create_run(session_id="s1", kind="native_agent", spec={"task": "x"})
    store.claim_run(run["run_id"], "w1")
    store.append_event(run["run_id"], "run.plan_gate", {"attempt": 1, "gaps": ["g"]})
    store.append_event(run["run_id"], "run.rubric_gate", {"attempt": 1})
    store.append_event(run["run_id"], "run.rubric_gate", {"attempt": 2})
    runner = NativeAgentRunner(
        store=store, gateway=Scripted([]), executor=Exec(),
        policy=AgentRuntimePolicy(enable_planning=False, enable_rubric_gate=False),
        context={"workspace": str(tmp_path)},
    )
    runner._restore_gate_state(run["run_id"])
    assert runner._plan_repair_attempts == 1
    assert runner._rubric_repair_attempts == 2


class PlanGateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, messages, tools=None, **kwargs):
        response = self.responses[self.calls]
        self.calls += 1
        return response


PLAN_JSON = json.dumps({
    "task_type": "research", "goal": "g",
    "milestones": [{"id": "m1", "title": "t", "acceptance": ["report.docx 存在"]}],
    "deliverables": [{"name": "report", "kind": "docx", "path_hint": "report.docx"}],
}, ensure_ascii=False)


@pytest.mark.asyncio
async def test_plan_gate_skips_repair_when_iteration_headroom_low(tmp_path):
    gateway = PlanGateway([
        ModelResponse(content=PLAN_JSON),
        ModelResponse(content="", tool_calls=[ToolCall(id="d1", name="web_search", arguments="{}")]),
        ModelResponse(content="done"),
    ])
    runner = NativeAgentRunner(
        store=RunStore(tmp_path / "runs.db"),
        gateway=gateway, executor=Exec(),
        policy=AgentRuntimePolicy(
            max_iterations=3, max_tool_calls=20, enable_planning=True,
            enable_rubric_gate=False, plan_repair_limit=2, hard_retrieval_quota=False,
        ),
        context={"workspace": str(tmp_path)},
    )
    result = await runner.run("深度调研某个领域近两年的进展并写报告", session_id="s3")
    assert result.status == "succeeded"
    events = runner.store.get_events(result.run_id, limit=500)
    assert not any(e["type"] == "run.plan_gate" for e in events)
    assert "计划验收未完全通过" in result.answer


@pytest.mark.asyncio
async def test_rubric_gate_skips_repair_when_headroom_low(tmp_path):
    gateway = Scripted([
        ModelResponse(content="", tool_calls=[ToolCall(
            id="w1", name="file_write",
            arguments=json.dumps({"path": "report.md", "content": "# 报告\n太短"}, ensure_ascii=False),
        )]),
        ModelResponse(content="done"),
    ])
    runner = NativeAgentRunner(
        store=RunStore(tmp_path / "runs.db"),
        gateway=gateway, executor=Exec(tmp_path),
        policy=AgentRuntimePolicy(
            max_iterations=2, max_tool_calls=20, enable_planning=False,
            enable_rubric_gate=True, rubric_repair_limit=2,
        ),
        context={"workspace": str(tmp_path)},
    )
    result = await runner.run("深度调研某个领域近两年的进展并写报告，不少于 1500 字", session_id="s4")
    assert result.status == "succeeded"
    events = runner.store.get_events(result.run_id, limit=500)
    assert not any(e["type"] == "run.rubric_gate" for e in events)
    payload = runner.store.get_run(result.run_id)["result"]
    assert payload["quality_report"]["passed"] is False
