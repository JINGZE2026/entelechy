"""Harness v2 per-task tool packs across CLI, task, subagent and background paths."""
from __future__ import annotations

import json

import pytest

import entelechy.core.native_agent as native_agent_module
import entelechy.core.native_task as native_task_module
from entelechy.config import AgentConfig
from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.native_agent import NativeAgent
from entelechy.core.native_subagent import run_subagent
from entelechy.core.native_task import run_native_task
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.runner_prompt import DEFAULT_RUNNER_SYSTEM_PROMPT
from entelechy.core.session_runtime import (
    NativeAgentAdapter,
    NativeBackgroundAgent,
    NativeSessionRuntime,
    run_native_task_once,
)
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry

DATA_GUIDANCE = "数据分析工作流"


class RecordingGateway:
    def __init__(self, content: str = "ok") -> None:
        self.content = content
        self.calls: list[dict[str, object]] = []

    async def complete(self, messages, tools=None, **kwargs):
        self.calls.append({"messages": list(messages), "tools": list(tools or [])})
        return ModelResponse(content=self.content)

    def runner_call(self) -> dict[str, object]:
        for call in self.calls:
            messages = call["messages"]
            if any(getattr(m, "role", "") == "system" for m in messages):
                return call
        return self.calls[0]

    def system_prompt(self) -> str:
        messages = self.runner_call()["messages"]
        return str(next(m for m in messages if getattr(m, "role", "") == "system").content)

    def tool_names(self) -> list[str]:
        return [s["function"]["name"] for s in self.runner_call()["tools"]]


def _builtin_registry() -> ToolRegistry:
    registry = ToolRegistry(AgentConfig().tools)
    register_builtin_tools(registry)
    return registry


class BuiltinExecutor:
    def __init__(self) -> None:
        self.registry = _builtin_registry()
        self.config = None
        self.sandbox = None
        self.calls: list[tuple[str, dict]] = []

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls.append((tool_name, arguments))
        return ExecutionResult(True, {"ok": True}, tool_name, None)


def _config(tmp_path) -> AgentConfig:
    cfg = AgentConfig(
        workspace=str(tmp_path),
        memory={"db_path": str(tmp_path / "runs.db")},
        llm={"api_key": "dummy"},
    )
    cfg.enable_task_planning = False
    cfg.enable_quality_rubric = False
    cfg.max_react_iterations = 3
    cfg.max_tool_calls = 6
    return cfg


def _capture_create_runner(monkeypatch) -> dict:
    from entelechy.core import kernel

    captured: dict = {}
    original = kernel.create_runner

    def _spy(services, **kwargs):
        captured.update(kwargs)
        return original(services, **kwargs)

    monkeypatch.setattr(kernel, "create_runner", _spy)
    return captured


@pytest.mark.asyncio
async def test_cli_native_agent_applies_v2_pack(tmp_path, monkeypatch):
    cfg = _config(tmp_path)
    agent = NativeAgent(cfg)
    gateway = RecordingGateway("cli v2 answer")
    agent.llm = gateway
    captured: dict = {}

    class CapturingRunner(NativeAgentRunner):
        def __init__(self, **kwargs):
            captured.update(kwargs)
            super().__init__(**kwargs)

    monkeypatch.setattr(native_agent_module, "NativeAgentRunner", CapturingRunner)
    result = await agent.run("分析csv数据")
    assert result.answer == "cli v2 answer"
    assert captured["context"]["v2_task_pack"] is True
    assert captured["context"]["task_type"] == "data"
    assert DATA_GUIDANCE in captured["system_prompt"]
    assert DATA_GUIDANCE in gateway.system_prompt()
    names = set(gateway.tool_names())
    assert "analyze_spreadsheet" in names
    assert "screen_capture" not in names
    schemas = gateway.runner_call()["tools"]
    assert all(len(str(s["function"].get("description") or "")) <= 260 for s in schemas)
    await agent.close()


@pytest.mark.asyncio
async def test_run_native_task_applies_v2_pack_with_custom_and_default_prompt(tmp_path, monkeypatch):
    cfg = _config(tmp_path)
    captured: dict = {}

    class CapturingRunner(NativeAgentRunner):
        def __init__(self, **kwargs):
            captured.update(kwargs)
            super().__init__(**kwargs)

    monkeypatch.setattr(native_task_module, "NativeAgentRunner", CapturingRunner)
    gateway = RecordingGateway("task v2 answer")
    result = await run_native_task(
        cfg, "分析csv数据", system_prompt="CUSTOM BASE", gateway=gateway,
        max_iterations=2, max_tool_calls=4,
    )
    assert result.answer == "task v2 answer"
    assert captured["context"]["v2_task_pack"] is True
    assert captured["context"]["task_type"] == "data"
    assert captured["system_prompt"].startswith("CUSTOM BASE")
    assert DATA_GUIDANCE in captured["system_prompt"]
    names = set(gateway.tool_names())
    assert "analyze_spreadsheet" in names and "screen_capture" not in names

    gateway2 = RecordingGateway("task v2 default")
    result2 = await run_native_task(
        cfg, "分析csv数据", gateway=gateway2, max_iterations=2, max_tool_calls=4,
    )
    assert result2.answer == "task v2 default"
    assert captured["system_prompt"].startswith(DEFAULT_RUNNER_SYSTEM_PROMPT)
    assert DATA_GUIDANCE in captured["system_prompt"]
    assert DATA_GUIDANCE in gateway2.system_prompt()


@pytest.mark.asyncio
async def test_subagent_inherits_v2_pack_and_keeps_allowlist_authoritative(tmp_path):
    gateway = RecordingGateway("sub v2 answer")
    parent = NativeAgentRunner(
        store=RunStore(tmp_path / "runs.db"),
        gateway=gateway,
        executor=BuiltinExecutor(),
        policy=AgentRuntimePolicy(
            enable_planning=False, enable_rubric_gate=False,
            enable_learning_loop=False, max_iterations=4, max_tool_calls=10,
        ),
        context={
            "workspace": str(tmp_path),
            "session_id": "parent-v2",
            "v2_task_pack": True,
            "task_type": "data",
        },
    )
    result = await run_subagent(parent, task="分析csv", name="analyst", tools=["file_read"])
    assert result["success"] is True
    handle = parent.context["_subagent_handles"][result["handle_id"]]
    assert handle.runner.context["v2_task_pack"] is True
    assert handle.runner.context["task_type"] == "data"
    assert DATA_GUIDANCE in handle.runner.system_prompt
    assert gateway.tool_names() == ["file_read"]


@pytest.mark.asyncio
async def test_subagent_v2_infers_task_type_when_parent_lacks_it(tmp_path):
    gateway = RecordingGateway("sub inferred answer")
    parent = NativeAgentRunner(
        store=RunStore(tmp_path / "runs.db"),
        gateway=gateway,
        executor=BuiltinExecutor(),
        policy=AgentRuntimePolicy(
            enable_planning=False, enable_rubric_gate=False,
            enable_learning_loop=False, max_iterations=4, max_tool_calls=10,
        ),
        context={"workspace": str(tmp_path), "session_id": "parent-v2", "v2_task_pack": True},
    )
    result = await run_subagent(parent, task="分析csv", name="analyst")
    assert result["success"] is True
    handle = parent.context["_subagent_handles"][result["handle_id"]]
    assert handle.runner.context["v2_task_pack"] is True
    assert handle.runner.context["task_type"] == "data"
    assert DATA_GUIDANCE in handle.runner.system_prompt
    assert "analyze_spreadsheet" in gateway.tool_names()


@pytest.mark.asyncio
async def test_subagent_without_v2_parent_stays_legacy(tmp_path):
    class _Registry:
        def to_openai_functions(self, profile=None):
            return [
                {"type": "function", "function": {
                    "name": n, "description": n,
                    "parameters": {"type": "object", "properties": {}},
                }}
                for n in ("file_read", "secret_tool")
            ]

        def get(self, name):
            return {"name": name} if name in {"file_read", "secret_tool"} else None

    class _Executor:
        def __init__(self):
            self.registry = _Registry()
            self.config = None
            self.sandbox = None

        async def execute_tool(self, tool_name, arguments, context=None):
            return ExecutionResult(True, {"ok": True}, tool_name, None)

    gateway = RecordingGateway("sub legacy answer")
    parent = NativeAgentRunner(
        store=RunStore(tmp_path / "runs.db"),
        gateway=gateway,
        executor=_Executor(),
        policy=AgentRuntimePolicy(
            enable_planning=False, enable_rubric_gate=False,
            enable_learning_loop=False, max_iterations=4, max_tool_calls=10,
        ),
        context={"workspace": str(tmp_path), "session_id": "parent-legacy"},
    )
    result = await run_subagent(parent, task="分析csv", name="probe", tools=["file_read"])
    assert result["success"] is True
    handle = parent.context["_subagent_handles"][result["handle_id"]]
    assert "v2_task_pack" not in handle.runner.context
    assert DATA_GUIDANCE not in handle.runner.system_prompt
    assert gateway.tool_names() == ["file_read"]


@pytest.mark.asyncio
async def test_background_agent_stream_applies_v2_pack(tmp_path, monkeypatch):
    cfg = _config(tmp_path)
    gateway = RecordingGateway("bg v2 answer")
    runtime = NativeSessionRuntime(
        session_id="bg-v2", config=cfg, llm=gateway,
        executor=BuiltinExecutor(), registry=_builtin_registry(),
        session_workspace=str(tmp_path),
    )
    captured = _capture_create_runner(monkeypatch)
    agent = NativeBackgroundAgent(cfg, runtime=runtime, session_id="bg-v2")
    lines = [json.loads(line) async for line in agent.run_stream("分析csv数据")]
    answer = next(item for item in lines if item.get("type") == "answer")
    assert answer["content"] == "bg v2 answer"
    assert captured["context"]["v2_task_pack"] is True
    assert captured["context"]["task_type"] == "data"
    assert captured["system_prompt"].startswith(DEFAULT_RUNNER_SYSTEM_PROMPT)
    assert DATA_GUIDANCE in captured["system_prompt"]
    assert DATA_GUIDANCE in gateway.system_prompt()
    assert "analyze_spreadsheet" in gateway.tool_names()
    await agent.close()


@pytest.mark.asyncio
async def test_automation_adapter_applies_v2_pack(tmp_path, monkeypatch):
    cfg = _config(tmp_path)
    gateway = RecordingGateway("auto v2 answer")
    runtime = NativeSessionRuntime(
        session_id="auto-v2", config=cfg, llm=gateway,
        executor=BuiltinExecutor(), registry=_builtin_registry(),
        session_workspace=str(tmp_path),
    )
    captured = _capture_create_runner(monkeypatch)
    adapter = NativeAgentAdapter(cfg, runtime=runtime, session_id="auto-v2")
    result = await adapter.run("分析csv数据")
    assert result.answer == "auto v2 answer"
    assert captured["context"]["v2_task_pack"] is True
    assert captured["context"]["task_type"] == "data"
    assert captured["system_prompt"].startswith(DEFAULT_RUNNER_SYSTEM_PROMPT)
    assert DATA_GUIDANCE in captured["system_prompt"]
    assert DATA_GUIDANCE in gateway.system_prompt()
    assert "analyze_spreadsheet" in gateway.tool_names()


@pytest.mark.asyncio
async def test_run_native_task_once_applies_v2_pack(tmp_path, monkeypatch):
    from entelechy.core import session_runtime

    cfg = _config(tmp_path)
    gateway = RecordingGateway("once v2 answer")
    runtime = NativeSessionRuntime(
        session_id="once-v2", config=cfg, llm=gateway,
        executor=BuiltinExecutor(), registry=_builtin_registry(),
        session_workspace=str(tmp_path),
    )
    monkeypatch.setattr(session_runtime, "build_native_runtime", lambda *a, **k: runtime)
    captured = _capture_create_runner(monkeypatch)
    result = await run_native_task_once(cfg, task="分析csv数据", session_id="once-v2")
    assert result.answer == "once v2 answer"
    assert captured["context"]["v2_task_pack"] is True
    assert captured["context"]["task_type"] == "data"
    assert captured["system_prompt"].startswith(DEFAULT_RUNNER_SYSTEM_PROMPT)
    assert DATA_GUIDANCE in captured["system_prompt"]
    assert DATA_GUIDANCE in gateway.system_prompt()
    assert "analyze_spreadsheet" in gateway.tool_names()
