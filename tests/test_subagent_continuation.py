"""Continuable native sub-agent handles."""
from __future__ import annotations

import pytest

from entelechy.core.model_gateway import ModelResponse
from entelechy.core.native_subagent import continue_subagent, run_subagent
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner


class _Gateway:
    def __init__(self):
        self.calls = 0

    async def complete(self, messages, tools=None):
        self.calls += 1
        return ModelResponse(content=f"answer-{self.calls}")


class _Executor:
    registry = None


@pytest.mark.asyncio
async def test_subagent_handle_can_continue_with_history(tmp_path):
    store = RunStore(tmp_path / "sub.db")
    gateway = _Gateway()
    parent = NativeAgentRunner(
        store=store,
        gateway=gateway,
        executor=_Executor(),
        policy=AgentRuntimePolicy(
            enable_planning=False,
            enable_rubric_gate=False,
            enable_learning_loop=False,
            compress_at_tokens=0,
        ),
        context={"workspace": str(tmp_path), "workspace_trusted": True},
    )

    first = await run_subagent(
        parent, task="first task", name="researcher", max_iterations=3,
    )
    assert first["success"] is True
    assert first["answer"] == "answer-1"
    assert first["handle_id"].startswith("sub_")

    second = await continue_subagent(parent, first["handle_id"], "follow up")

    assert second["success"] is True
    assert second["continued"] is True
    assert second["answer"] == "answer-2"
    assert gateway.calls == 2
    handle = parent.context["_subagent_handles"][first["handle_id"]]
    assert [m["role"] for m in handle.history] == [
        "user", "assistant", "user", "assistant",
    ]
    assert handle.last_run_id == second["run_id"]


@pytest.mark.asyncio
async def test_continue_subagent_rejects_unknown_handle(tmp_path):
    parent = NativeAgentRunner(
        store=RunStore(tmp_path / "sub.db"),
        gateway=_Gateway(),
        executor=_Executor(),
        policy=AgentRuntimePolicy(enable_planning=False, enable_rubric_gate=False),
        context={"workspace": str(tmp_path)},
    )
    result = await continue_subagent(parent, "sub_missing", "hello")
    assert result["success"] is False
    assert "未找到" in result["error"]
