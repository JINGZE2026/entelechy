"""Regression coverage for the background task scheduler and controls."""

import asyncio

import pytest

from entelechy.core.background_tasks import BackgroundTaskManager
from entelechy.models.llm_adapter import Message, ToolCall


class _Agent:
    def __init__(self, calls, mode="success", gate=None):
        self.calls = calls
        self.mode = mode
        self.gate = gate

    async def run_stream(self, prompt):
        self.calls.append(prompt)
        if self.mode == "fail":
            raise RuntimeError("planned failure")
        if self.gate is not None:
            while not self.gate.is_set():
                await asyncio.sleep(0.001)
        yield '{"type":"answer","content":"done"}'

    async def close(self):
        return None


async def _wait_for_state(task, state, timeout=2):
    async def _poll():
        while task.state != state:
            await asyncio.sleep(0.005)

    await asyncio.wait_for(_poll(), timeout)


@pytest.mark.asyncio
async def test_priority_is_honored_for_burst_submission():
    calls = []
    async def factory():
        return _Agent(calls)
    manager = BackgroundTaskManager(
        agent_factory=factory, max_concurrent=1, task_timeout=2
    )
    low = manager.spawn("s", "low", priority=0, max_retries=0)
    high = manager.spawn("s", "high", priority=10, max_retries=0)
    await _wait_for_state(high, "succeeded")
    await _wait_for_state(low, "succeeded")
    assert calls == ["high", "low"]
    await manager.shutdown()


@pytest.mark.asyncio
async def test_dependency_blocks_until_parent_succeeds():
    calls = []
    async def factory():
        return _Agent(calls)
    manager = BackgroundTaskManager(agent_factory=factory, max_concurrent=1, task_timeout=2)
    parent = manager.spawn("s", "parent", max_retries=0)
    child = manager.spawn("s", "child", depends_on=[parent.id], max_retries=0)
    await _wait_for_state(child, "succeeded")
    assert calls[0] == "parent"
    assert calls[1].startswith("child")
    assert child.depends_on == [parent.id]
    await manager.shutdown()


@pytest.mark.asyncio
async def test_dependency_result_is_injected_into_child_prompt():
    prompts = []

    class Agent(_Agent):
        async def run_stream(self, prompt):
            prompts.append(prompt)
            self.calls.append(prompt)
            yield '{"type":"answer","content":"parent output"}'

    async def factory():
        return Agent([])

    manager = BackgroundTaskManager(agent_factory=factory, max_concurrent=1, task_timeout=2)
    parent = manager.spawn("s", "parent", max_retries=0)
    await _wait_for_state(parent, "succeeded")
    child = manager.spawn("s", "child", depends_on=[parent.id], max_retries=0)
    await _wait_for_state(child, "succeeded")
    assert "parent output" in prompts[-1]
    await manager.shutdown()


@pytest.mark.asyncio
async def test_dependency_failure_marks_child_failed():
    async def factory():
        return _Agent([], mode="fail")
    manager = BackgroundTaskManager(agent_factory=factory, max_concurrent=1, task_timeout=2)
    parent = manager.spawn("s", "parent", max_retries=0)
    child = manager.spawn("s", "child", depends_on=[parent.id], max_retries=0)
    await _wait_for_state(parent, "failed")
    await _wait_for_state(child, "failed")
    assert "前置任务未完成" in (child.error or "")
    await manager.shutdown()


@pytest.mark.asyncio
async def test_failed_task_retries_then_succeeds():
    calls = []
    attempts = {"work": 0}

    async def factory():
        attempts["work"] += 1
        return _Agent(calls, mode="fail" if attempts["work"] == 1 else "success")

    manager = BackgroundTaskManager(agent_factory=factory, task_timeout=2)
    manager._retry_base_delay = 0.001
    task = manager.spawn("s", "work", max_retries=1)
    await _wait_for_state(task, "succeeded")
    assert task.attempts == 2
    assert any(event.get("type") == "retry" for event in manager.replay(task.id))
    await manager.shutdown()


@pytest.mark.asyncio
async def test_failed_task_stops_at_retry_limit():
    async def factory():
        return _Agent([], mode="fail")

    manager = BackgroundTaskManager(agent_factory=factory, task_timeout=2)
    manager._retry_base_delay = 0.001
    task = manager.spawn("s", "work", max_retries=1)
    await _wait_for_state(task, "failed")
    await asyncio.sleep(0.02)
    assert task.attempts == 2
    assert task.state == "failed"
    await manager.shutdown()


@pytest.mark.asyncio
async def test_waiting_task_can_be_cancelled_without_false_failure():
    gate = asyncio.Event()
    async def factory():
        return _Agent([], gate=gate)
    manager = BackgroundTaskManager(
        agent_factory=factory, max_concurrent=1, task_timeout=2
    )
    first = manager.spawn("s", "first", max_retries=0)
    await _wait_for_state(first, "running")
    second = manager.spawn("s", "second", max_retries=0)
    await asyncio.sleep(0.01)
    assert manager.cancel(second.id) is True
    await asyncio.sleep(0.01)
    assert second.state == "cancelled"
    assert not any(e.get("type") == "error" for e in manager.replay(second.id))
    gate.set()
    await _wait_for_state(first, "succeeded")
    await manager.shutdown()


@pytest.mark.asyncio
async def test_running_task_can_pause_and_resume():
    gate = asyncio.Event()
    async def factory():
        return _Agent([], gate=gate)
    manager = BackgroundTaskManager(agent_factory=factory, task_timeout=2)
    task = manager.spawn("s", "pause me", max_retries=0)
    await _wait_for_state(task, "running")
    assert manager.pause(task.id) is True
    await _wait_for_state(task, "paused")
    assert manager.resume(task.id) is task
    gate.set()
    await _wait_for_state(task, "succeeded")
    states = [e.get("state") for e in manager.replay(task.id) if e.get("type") == "status"]
    assert "paused" in states
    await manager.shutdown()


@pytest.mark.asyncio
async def test_task_state_and_event_history_restore(tmp_path):
    state_path = tmp_path / "background_tasks.json"
    async def factory():
        return _Agent([])
    manager = BackgroundTaskManager(
        agent_factory=factory, state_path=state_path, task_timeout=2
    )
    task = manager.spawn("s", "persist me", max_retries=0)
    await _wait_for_state(task, "succeeded")
    restored = BackgroundTaskManager(state_path=state_path)
    loaded = restored.get(task.id)
    assert loaded is not None
    assert loaded.state == "succeeded"
    assert restored.replay(task.id)
    await manager.shutdown()
    await restored.shutdown()


@pytest.mark.asyncio
async def test_pause_resume_restores_agent_stream_checkpoint(tmp_path):
    """A paused tool stream resumes from the last valid message boundary."""
    gate = asyncio.Event()
    agents = []

    class CheckpointAgent:
        def __init__(self):
            self._conversation_history = []
            self._last_history_mode = None
            self.use_native_tools = True
            self._tool_result_cache = {}
            self._active_stream_task = None
            self._active_stream_messages = []
            self._active_stream_checkpoint_messages = []
            self.resumed = False
            agents.append(self)

        async def run_stream(self, prompt):
            if self._active_stream_task == prompt and self._active_stream_messages:
                self.resumed = True
                yield '{"type":"answer","content":"resumed"}'
                return
            self._active_stream_task = prompt
            self._active_stream_messages = [
                Message(role="system", content="system"),
                Message(role="user", content=prompt),
                Message(
                    role="assistant",
                    content="",
                    tool_calls=[ToolCall(id="call-1", name="probe", arguments="{}")],
                ),
            ]
            # The stable checkpoint excludes the in-flight assistant batch.
            self._active_stream_checkpoint_messages = list(self._active_stream_messages[:2])
            yield '{"type":"observation","content":"completed once"}'
            await gate.wait()

        async def close(self):
            return None

    async def factory():
        return CheckpointAgent()

    manager = BackgroundTaskManager(
        agent_factory=factory,
        state_path=tmp_path / "tasks.json",
        task_timeout=2,
    )
    task = manager.spawn("s", "resume me", max_retries=0)
    await _wait_for_state(task, "running")
    for _ in range(100):
        if task.checkpoint_id:
            break
        await asyncio.sleep(0.005)
    assert task.checkpoint_id
    assert manager.pause(task.id) is True
    await _wait_for_state(task, "paused")
    assert task.checkpoint_id
    manager.resume(task.id)
    await _wait_for_state(task, "succeeded")
    assert len(agents) >= 2
    assert agents[-1].resumed is True
    assert task.result == "resumed"
    await manager.shutdown()
