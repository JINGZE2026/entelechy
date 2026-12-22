"""W58 / C1 意图拆解引擎契约测试（fake gateway/executor，无网络）。"""
from __future__ import annotations

import json

import pytest

from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.planner_contracts import CONTRACTS, contract_for
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.session_replay import _build_phase_history
from entelechy.core.task_planner import (
    PLAN_UPDATE_TOOL_SCHEMA,
    generate_plan,
    parse_plan,
    plan_gaps,
)
from entelechy.models.llm_adapter import ToolCall

PLAN_DICT = {
    "task_type": "research",
    "goal": "调研并产出带引用的报告",
    "milestones": [
        {"id": "m1", "title": "真实检索", "acceptance": ["来源≥5"]},
        {"id": "m2", "title": "撰写报告", "acceptance": ["report.docx 存在"]},
    ],
    "deliverables": [{"name": "报告", "kind": "docx", "path_hint": "report.docx"}],
}
PLAN_JSON = json.dumps(PLAN_DICT, ensure_ascii=False)
TASK = "深度调研某个领域近两年的进展并给我一份带引用的研究报告"


class PlanFakeGateway:
    """接受 temperature/max_tokens kwargs 的脚本化 gateway。"""

    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.messages_seen = []
        self.tools_seen = []
        self.kwargs_seen = []

    async def complete(self, messages, tools=None, **kwargs):
        self.messages_seen.append(list(messages))
        self.tools_seen.append(tools)
        self.kwargs_seen.append(kwargs)
        response = self.responses[self.calls]
        self.calls += 1
        if isinstance(response, Exception):
            raise response
        if callable(response):
            return await response(messages, tools)
        return response


class FakeRegistry:
    def to_openai_functions(self, profile=None):
        return [{"type": "function", "function": {
            "name": "demo", "description": "d", "parameters": {"type": "object", "properties": {}},
        }}]

    def get(self, name):
        return None


class FakeExecutor:
    def __init__(self):
        self.calls = []
        self.registry = FakeRegistry()

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls.append((tool_name, arguments))
        return ExecutionResult(True, {"tool": tool_name}, tool_name, None)


def _plan_update_call(mid, status="done", evidence="report.docx"):
    return ToolCall(
        id=f"pu_{mid}", name="plan_update",
        arguments=json.dumps({"milestone_id": mid, "status": status, "evidence": evidence}),
    )


def _runner(tmp_path, gateway, executor=None, policy=None, **kwargs):
    store = RunStore(tmp_path / "entelechy.db")
    context = kwargs.pop("context", None) or {"workspace": str(tmp_path)}
    # C3 rubric gate is covered by tests/test_w60_quality_rubric.py; C1 tests
    # focus on planning/gate behaviour only.
    policy = policy or AgentRuntimePolicy(max_tool_calls=20)
    policy.enable_rubric_gate = False
    return NativeAgentRunner(
        store=store,
        gateway=gateway,
        executor=executor or FakeExecutor(),
        policy=policy,
        context=context,
        **kwargs,
    )


class TestParsePlan:
    def test_valid_plan_with_fences(self):
        plan = parse_plan(f"```json\n{PLAN_JSON}\n```")
        assert plan.task_type == "research"
        assert [m.id for m in plan.milestones] == ["m1", "m2"]
        assert plan.deliverables[0]["path_hint"] == "report.docx"

    def test_surrounding_prose_is_stripped(self):
        plan = parse_plan(f"好的，以下是计划：\n{PLAN_JSON}\n希望有帮助")
        assert plan.goal == PLAN_DICT["goal"]

    def test_missing_goal_rejected(self):
        with pytest.raises(ValueError):
            parse_plan(json.dumps({"milestones": [{"title": "x"}]}))

    def test_empty_milestones_rejected(self):
        with pytest.raises(ValueError):
            parse_plan(json.dumps({"goal": "g", "milestones": []}))

    def test_non_json_rejected(self):
        with pytest.raises(ValueError):
            parse_plan("这不是 JSON")

    def test_milestones_clamped_and_ids_defaulted(self):
        data = {"goal": "g", "milestones": [{"title": f"t{i}"} for i in range(10)]}
        plan = parse_plan(json.dumps(data), max_milestones=3)
        assert len(plan.milestones) == 3
        assert [m.id for m in plan.milestones] == ["m1", "m2", "m3"]

    def test_unknown_task_type_becomes_general(self):
        plan = parse_plan(json.dumps({
            "goal": "g", "task_type": "banana", "milestones": [{"title": "t"}],
        }))
        assert plan.task_type == "general"


class TestContracts:
    def test_five_domains_present(self):
        assert set(CONTRACTS) == {"research", "data", "app", "paper", "ppt"}
        assert all(len(v) > 50 for v in CONTRACTS.values())

    def test_contract_for(self):
        assert "make_pptx" in contract_for("ppt")
        assert "run_python_analysis" in contract_for("data")
        mixed = contract_for("mixed")
        assert all(v in mixed for v in CONTRACTS.values())
        assert contract_for("general") == ""


class TestGeneratePlan:
    @pytest.mark.asyncio
    async def test_success_uses_low_temperature_no_tools(self):
        gateway = PlanFakeGateway([ModelResponse(content=PLAN_JSON)])
        plan = await generate_plan(gateway, TASK, workspace="/tmp/ws")
        assert plan is not None and plan.task_type == "research"
        assert gateway.tools_seen == [None]
        assert gateway.kwargs_seen[0]["temperature"] == 0.2
        assert gateway.kwargs_seen[0]["max_tokens"] == 2048

    @pytest.mark.asyncio
    async def test_parse_failure_retries_once_then_succeeds(self):
        gateway = PlanFakeGateway([
            ModelResponse(content="oops not json"),
            ModelResponse(content=PLAN_JSON),
        ])
        plan = await generate_plan(gateway, TASK)
        assert plan is not None
        assert gateway.calls == 2

    @pytest.mark.asyncio
    async def test_double_parse_failure_returns_none(self):
        gateway = PlanFakeGateway([
            ModelResponse(content="bad1"), ModelResponse(content="bad2"),
        ])
        assert await generate_plan(gateway, TASK) is None
        assert gateway.calls == 2

    @pytest.mark.asyncio
    async def test_call_error_returns_none_without_retry(self):
        gateway = PlanFakeGateway([RuntimeError("model down")])
        assert await generate_plan(gateway, TASK) is None
        assert gateway.calls == 1

    @pytest.mark.asyncio
    async def test_prompt_carries_real_tools_and_budget(self):
        gateway = PlanFakeGateway([ModelResponse(content=PLAN_JSON)])
        plan = await generate_plan(
            gateway, TASK,
            available_tools=["web_search", "web_fetch", "make_docx"],
            max_tool_calls=60, max_iterations=24,
        )
        assert plan is not None
        user_msg = gateway.messages_seen[0][-1].content
        assert "【可用工具】" in user_msg and "web_search" in user_msg and "make_docx" in user_msg
        assert "【预算】" in user_msg and "60" in user_msg
        assert "检索/取证类工具调用合计不超过 20 次" in user_msg
        system_msg = gateway.messages_seen[0][0].content
        assert "严禁自造不存在的工具名" in system_msg


class TestRunnerPlanning:
    @pytest.mark.asyncio
    async def test_unknown_tool_does_not_consume_failure_budget(self, tmp_path):
        class UnknownToolExecutor:
            calls = 0

            async def execute_tool(self, tool_name, arguments, context=None):
                UnknownToolExecutor.calls += 1
                return ExecutionResult(
                    False, None, tool_name,
                    f"Tool '{tool_name}' not found in registry",
                )

        class Gateway:
            def __init__(self):
                self.n = 0

            async def complete(self, messages, tools=None, **kwargs):
                self.n += 1
                if self.n <= 3:
                    return ModelResponse(content="", tool_calls=[
                        ToolCall(id=f"c{self.n}", name="scholar_search", arguments="{}")
                    ])
                return ModelResponse(content="已改用真实工具完成。")

        runner = _runner(
            tmp_path, Gateway(), UnknownToolExecutor(),
            policy=AgentRuntimePolicy(
                max_tool_calls=20, max_consecutive_failures=3,
            ),
        )
        result = await runner.run("修复bug", session_id="s_unknown_tool")
        assert result.status == "succeeded"
        assert UnknownToolExecutor.calls == 3

    def test_plan_execution_context_carries_budget_note(self):
        from entelechy.core.task_planner import plan_execution_context
        plan = parse_plan(PLAN_JSON)
        text = plan_execution_context(plan, budget_note="预算状态：工具调用已用 30/60")
        assert "预算状态：工具调用已用 30/60" in text
        assert "不要自造 scholar_search" in text

    @pytest.mark.asyncio
    async def test_plan_created_injected_and_reported(self, tmp_path):
        (tmp_path / "report.docx").write_text("stub")
        gateway = PlanFakeGateway([
            ModelResponse(content=PLAN_JSON),
            ModelResponse(content="", tool_calls=[
                _plan_update_call("m1"), _plan_update_call("m2"),
            ]),
            ModelResponse(content="done"),
        ])
        executor = FakeExecutor()
        runner = _runner(tmp_path, gateway, executor)
        result = await runner.run(TASK, session_id="s1")

        assert result.status == "succeeded"
        assert result.answer == "done"
        events = runner.store.get_events(result.run_id)
        types = [e["type"] for e in events]
        assert "run.plan_created" in types
        assert types.count("run.plan_progress") == 2
        # 计划系统消息每轮可见，plan_update schema 仅在有计划的执行轮暴露。
        second = gateway.messages_seen[1]
        planner_msgs = [m for m in second if m.role == "system" and m.name == "task_planner"]
        assert planner_msgs and "m1" in planner_msgs[0].content
        assert "研究报告契约" in planner_msgs[0].content
        tool_names = [t["function"]["name"] for t in (gateway.tools_seen[1] or [])]
        assert "plan_update" in tool_names
        assert gateway.tools_seen[0] is None  # 规划调用不带工具
        # plan_update 不走 executor。
        assert executor.calls == []
        invocations = runner.store.list_tool_invocations(result.run_id)
        assert [i["tool_name"] for i in invocations] == ["plan_update", "plan_update"]
        assert all(i["status"] == "succeeded" for i in invocations)
        # 收尾结果带 plan_summary，全部达标无 unmet。
        run = runner.store.get_run(result.run_id)
        summary = run["result"]["plan_summary"]
        assert summary["milestones_done"] == 2 and summary["unmet"] == []

    @pytest.mark.asyncio
    async def test_phase_events_follow_real_transitions(self, tmp_path):
        (tmp_path / "report.docx").write_text("stub")
        gateway = PlanFakeGateway([
            ModelResponse(content=PLAN_JSON),
            ModelResponse(content="", tool_calls=[
                _plan_update_call("m1"), _plan_update_call("m2"),
            ]),
            ModelResponse(content="done"),
        ])
        runner = _runner(tmp_path, gateway)
        result = await runner.run(TASK, session_id="s1")
        phases = [
            e["payload"]["phase"]
            for e in runner.store.get_events(result.run_id)
            if e["type"] == "run.phase"
        ]
        assert phases == ["planning", "executing", "delivering"]

    @pytest.mark.asyncio
    async def test_acceptance_gate_repairs_up_to_limit_then_honest_finish(self, tmp_path):
        gateway = PlanFakeGateway([
            ModelResponse(content=PLAN_JSON),
            ModelResponse(content="done"),
            ModelResponse(content="done"),
            ModelResponse(content="done"),
        ])
        runner = _runner(
            tmp_path, gateway, policy=AgentRuntimePolicy(max_tool_calls=20, plan_repair_limit=2)
        )
        result = await runner.run(TASK, session_id="s1")
        assert result.status == "succeeded"
        assert "计划验收未完全通过" in result.answer
        events = runner.store.get_events(result.run_id)
        gates = [e for e in events if e["type"] == "run.plan_gate"]
        assert len(gates) == 2
        assert gates[0]["payload"]["gaps"]
        summary = runner.store.get_run(result.run_id)["result"]["plan_summary"]
        assert summary["unmet"]
        assert gateway.calls == 4  # 规划 + 三次最终回答（两次被验收门拦回）

    @pytest.mark.asyncio
    async def test_gate_passes_after_repair(self, tmp_path):
        (tmp_path / "report.docx").write_text("stub")
        gateway = PlanFakeGateway([
            ModelResponse(content=PLAN_JSON),
            ModelResponse(content="done"),  # 里程碑未汇报 → 验收门拦回
            ModelResponse(content="", tool_calls=[
                _plan_update_call("m1"), _plan_update_call("m2"),
            ]),
            ModelResponse(content="done"),
        ])
        runner = _runner(tmp_path, gateway)
        result = await runner.run(TASK, session_id="s1")
        assert result.status == "succeeded"
        assert result.answer == "done"
        events = runner.store.get_events(result.run_id)
        assert sum(1 for e in events if e["type"] == "run.plan_gate") == 1

    @pytest.mark.asyncio
    async def test_plan_failure_degrades_to_free_execution(self, tmp_path):
        gateway = PlanFakeGateway([
            ModelResponse(content="bad1"),
            ModelResponse(content="bad2"),
            ModelResponse(content="done"),
        ])
        runner = _runner(tmp_path, gateway)
        result = await runner.run(TASK, session_id="s1")
        assert result.status == "succeeded"
        assert result.answer == "done"
        types = [e["type"] for e in runner.store.get_events(result.run_id)]
        assert "run.plan_skipped" in types and "run.plan_created" not in types
        final_call = gateway.messages_seen[2]
        assert not any(m.name == "task_planner" for m in final_call)
        assert "plan_update" not in [
            t["function"]["name"] for t in (gateway.tools_seen[2] or [])
        ]

    @pytest.mark.asyncio
    async def test_short_task_and_disabled_planning_skip_planner(self, tmp_path):
        gateway = PlanFakeGateway([ModelResponse(content="done")])
        runner = _runner(tmp_path, gateway)
        result = await runner.run("你好", session_id="s1")
        assert result.status == "succeeded" and gateway.calls == 1

        gateway2 = PlanFakeGateway([ModelResponse(content="done")])
        runner2 = _runner(
            tmp_path, gateway2,
            policy=AgentRuntimePolicy(max_tool_calls=20, enable_planning=False),
        )
        result2 = await runner2.run(TASK, session_id="s2")
        assert result2.status == "succeeded" and gateway2.calls == 1

    @pytest.mark.asyncio
    async def test_resume_restores_plan_and_progress(self, tmp_path):
        (tmp_path / "report.docx").write_text("stub")
        gateway = PlanFakeGateway([
            ModelResponse(content=PLAN_JSON),
            ModelResponse(content="", tool_calls=[_plan_update_call("m1")]),
            ModelResponse(content="done"),
        ])
        runner = _runner(
            tmp_path, gateway, policy=AgentRuntimePolicy(max_tool_calls=20, plan_repair_limit=0)
        )
        result = await runner.run(TASK, session_id="s1")
        assert result.status == "succeeded"

        restored = _runner(tmp_path, PlanFakeGateway([]))
        restored.store = runner.store
        restored._restore_plan(result.run_id)
        assert restored._plan is not None
        assert restored._plan.milestone("m1").status == "done"
        assert restored._plan.milestone("m2").status == "pending"


class TestPlanGaps:
    def test_pending_and_missing_file(self, tmp_path):
        plan = parse_plan(PLAN_JSON)
        gaps = plan_gaps(plan, workspace=str(tmp_path))
        assert len(gaps) == 3  # 两个 pending 里程碑 + 缺失文件

    def test_done_and_existing_file_pass(self, tmp_path):
        (tmp_path / "report.docx").write_text("stub")
        plan = parse_plan(PLAN_JSON)
        for m in plan.milestones:
            m.status = "done"
        assert plan_gaps(plan, workspace=str(tmp_path)) == []

    def test_basename_fallback_in_subdir(self, tmp_path):
        sub = tmp_path / "out"
        sub.mkdir()
        (sub / "report.docx").write_text("stub")
        plan = parse_plan(PLAN_JSON)
        for m in plan.milestones:
            m.status = "skipped"
        assert plan_gaps(plan, workspace=str(tmp_path)) == []

    def test_blocked_milestone_is_gap(self, tmp_path):
        (tmp_path / "report.docx").write_text("stub")
        plan = parse_plan(PLAN_JSON)
        plan.milestones[0].status = "done"
        plan.milestones[1].status = "blocked"
        gaps = plan_gaps(plan, workspace=str(tmp_path))
        assert len(gaps) == 1 and "m2" in gaps[0]


class TestSessionReplayPhases:
    def test_real_phase_events_override_legacy_heuristics(self):
        events = [
            {"type": "run.created", "payload": {}, "created_at": 1},
            {"type": "run.claimed", "payload": {}, "created_at": 2},
            {"type": "run.phase", "payload": {"phase": "planning", "detail": "正在拆解任务"}, "created_at": 3},
            {"type": "run.phase", "payload": {"phase": "executing"}, "created_at": 4},
            {"type": "model.response", "payload": {"tool_call_count": 2}, "created_at": 5},
            {"type": "run.phase", "payload": {"phase": "delivering"}, "created_at": 6},
            {"type": "run.succeeded", "payload": {}, "created_at": 7},
        ]
        phase, history = _build_phase_history({"status": "succeeded"}, events)
        assert phase == "completed"
        phases = [h["phase"] for h in history]
        assert phases == ["understanding", "planning", "executing", "delivering", "completed"]
        assert not any(h.get("detail") == "模型请求调用工具" for h in history)

    def test_legacy_heuristic_kept_without_real_phases(self):
        events = [
            {"type": "run.created", "payload": {}, "created_at": 1},
            {"type": "run.claimed", "payload": {}, "created_at": 2},
            {"type": "model.response", "payload": {"tool_call_count": 1}, "created_at": 3},
        ]
        _, history = _build_phase_history({"status": "running"}, events)
        assert any(h.get("detail") == "模型请求调用工具" for h in history)


def test_plan_update_schema_shape():
    fn = PLAN_UPDATE_TOOL_SCHEMA["function"]
    assert fn["name"] == "plan_update"
    assert set(fn["parameters"]["required"]) == {"milestone_id", "status"}
    assert fn["parameters"]["properties"]["status"]["enum"] == ["done", "blocked", "skipped"]


class TestLegacyPlanEvents:
    """C1: run.plan_* / run.phase → 旧版 SSE 事件映射契约。"""

    def test_plan_created_progress_gate_map_to_plan_events(self):
        from entelechy.core.run_events import LegacyEventAdapter

        adapter = LegacyEventAdapter()
        created = adapter.feed({"seq": 1, "run_id": "r1", "type": "run.plan_created", "payload": {**PLAN_DICT, "run_id": "r1"}})
        assert len(created) == 1
        assert created[0]["type"] == "plan"
        assert created[0]["event"] == "plan_created"
        assert created[0]["plan"] == PLAN_DICT
        assert created[0]["run_id"] == "r1"
        progress = adapter.feed({"seq": 2, "run_id": "r1", "type": "run.plan_progress", "payload": {
            "run_id": "r1", "milestone_id": "m1", "status": "done", "evidence": "8 个来源",
        }})
        assert progress[0]["type"] == "plan" and progress[0]["event"] == "plan_progress"
        assert progress[0]["milestone_id"] == "m1" and progress[0]["status"] == "done"
        assert progress[0]["evidence"] == "8 个来源"
        gate = adapter.feed({"seq": 3, "run_id": "r1", "type": "run.plan_gate", "payload": {
            "run_id": "r1", "attempt": 1, "gaps": ["report.docx 未生成"],
        }})
        assert gate[0]["event"] == "plan_gate" and gate[0]["gaps"] == ["report.docx 未生成"]
        skipped = adapter.feed({"seq": 4, "run_id": "r1", "type": "run.plan_skipped", "payload": {
            "run_id": "r1", "reason": "task_too_short",
        }})
        assert skipped[0]["event"] == "plan_skipped" and skipped[0]["reason"] == "task_too_short"

    def test_real_phase_supersedes_model_response_heuristic(self):
        from entelechy.core.run_events import LegacyEventAdapter

        adapter = LegacyEventAdapter()
        phase = adapter.feed({"seq": 1, "run_id": "r1", "type": "run.phase", "payload": {
            "run_id": "r1", "phase": "executing", "detail": "第 1 轮",
        }})
        assert phase[0]["type"] == "phase" and phase[0]["phase"] == "executing"
        # 真实 phase 之后，model.response 不再回退 planning 启发式。
        assert adapter.feed({"seq": 2, "run_id": "r1", "type": "model.response", "payload": {
            "run_id": "r1", "tool_call_count": 1,
        }}) == []
        # 没有真实 phase 的 run 保留旧启发式。
        legacy = adapter.feed({"seq": 3, "run_id": "r2", "type": "model.response", "payload": {
            "run_id": "r2", "tool_call_count": 1,
        }})
        assert legacy[0]["phase"] == "planning"


class TestReplayPlanProjection:
    """C1: 历史回放从事件流重建计划终态。"""

    def test_project_run_rebuilds_plan_with_progress_and_gaps(self, tmp_path):
        from entelechy.core.session_replay import project_run

        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        rid = run["run_id"]
        store.claim_run(rid, "w1")
        store.append_event(rid, "user.message", {"content": TASK})
        store.append_event(rid, "run.plan_created", {**PLAN_DICT, "run_id": rid})
        store.append_event(rid, "run.plan_progress", {
            "run_id": rid, "milestone_id": "m1", "status": "done", "evidence": "8 个来源",
        })
        store.append_event(rid, "run.plan_gate", {"run_id": rid, "attempt": 1, "gaps": ["report.docx 未生成"]})
        store.finish_run(rid, status="succeeded", result={"answer": "ok"})
        record = project_run(store, store.get_run(rid))
        plan = record["plan"]
        assert plan["goal"] == PLAN_DICT["goal"]
        m1 = next(m for m in plan["milestones"] if m["id"] == "m1")
        m2 = next(m for m in plan["milestones"] if m["id"] == "m2")
        assert m1["status"] == "done" and m1["evidence"] == "8 个来源"
        assert m2["status"] == "pending"
        assert plan["gaps"] == ["report.docx 未生成"]

    def test_project_run_without_plan_events_has_none(self, tmp_path):
        from entelechy.core.session_replay import project_run

        store = RunStore(tmp_path / "entelechy.db")
        run = store.create_run(session_id="s1")
        rid = run["run_id"]
        store.claim_run(rid, "w1")
        store.finish_run(rid, status="succeeded", result={"answer": "ok"})
        assert project_run(store, store.get_run(rid))["plan"] is None
