"""P4: subagent orchestration hierarchy persistence and spawn propagation."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from entelechy.core import background_tasks as bg
from entelechy.core.background_tasks import BackgroundTaskManager, register_spawn_tool
from entelechy.tools.registry import ToolRegistry
from entelechy.config import AgentConfig


class _Agent:
    def __init__(self, calls):
        self.calls = calls

    async def run_stream(self, prompt):
        self.calls.append(prompt)
        yield '{"type":"answer","content":"done"}'

    async def close(self):
        return None


@pytest.mark.asyncio
async def test_spawn_links_parent_root_and_survives_restart(tmp_path):
    calls: list[str] = []

    async def factory():
        return _Agent(calls)

    state = tmp_path / "background_tasks.json"
    manager = BackgroundTaskManager(agent_factory=factory, state_path=state, task_timeout=2)
    root = manager.spawn("s1", "root prompt", title="Root", max_retries=0)
    child = manager.spawn("s1", "child prompt", title="Child", depth=1, parent_task_id=root.id, max_retries=0)
    grandchild = manager.spawn("s1", "grand prompt", title="Grand", depth=2, parent_task_id=child.id, max_retries=0)

    assert root.parent_task_id is None and root.root_task_id == root.id
    assert child.parent_task_id == root.id and child.root_task_id == root.id
    assert grandchild.parent_task_id == child.id and grandchild.root_task_id == root.id
    payload = root.to_dict()
    assert payload["parent_task_id"] is None and payload["root_task_id"] == root.id
    assert child.to_dict()["parent_task_id"] == root.id

    with pytest.raises(ValueError, match="父任务不存在"):
        manager.spawn("s1", "orphan", depth=1, parent_task_id="bgtask_missing")

    manager._persist()
    restored = BackgroundTaskManager(state_path=state)
    by_id = {task.id: task for task in restored.list_tasks()}
    assert by_id[root.id].root_task_id == root.id
    assert by_id[child.id].parent_task_id == root.id
    assert by_id[grandchild.id].parent_task_id == child.id
    assert by_id[grandchild.id].root_task_id == root.id
    await manager.shutdown()
    await restored.shutdown()


@pytest.mark.asyncio
async def test_spawn_tool_propagates_parent_from_agent_context(monkeypatch):
    calls: list[str] = []

    async def factory():
        return _Agent(calls)

    manager = BackgroundTaskManager(agent_factory=factory, max_concurrent=1, task_timeout=2)
    root = manager.spawn("s1", "root prompt", title="Root", max_retries=0)
    monkeypatch.setattr(bg, "get_manager", lambda: manager)

    registry = ToolRegistry(AgentConfig().tools)
    agent = SimpleNamespace(session_id="s1", registry=registry, background_task_id=root.id)
    register_spawn_tool(agent, depth=1)
    result = await registry.get("spawn_background_task").handler(title="Nested", prompt="nested work")
    assert result["success"] is True
    child = max(manager.list_tasks(), key=lambda t: t.created_at)
    assert child.parent_task_id == root.id
    assert child.root_task_id == root.id
    assert child.depth == 2
    await manager.shutdown()
