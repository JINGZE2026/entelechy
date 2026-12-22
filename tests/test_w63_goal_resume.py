"""W63 / C7 Goal 持久化断点续跑契约测试（无网络）。"""
from __future__ import annotations

import json

import pytest
from fastapi.testclient import TestClient

from entelechy.core.executor import ExecutionResult
from entelechy.core.goal_store import GoalStore, is_goal_resumable
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import ToolCall


class _Registry:
    def to_openai_functions(self, profile=None):
        return [{"type": "function", "function": {
            "name": "demo", "description": "d", "parameters": {"type": "object", "properties": {}},
        }}]

    def get(self, name):
        return None


class _Executor:
    registry = _Registry()

    async def execute_tool(self, tool_name, arguments, context=None):
        return ExecutionResult(True, {"ok": True}, tool_name, None)


class ScriptedGateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0

    async def complete(self, messages, tools=None, **kwargs):
        response = self.responses[self.calls]
        self.calls += 1
        return response


def _runner(tmp_path, gateway, policy=None):
    return NativeAgentRunner(
        store=RunStore(tmp_path / "runs.db"),
        gateway=gateway,
        executor=_Executor(),
        policy=policy or AgentRuntimePolicy(enable_planning=False, enable_rubric_gate=False),
        context={"workspace": str(tmp_path)},
    )


@pytest.mark.asyncio
async def test_runner_persists_completed_goal(tmp_path):
    gateway = ScriptedGateway([ModelResponse(content="任务完成")])
    runner = _runner(tmp_path, gateway)
    result = await runner.run("帮我整理这份材料", session_id="s1")
    assert result.status == "succeeded"
    store = GoalStore(tmp_path / "runs.db")
    goal = store.get_by_run(result.run_id)
    assert goal is not None
    assert goal["status"] == "completed"
    assert goal["resumable"] is False
    assert goal["goal"] == "帮我整理这份材料"
    assert goal["session_id"] == "s1"


@pytest.mark.asyncio
async def test_budget_exceeded_goal_is_resumable_and_continues(tmp_path):
    policy = AgentRuntimePolicy(
        enable_planning=False, enable_rubric_gate=False, max_total_tokens=5,
    )
    gateway = ScriptedGateway([
        ModelResponse(
            content="", usage={"total_tokens": 10},
            tool_calls=[ToolCall(id="c1", name="demo", arguments="{}")],
        ),
    ])
    runner = _runner(tmp_path, gateway, policy)
    first = await runner.run("分两段完成任务", session_id="s2")
    assert first.status == "budget_exceeded"
    goal_store = GoalStore(tmp_path / "runs.db")
    goal = goal_store.get_by_run(first.run_id)
    assert goal is not None
    assert goal["status"] == "budget_exceeded"
    assert is_goal_resumable(goal) is True

    # Same run can be resumed after budget_exceeded (queued → claimed again).
    resumed = runner.store.resume_run(first.run_id)
    assert resumed["status"] == "queued"
    gateway.responses = [ModelResponse(content="续跑完成")]
    gateway.calls = 0
    second = await runner.run("", session_id="s2", run_id=first.run_id)
    assert second.status == "succeeded"
    goal = goal_store.get_by_run(first.run_id)
    assert goal["status"] == "completed"


def test_goal_store_upsert_from_run_with_plan_events(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    run = store.create_run(session_id="s1", spec={"task": "调研并写报告", "folder": str(tmp_path)})
    run_id = run["run_id"]
    store.claim_run(run_id, "w1")
    plan = {
        "task_type": "research", "goal": "调研并写报告",
        "milestones": [
            {"id": "m1", "title": "检索", "status": "pending"},
            {"id": "m2", "title": "撰写", "status": "pending"},
        ],
        "deliverables": [{"name": "report.md", "path_hint": "report.md"}],
    }
    store.append_event(run_id, "run.plan_created", {**plan, "run_id": run_id})
    store.append_event(run_id, "run.plan_progress", {
        "milestone_id": "m1", "status": "done", "evidence": "8 个来源",
    })
    store.append_event(run_id, "run.plan_gate", {"attempt": 1, "gaps": ["交付物 report.md 未见文件"]})
    store.finish_run(
        run_id, status="failed", error="boom",
        result={"deliverables": [{"name": "report.md", "path": "/tmp/report.md"}]},
    )
    goals = GoalStore(tmp_path / "runs.db")
    goal = goals.upsert_from_run(store, run_id)
    assert goal["status"] == "failed"
    assert goal["task_type"] == "research"
    assert [m["status"] for m in goal["milestones"]] == ["done", "pending"]
    assert goal["milestones"][0]["evidence"] == "8 个来源"
    assert goal["progress"]["milestones_done"] == 1
    assert goal["progress"]["gaps"] == ["交付物 report.md 未见文件"]
    assert goal["progress"]["deliverables"][0]["path"] == "/tmp/report.md"
    assert goal["resumable"] is True
    listed = goals.list(session_id="s1", resumable_only=True)
    assert len(listed) == 1 and listed[0]["goal_id"] == goal["goal_id"]
    assert goals.mark_resumed(goal["goal_id"])["resumed_count"] == 1
    assert goals.delete(goal["goal_id"]) is True
    assert goals.get(goal["goal_id"]) is None


def test_goal_store_updates_same_row_per_run(tmp_path):
    goals = GoalStore(tmp_path / "runs.db")
    first = goals.upsert(session_id="s1", run_id="r1", goal="g1", status="running")
    second = goals.upsert(session_id="s1", run_id="r1", goal="g1-updated", status="completed")
    assert second["goal_id"] == first["goal_id"]
    assert second["goal"] == "g1-updated"
    assert len(goals.list()) == 1


def test_goal_api_list_and_resume_same_run(tmp_path, monkeypatch):
    from entelechy import api_server

    store = RunStore(tmp_path / "api.db")
    run = store.create_run(session_id="sess1", kind="native_agent", spec={"task": "断点任务"})
    run_id = run["run_id"]
    store.claim_run(run_id, "w1")
    store.pause_run(run_id, worker_id="w1")
    goals = GoalStore(tmp_path / "api.db")
    goal = goals.upsert(session_id="sess1", run_id=run_id, task="断点任务", goal="断点任务", status="paused")
    scheduled: list[tuple] = []

    async def fake_ensure(run_id_, session_id_, folder="", auto_confirm=False):
        scheduled.append((run_id_, session_id_, folder))
        return None

    monkeypatch.setattr(api_server, "_ensure_run_task", fake_ensure)
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
    with TestClient(api_server.create_app()) as client:
        api_server._api_state["run_store"] = store
        api_server._api_state.pop("goal_store", None)
        listed = client.get("/goals", params={"session_id": "sess1", "resumable_only": "true"}).json()
        assert listed["count"] == 1
        assert listed["goals"][0]["goal_id"] == goal["goal_id"]
        assert listed["goals"][0]["run_status"] == "paused"

        resp = client.post(f"/goals/{goal['goal_id']}/resume")
        assert resp.status_code == 200
        data = resp.json()
        assert data["mode"] == "same_run"
        assert data["run_id"] == run_id
        assert store.get_run(run_id)["status"] == "queued"
        assert data["goal"]["resumed_count"] == 1
        assert scheduled and scheduled[0][0] == run_id


def test_goal_api_resume_failed_creates_new_run(tmp_path, monkeypatch):
    from entelechy import api_server

    store = RunStore(tmp_path / "api2.db")
    run = store.create_run(session_id="sess2", kind="native_agent", spec={"task": "写调研报告"})
    run_id = run["run_id"]
    store.claim_run(run_id, "w1")
    store.finish_run(run_id, status="failed", error="model down")
    goals = GoalStore(tmp_path / "api2.db")
    goal = goals.upsert(
        session_id="sess2", run_id=run_id, task="写调研报告", goal="写调研报告",
        status="failed",
        milestones=[
            {"id": "m1", "title": "检索", "status": "done", "evidence": "5 个来源"},
            {"id": "m2", "title": "撰写", "status": "pending", "evidence": ""},
        ],
        progress={"gaps": ["交付物 report.md 未见文件"]},
    )
    scheduled: list[tuple] = []

    async def fake_ensure(run_id_, session_id_, folder="", auto_confirm=False):
        scheduled.append((run_id_, session_id_, folder))
        return None

    monkeypatch.setattr(api_server, "_ensure_run_task", fake_ensure)
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
    with TestClient(api_server.create_app()) as client:
        api_server._api_state["run_store"] = store
        api_server._api_state.pop("goal_store", None)
        resp = client.post(f"/goals/{goal['goal_id']}/resume")
        assert resp.status_code == 200
        data = resp.json()
        assert data["mode"] == "new_run"
        new_run_id = data["run_id"]
        assert new_run_id != run_id
        new_run = store.get_run(new_run_id)
        assert new_run["status"] == "queued"
        task = new_run["spec"]["task"]
        assert "继续完成上次未完成的任务" in task
        assert "[已完成] m1 检索" in task
        assert "交付物 report.md 未见文件" in task
        assert data["goal"]["run_id"] == new_run_id
        assert data["goal"]["resumed_count"] == 1
        assert scheduled and scheduled[0][0] == new_run_id


def test_goal_api_rejects_completed(tmp_path, monkeypatch):
    from entelechy import api_server

    store = RunStore(tmp_path / "api3.db")
    goals = GoalStore(tmp_path / "api3.db")
    goal = goals.upsert(session_id="s", run_id="r_done", goal="done", status="completed")
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
    with TestClient(api_server.create_app()) as client:
        api_server._api_state["run_store"] = store
        api_server._api_state.pop("goal_store", None)
        resp = client.post(f"/goals/{goal['goal_id']}/resume")
        assert resp.status_code == 409
        assert client.post("/goals/missing/resume").status_code == 404
