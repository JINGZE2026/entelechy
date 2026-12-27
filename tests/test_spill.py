"""Large tool results are spilled to private workspace files."""
from __future__ import annotations

import json
import os

import pytest

from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.spill import SpillStore
from entelechy.models.llm_adapter import ToolCall


def test_spill_store_is_private_and_contains_no_traversal(tmp_path):
    store = SpillStore(tmp_path)
    ref = store.save_text("session-a", "full result", suggested_name="../../evil.txt")

    path = ref["path"]
    assert os.path.commonpath([path, str(tmp_path)]) == str(tmp_path.resolve())
    assert ".." not in os.path.basename(path)
    assert os.stat(path).st_mode & 0o777 == 0o600
    assert store.load_text(path) == "full result"


class _Gateway:
    def __init__(self):
        self.calls = 0

    async def complete(self, messages, tools=None):
        self.calls += 1
        if self.calls == 1:
            return ModelResponse(
                content="",
                tool_calls=[ToolCall(id="big-1", name="big_tool", arguments="{}")],
            )
        return ModelResponse(content="done")


class _BigExecutor:
    registry = None

    async def execute_tool(self, tool_name, arguments, context=None):
        return ExecutionResult(
            True, {"success": True, "blob": "x" * 50000}, tool_name, None
        )


@pytest.mark.asyncio
async def test_runner_spills_large_tool_result_and_keeps_locator(tmp_path):
    store = RunStore(tmp_path / "spill.db")
    runner = NativeAgentRunner(
        store=store,
        gateway=_Gateway(),
        executor=_BigExecutor(),
        policy=AgentRuntimePolicy(
            enable_planning=False,
            enable_rubric_gate=False,
            enable_learning_loop=False,
            compress_at_tokens=0,
            result_token_budget=30,
        ),
        context={"workspace": str(tmp_path), "workspace_trusted": True},
    )

    result = await runner.run("use the big tool", session_id="spill-test")
    transcript = store.get_transcript(result.run_id)
    tool_messages = [m for m in transcript if m.get("role") == "tool"]
    spill_files = [
        p for p in (tmp_path / ".entelechy" / "spill").rglob("*") if p.is_file()
    ]

    assert result.status == "succeeded"
    assert tool_messages
    assert "完整工具结果已保存到" in tool_messages[0]["content"]
    assert spill_files
    assert json.loads(spill_files[0].read_text(encoding="utf-8"))["blob"].startswith("x")
    assert os.stat(spill_files[0]).st_mode & 0o777 == 0o600
