"""W71 / P0-1 内核 seam 化与 legacy 切流：协议校验、kernel 组装、默认路径不再建 ReActAgent。"""
from __future__ import annotations

import types

import pytest
from fastapi.testclient import TestClient

from entelechy.config import AgentConfig
from entelechy.core.executor import ExecutionResult
from entelechy.core.kernel import (
    KernelServices,
    NativeAgentLoop,
    build_kernel_services,
    create_runner,
)
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.session_runtime import NativeSessionRuntime, native_chat_reply


class _Registry:
    def to_openai_functions(self, profile=None):
        return [{"type": "function", "function": {
            "name": "demo", "description": "d", "parameters": {"type": "object", "properties": {}},
        }}]

    def get(self, name):
        return None


class FakeGateway:
    def __init__(self, content="ok"):
        self.content = content
        self.messages_seen = []
        self.calls = 0

    async def complete(self, messages, tools=None, **kwargs):
        self.messages_seen.append(list(messages))
        self.calls += 1
        return ModelResponse(content=self.content)


class FakeExecutor:
    def __init__(self):
        self.registry = _Registry()
        self.calls = []
        self.sandbox = None

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls.append((tool_name, arguments))
        return ExecutionResult(True, {"ok": True}, tool_name, None)


def _no_gates_kwargs(tmp_path):
    return dict(
        policy=AgentRuntimePolicy(enable_planning=False, enable_rubric_gate=False),
        context={"workspace": str(tmp_path)},
    )


def test_kernel_services_validate_accepts_real_components(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    services = build_kernel_services(
        store=store, gateway=FakeGateway(), executor=FakeExecutor(),
    )
    assert isinstance(services, KernelServices)
    assert services.validate() == []
    assert services.isolation_report()["integrity"] == "unknown"  # no sandbox attached


def test_kernel_services_validation_rejects_broken_components(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    bad_gateway = object()
    issues = KernelServices(gateway=bad_gateway, executor=FakeExecutor(), store=store).validate()
    assert any("gateway" in i for i in issues)
    with pytest.raises(TypeError):
        build_kernel_services(store=object(), gateway=FakeGateway(), executor=FakeExecutor())


def test_kernel_services_policy_resolver_port(tmp_path):
    class FakePolicy:
        def resolve(self, tool_name, arguments, context=None, permission_manager=None):
            return {"allowed": True}

    store = RunStore(tmp_path / "runs.db")
    policy = FakePolicy()
    services = build_kernel_services(
        store=store, gateway=FakeGateway(), executor=FakeExecutor(),
        policy_resolver=policy,
    )
    assert services.validate() == []
    assert services.policy_resolver is policy

    executor = FakeExecutor()
    executor.policy_resolver = policy
    inferred = build_kernel_services(store=store, gateway=FakeGateway(), executor=executor)
    assert inferred.policy_resolver is policy

    bad = KernelServices(
        gateway=FakeGateway(), executor=FakeExecutor(), store=store,
        policy_resolver=object(),
    )
    assert any("policy_resolver" in issue for issue in bad.validate())


@pytest.mark.asyncio
async def test_create_runner_and_loop_run_through_kernel(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    gateway = FakeGateway("kernel-answer")
    services = build_kernel_services(store=store, gateway=gateway, executor=FakeExecutor())
    runner = create_runner(services, **_no_gates_kwargs(tmp_path))
    assert isinstance(runner, NativeAgentRunner)
    assert runner.kernel is services
    result = await runner.run("你好", session_id="s-k1")
    assert result.status == "succeeded" and result.answer == "kernel-answer"

    loop = NativeAgentLoop(services, **_no_gates_kwargs(tmp_path))
    result2 = await loop.run("再来一次", session_id="s-k2")
    assert result2.status == "succeeded" and result2.answer == "kernel-answer"
    # derived messages came from the event log through the SessionStorePort seam
    assert [m["role"] for m in store.derive_messages(result2.run_id)] == ["user", "assistant"]


@pytest.mark.asyncio
async def test_native_chat_reply_uses_gateway(tmp_path):
    gateway = FakeGateway("native-chat-reply")
    runtime = NativeSessionRuntime(
        session_id="s-c", config=AgentConfig(), llm=gateway,
        executor=FakeExecutor(), registry=_Registry(), session_workspace=str(tmp_path),
    )
    reply = await native_chat_reply(
        runtime, "最近怎么样", history=[{"role": "user", "content": "你好"}, {"role": "assistant", "content": "你好！"}]
    )
    assert reply == "native-chat-reply"
    sent = gateway.messages_seen[0]
    assert any(m.role == "user" and "最近怎么样" in str(m.content) for m in sent)


def test_chat_endpoint_cutover_avoids_react_agent(tmp_path, monkeypatch):
    from entelechy import api_server

    gateway = FakeGateway("native-chat-answer")
    runtime = NativeSessionRuntime(
        session_id="any", config=AgentConfig(), llm=gateway,
        executor=FakeExecutor(), registry=_Registry(), session_workspace=str(tmp_path),
    )
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
    monkeypatch.setattr(api_server, "_get_native_runtime", lambda sid, folder="": runtime)
    with TestClient(api_server.create_app()) as client:
        api_server._api_state.setdefault("agents", {})
        resp = client.post("/chat", json={"message": "你好", "stream": False})
        assert resp.status_code == 200, resp.text
        assert resp.json()["answer"] == "native-chat-answer"
        sid = resp.json()["session_id"]
        assert sid not in api_server._api_state["agents"]  # no legacy ReActAgent created


def test_task_endpoint_cutover_runs_native_runner(tmp_path, monkeypatch):
    from entelechy import api_server

    store = RunStore(tmp_path / "api.db")
    cfg = AgentConfig()
    cfg.enable_task_planning = False
    cfg.enable_quality_rubric = False
    gateway = FakeGateway("native-task-answer")
    runtime = NativeSessionRuntime(
        session_id="any", config=cfg, llm=gateway,
        executor=FakeExecutor(), registry=_Registry(), session_workspace=str(tmp_path),
    )
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
    monkeypatch.setattr(api_server, "_get_native_runtime", lambda sid, folder="": runtime)
    with TestClient(api_server.create_app()) as client:
        api_server._api_state["run_store"] = store
        api_server._api_state.setdefault("agents", {})
        api_server._api_state.pop("native_runtimes", None)
        resp = client.post("/task", json={"task": "做一件事", "session_id": "native-task-sid"})
        assert resp.status_code == 200, resp.text
        data = resp.json()
        assert data["answer"] == "native-task-answer"
        assert data["iterations"] >= 1
        assert "native-task-sid" not in api_server._api_state["agents"]
        # a canonical run was created and succeeded with event-sourced messages
        runs = store.list_runs(session_id="native-task-sid")
        assert runs and runs[0]["status"] == "succeeded"
        assert [m["role"] for m in store.derive_messages(runs[0]["run_id"])] == ["user", "assistant"]


def test_build_runner_for_run_returns_kernel_backed_runner(tmp_path, monkeypatch):
    from entelechy import api_server

    store = RunStore(tmp_path / "api.db")
    cfg = AgentConfig()
    cfg.enable_task_planning = False
    cfg.enable_quality_rubric = False
    runtime = NativeSessionRuntime(
        session_id="native-run", config=cfg, llm=FakeGateway(),
        executor=FakeExecutor(), registry=_Registry(), session_workspace=str(tmp_path),
    )
    monkeypatch.setattr(api_server, "_get_native_runtime", lambda sid, folder="": runtime)
    run = store.create_run(
        session_id="native-run", kind="native_agent", spec={"task": "demo", "folder": str(tmp_path)}
    )
    api_server._api_state["run_store"] = store
    api_server._api_state.setdefault("agents", {}).pop("native-run", None)
    runner = api_server._build_runner_for_run(run["run_id"], "native-run", folder=str(tmp_path))
    assert isinstance(runner, NativeAgentRunner)
    assert isinstance(runner.kernel, KernelServices)


@pytest.mark.asyncio
async def test_automation_adapter_runs_native_kernel(tmp_path, monkeypatch):
    from entelechy import api_server
    from entelechy.core import session_runtime

    cfg = AgentConfig()
    cfg.memory.db_path = str(tmp_path / "automation.db")
    cfg.enable_task_planning = False
    cfg.enable_quality_rubric = False
    runtime = NativeSessionRuntime(
        session_id="auto", config=cfg, llm=FakeGateway("automation-answer"),
        executor=FakeExecutor(), registry=_Registry(), session_workspace=str(tmp_path),
    )
    monkeypatch.setattr(session_runtime, "build_native_runtime", lambda *a, **k: runtime)
    api_server._api_state["config"] = cfg
    adapter = await api_server._automation_agent_factory("跑个自动化")
    assert adapter.__class__.__name__ == "NativeAgentAdapter"
    result = await adapter.run("总结今日新闻")
    assert result.answer == "automation-answer"
    await adapter.close()
