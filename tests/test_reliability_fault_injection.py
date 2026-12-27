"""E3: fault injection for background task timeout/retry and idempotent writeback."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace

import pytest

from entelechy.core.background_tasks import BackgroundTask, BackgroundTaskManager


class _Session:
    def __init__(self):
        self.messages: list[tuple] = []

    def add_message(self, session_id, role, content):
        self.messages.append((session_id, role, content))


async def _wait_for_state(task, state, timeout=3.0):
    async def _poll():
        while task.state != state:
            await asyncio.sleep(0.005)

    await asyncio.wait_for(_poll(), timeout)


@pytest.mark.asyncio
async def test_timeout_triggers_auto_retry_and_single_writeback():
    calls: list[str] = []
    session = _Session()

    class _Agent:
        def __init__(self, slow: bool):
            self.slow = slow

        async def run_stream(self, prompt):
            calls.append(prompt)
            if self.slow:
                await asyncio.sleep(2.0)
            yield '{"type":"answer","content":"recovered"}'

        async def close(self):
            return None

    async def factory():
        # first attempt times out, second succeeds
        return _Agent(slow=len(calls) == 0)

    manager = BackgroundTaskManager(
        agent_factory=factory, session_manager=session, max_concurrent=1,
        task_timeout=0.15, state_path=None,
    )
    manager._retry_base_delay = 0.01
    task = manager.spawn("s1", "long task", title="Timeout retry", max_retries=1)
    await _wait_for_state(task, "succeeded")
    assert len(calls) == 2
    assert task.attempts == 2
    assert len(session.messages) == 1
    assert "recovered" in session.messages[0][2]
    await manager.shutdown()


@pytest.mark.asyncio
async def test_pause_resume_and_duplicate_writeback_guard():
    calls: list[str] = []
    gate = asyncio.Event()
    session = _Session()

    class _Agent:
        async def run_stream(self, prompt):
            calls.append(prompt)
            while not gate.is_set():
                await asyncio.sleep(0.005)
            yield '{"type":"answer","content":"completed"}'

        async def close(self):
            return None

    async def factory():
        return _Agent()

    manager = BackgroundTaskManager(
        agent_factory=factory, session_manager=session, max_concurrent=1,
        task_timeout=2.0, state_path=None,
    )
    task = manager.spawn("s1", "pausable task", title="Pause test", max_retries=0)
    await _wait_for_state(task, "running")
    assert manager.pause(task.id) is True
    await _wait_for_state(task, "paused")
    assert manager.resume(task.id) is task
    gate.set()
    await _wait_for_state(task, "succeeded")
    assert len(calls) == 2
    assert len(session.messages) == 1

    # Replaying writeback for the same task must not duplicate side effects.
    manager._write_back(task, "completed")
    assert len(session.messages) == 1
    await manager.shutdown()


@pytest.mark.asyncio
async def test_dependency_failure_fails_fast_without_running_child():
    calls: list[str] = []

    class _Agent:
        async def run_stream(self, prompt):
            calls.append(prompt)
            if "parent fails" in prompt:
                raise RuntimeError("planned failure")
            yield '{"type":"answer","content":"child ran"}'

        async def close(self):
            return None

    async def factory():
        return _Agent()

    manager = BackgroundTaskManager(agent_factory=factory, max_concurrent=1, task_timeout=2.0)
    parent = manager.spawn("s1", "parent fails", max_retries=0)
    child = manager.spawn("s1", "child work", depends_on=[parent.id], max_retries=0)
    await _wait_for_state(child, "failed")
    assert "前置任务未完成" in (child.error or "")
    assert not any("child work" in c for c in calls)
    await manager.shutdown()
