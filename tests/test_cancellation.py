"""Cancellation propagation tests for long-running tools."""
from __future__ import annotations

import asyncio
import time

import pytest

from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import ToolCall


@pytest.mark.asyncio
async def test_shell_execute_stops_on_cancel_event(tmp_path):
    from entelechy.core.sandbox_backend import resolve_sandbox_backend
    from entelechy.tools.shell import shell_execute

    if resolve_sandbox_backend(workspace=tmp_path).get("integrity") != "full":
        pytest.skip("no full OS sandbox in this environment")
    event = asyncio.Event()
    task = asyncio.create_task(shell_execute(
        "sleep 10", timeout=30,
        context={"workspace": str(tmp_path), "cancel_event": event},
    ))
    await asyncio.sleep(0.4)
    started = time.monotonic()
    event.set()
    result = await asyncio.wait_for(task, timeout=5)
    elapsed = time.monotonic() - started

    if result.get("error_code") == "sandbox_unavailable":
        pytest.skip("sandbox backend unavailable")
    assert result.get("cancelled") is True
    assert result["success"] is False
    assert elapsed < 2.0


class _Gateway:
    def __init__(self):
        self.calls = 0

    async def complete(self, messages, tools=None):
        self.calls += 1
        return ModelResponse(
            content="",
            tool_calls=[ToolCall(id="slow-call", name="slow_tool", arguments="{}")],
        )


class _SlowExecutor:
    def __init__(self):
        self.registry = None
        self.started = asyncio.Event()
        self.calls = 0

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls += 1
        self.started.set()
        await context["cancel_event"].wait()
        return ExecutionResult(True, {"cancelled": True}, tool_name, None)


@pytest.mark.asyncio
async def test_runner_cancellation_wakes_running_tool(tmp_path):
    store = RunStore(tmp_path / "cancel.db")
    store.create_run(
        run_id="cancel-tool-run", session_id="s1", spec={"task": "slow"},
    )
    executor = _SlowExecutor()
    gateway = _Gateway()
    runner = NativeAgentRunner(
        store=store,
        gateway=gateway,
        executor=executor,
        policy=AgentRuntimePolicy(
            enable_planning=False,
            enable_rubric_gate=False,
            enable_learning_loop=False,
            compress_at_tokens=0,
        ),
        context={"workspace": str(tmp_path), "workspace_trusted": True},
    )

    task = asyncio.create_task(
        runner.run("cancel this", session_id="s1", run_id="cancel-tool-run")
    )
    await asyncio.wait_for(executor.started.wait(), timeout=2)
    store.cancel_run("cancel-tool-run", reason="test_cancel")
    result = await asyncio.wait_for(task, timeout=5)

    assert result.status == "cancelled"
    assert executor.calls == 1
    assert gateway.calls == 1
