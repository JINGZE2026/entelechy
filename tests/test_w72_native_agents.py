"""W72 / P1-4 原生子代理、后台作业、共享任务板。"""
from __future__ import annotations

import asyncio
import json

import pytest

from entelechy.config import AgentConfig
from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse, ToolCall
from entelechy.core.native_jobs import NativeJobManager
from entelechy.core.native_subagent import AllowlistExecutor, run_subagent
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.task_board import SharedTaskBoard
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry


class _Registry:
    def to_openai_functions(self, profile=None):
        return [
            {"type": "function", "function": {"name": n, "description": n, "parameters": {"type": "object", "properties": {}}}}
            for n in ("file_read", "secret_tool", "delegate_task", "spawn_job", "job_status", "task_board")
        ]

    def get(self, name):
        return {"name": name} if name in {"file_read", "secret_tool"} else None


class FakeExecutor:
    def __init__(self):
        self.registry = _Registry()
        self.calls = []
        self.config = None
        self.sandbox = None

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls.append((tool_name, arguments))
        return ExecutionResult(True, {"tool": tool_name, "ok": True}, tool_name, None)


class ScriptedGateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.messages_seen = []

    async def complete(self, messages, tools=None, **kwargs):
        self.messages_seen.append(list(messages))
        if self.responses:
            return self.responses.pop(0)
        return ModelResponse(content="默认结论")


def _runner(tmp_path, gateway, executor=None, **ctx):
    store = RunStore(tmp_path / "runs.db")
    context = {"workspace": str(tmp_path), "session_id": "parent-sess"}
    context.update(ctx)
    runner = NativeAgentRunner(
        store=store, gateway=gateway, executor=executor or FakeExecutor(),
        policy=AgentRuntimePolicy(
            enable_planning=False, enable_rubric_gate=False, enable_learning_loop=False,
            max_iterations=6, max_tool_calls=15,
        ),
        context=context,
    )
    return runner, store


@pytest.mark.asyncio
async def test_run_subagent_isolated_context_and_parent_event(tmp_path):
    gateway = ScriptedGateway([ModelResponse(content="1) 发现：A\n2) 产物：report.md")])
    parent, store = _runner(tmp_path, gateway)
    parent_run = store.create_run(session_id="parent-sess", spec={"task": "parent"})
    store.claim_run(parent_run["run_id"], "w1")
    parent._active_run = (parent_run["run_id"], "fence")

    result = await run_subagent(parent, task="调研 A 主题", name="researcher")
    assert result["success"] is True
    assert result["answer"].startswith("1) 发现：A")
    assert ":sub:researcher:" in result["session_id"]
    # independent run/session in the same store
    sub_runs = store.list_runs(session_id=result["session_id"])
    assert len(sub_runs) == 1 and sub_runs[0]["run_id"] == result["run_id"]
    assert [m["role"] for m in store.get_transcript(result["run_id"])] == ["user", "assistant"]
    events = store.get_events(parent_run["run_id"], limit=100)
    sub_events = [e for e in events if e["type"] == "run.subagent"]
    assert sub_events and sub_events[0]["payload"]["name"] == "researcher"


@pytest.mark.asyncio
async def test_allowlist_executor_blocks_and_allows(tmp_path):
    base = FakeExecutor()
    wrapped = AllowlistExecutor(base, ["file_read"])
    assert [f["function"]["name"] for f in wrapped.registry.to_openai_functions()] == ["file_read"]
    denied = await wrapped.execute_tool("secret_tool", {})
    assert denied.success is False and "白名单" in denied.error
    assert base.calls == []
    ok = await wrapped.execute_tool("file_read", {"path": "a"})
    assert ok.success is True and base.calls == [("file_read", {"path": "a"})]
    assert wrapped.classify_call("secret_tool", {})["allowed"] is False


@pytest.mark.asyncio
async def test_subagent_cannot_call_tool_outside_allowlist(tmp_path):
    bad_call = ToolCall(id="c1", name="secret_tool", arguments=json.dumps({"k": "v"}))
    gateway = ScriptedGateway([ModelResponse(content="", tool_calls=[bad_call]), ModelResponse(content="最终结论")])
    parent, _store = _runner(tmp_path, gateway)
    result = await run_subagent(parent, task="试试越权", name="probe", tools=["file_read"])
    assert result["success"] is True and result["answer"] == "最终结论"
    assert parent.executor.calls == []  # never reached the base executor
    # the model saw a tool error rather than a successful result
    second_prompt = gateway.messages_seen[1]
    assert any(str(m.role) == "tool" and "白名单" in str(m.content) for m in second_prompt)


@pytest.mark.asyncio
async def test_delegate_task_tool_handler(tmp_path):
    gateway = ScriptedGateway([ModelResponse(content="子代理完成")])
    parent, _store = _runner(tmp_path, gateway)
    registry = ToolRegistry(AgentConfig().tools)
    register_builtin_tools(registry)
    handler = registry.get("delegate_task").handler
    result = await handler(task="子任务", name="helper", context={"_runner": parent, "session_id": "s1"})
    assert result["success"] is True and result["answer"] == "子代理完成"


@pytest.mark.asyncio
async def test_parallel_solve_uses_native_subagents(tmp_path):
    gateway = ScriptedGateway([ModelResponse(content="A结论"), ModelResponse(content="B结论")])
    parent, store = _runner(tmp_path, gateway)
    registry = ToolRegistry(AgentConfig().tools)
    register_builtin_tools(registry)
    handler = registry.get("parallel_solve").handler
    roles = [
        {"name": "researcher", "system": "调研", "task": "找事实"},
        {"name": "analyst", "system": "分析", "task": "做推理"},
    ]
    result = await handler(task="分析市场", roles=roles, context={"_runner": parent})
    assert result["engine"] == "native"
    assert len(result["sub_results"]) == 2 and all(s["ok"] for s in result["sub_results"])
    assert "A结论" in result["synthesis"] and "B结论" in result["synthesis"]
    sub_runs = [r for r in store.list_runs() if ":sub:" in str(r.get("session_id") or "")]
    assert len(sub_runs) == 2


def test_swarm_run_endpoint_uses_native_engine(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from entelechy import api_server
    from entelechy.core.session_runtime import NativeSessionRuntime

    class Registry:
        def to_openai_functions(self, profile=None):
            return []

        def get(self, name):
            return None

    class Executor:
        registry = Registry()
        sandbox = None

        async def execute_tool(self, tool_name, arguments, context=None):
            return ExecutionResult(True, {}, tool_name, None)

    gateway = ScriptedGateway([ModelResponse(content="原生角色A"), ModelResponse(content="原生角色B")])
    cfg = AgentConfig()
    cfg.enable_task_planning = False
    cfg.enable_quality_rubric = False
    runtime = NativeSessionRuntime(
        session_id="swarm-api", config=cfg, llm=gateway, executor=Executor(),
        registry=Registry(), session_workspace=str(tmp_path),
    )
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
    monkeypatch.setattr(api_server, "_get_native_runtime", lambda sid, folder="": runtime)
    with TestClient(api_server.create_app()) as client:
        api_server._api_state["run_store"] = RunStore(tmp_path / "swarm.db")
        resp = client.post("/swarm/run", json={
            "task": "分析市场",
            "roles": [
                {"name": "researcher", "task": "找事实"},
                {"name": "analyst", "task": "做推理"},
            ],
        })
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["engine"] == "native" and body["success"] is True
        assert len(body["sub_results"]) == 2
        assert "原生角色A" in body["synthesis"] and "原生角色B" in body["synthesis"]


@pytest.mark.asyncio
async def test_native_job_manager_lifecycle_and_persistence(tmp_path):
    class SlowGateway(ScriptedGateway):
        async def complete(self, messages, tools=None, **kwargs):
            if self.responses and self.responses[0] == "__slow__":
                self.responses.pop(0)
                await asyncio.sleep(0.05)
                return ModelResponse(content="slow done")
            return await super().complete(messages, tools=tools, **kwargs)

    gateway = SlowGateway([ModelResponse(content="job finished answer"), "__slow__"])
    parent, _store = _runner(tmp_path, gateway)
    manager = NativeJobManager.for_db(tmp_path / "jobs.db")
    job = manager.submit(parent_runner=parent, title="每日摘要", prompt="总结今天的新闻", session_id="s-job")
    waited = await manager.wait(job["job_id"], timeout=5)
    assert waited["status"] == "succeeded"
    assert waited["result"] == "job finished answer"
    assert waited["iterations"] >= 1
    # new manager instance reads the same persisted row
    again = NativeJobManager.for_db(tmp_path / "jobs.db").get(job["job_id"])
    assert again is not None and again["status"] == "succeeded"
    listed = manager.list(session_id="s-job")
    assert [j["job_id"] for j in listed] == [job["job_id"]]

    slow = manager.submit(parent_runner=parent, title="可取消", prompt="slow task", session_id="s-job")
    await asyncio.sleep(0.01)
    assert await manager.cancel(slow["job_id"]) is True
    cancelled = manager.get(slow["job_id"])
    assert cancelled["status"] == "cancelled"


@pytest.mark.asyncio
async def test_spawn_job_and_job_status_tool_handlers(tmp_path):
    gateway = ScriptedGateway([ModelResponse(content="后台结果")])
    parent, _store = _runner(tmp_path, gateway)
    registry = ToolRegistry(AgentConfig().tools)
    register_builtin_tools(registry)
    spawn = registry.get("spawn_job").handler
    status = registry.get("job_status").handler
    ctx = {"_runner": parent, "session_id": "s-tool"}
    started = await spawn(title="后台任务", prompt="做点事", context=ctx)
    assert started["success"] is True
    job_id = started["job"]["job_id"]
    manager = NativeJobManager.for_db(parent.store.db_path)
    await manager.wait(job_id, timeout=5)
    polled = await status(job_id=job_id, context=ctx)
    assert polled["success"] is True and polled["job"]["status"] == "succeeded"
    assert polled["job"]["result"] == "后台结果"
    listed = await status(context=ctx)
    assert listed["success"] is True and listed["count"] == 1


def test_shared_task_board_and_tool(tmp_path):
    board = SharedTaskBoard(tmp_path / "board.db")
    task = board.add(title="调研来源", session_id="s1", detail="至少 5 条")
    assert task["status"] == "pending"
    claimed = board.claim(task["task_id"], "researcher")
    assert claimed["status"] == "in_progress" and claimed["owner"] == "researcher"
    done = board.complete(task["task_id"], detail="已附 6 条来源")
    assert done["status"] == "done" and "6 条" in done["detail"]
    assert len(board.list(session_id="s1", status="done")) == 1
    with pytest.raises(ValueError):
        board.add(title="x", status="bogus")

    gateway = ScriptedGateway([])
    parent, _store = _runner(tmp_path, gateway)
    registry = ToolRegistry(AgentConfig().tools)
    register_builtin_tools(registry)
    tool = registry.get("task_board").handler
    ctx = {"_runner": parent, "session_id": "s-board"}
    added = asyncio.run(tool(action="add", title="共享任务", context=ctx))
    assert added["success"] is True
    listed = asyncio.run(tool(action="list", context=ctx))
    assert listed["success"] is True and listed["count"] == 1
    tid = added["task"]["task_id"]
    claimed2 = asyncio.run(tool(action="claim", task_id=tid, owner="sub-1", context=ctx))
    assert claimed2["task"]["status"] == "in_progress"
    done2 = asyncio.run(tool(action="complete", task_id=tid, context=ctx))
    assert done2["task"]["status"] == "done"
