"""Reliability regressions for task cancellation, timeout, and retry."""

from __future__ import annotations

import asyncio

import pytest

from entelechy.core.result import AgentResult
from entelechy.core.task_engine import (
    StepStatus,
    Task,
    TaskEngine,
    TaskStatus,
    TaskStep,
)


class _Agent:
    use_native_tools = False

    def __init__(self, *, delay: float = 0, failures: int = 0) -> None:
        self.delay = delay
        self.failures = failures
        self.calls = 0

    async def run(self, prompt: str):
        self.calls += 1
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.calls <= self.failures:
            raise RuntimeError("transient")
        return AgentResult("ok", 1, [], [])


def _engine_with_task(agent: _Agent, metadata: dict | None = None):
    engine = TaskEngine(agent)
    task = Task(
        id="t1",
        description="test",
        plan=[TaskStep(id="s1", description="run test")],
        metadata=metadata or {},
    )
    engine.tasks[task.id] = task
    return engine, task


@pytest.mark.asyncio
async def test_step_retries_transient_failure():
    engine, task = _engine_with_task(_Agent(failures=1), {"max_retries": 1})

    result = await engine.execute_task(task.id)

    assert result.status is TaskStatus.COMPLETED
    assert result.plan[0].status is StepStatus.COMPLETED
    assert result.plan[0].metadata["attempts"] == 2


@pytest.mark.asyncio
async def test_step_timeout_is_failure_not_success():
    engine, task = _engine_with_task(
        _Agent(delay=0.05), {"step_timeout_seconds": 0.005}
    )

    result = await engine.execute_task(task.id)

    assert result.status is TaskStatus.FAILED
    assert result.plan[0].status is StepStatus.FAILED
    assert "timed out" in (result.plan[0].error or "")


@pytest.mark.asyncio
async def test_cancel_task_interrupts_active_agent_call():
    engine, task = _engine_with_task(_Agent(delay=1))
    running = asyncio.create_task(engine.execute_task(task.id))
    await asyncio.sleep(0.01)

    cancelled = await engine.cancel_task(task.id)
    result = await running

    assert cancelled.status is TaskStatus.CANCELLED
    assert result.status is TaskStatus.CANCELLED
    assert result.plan[0].status is StepStatus.SKIPPED


@pytest.mark.asyncio
async def test_task_checkpoint_can_restore_and_resume(tmp_path):
    agent = _Agent()
    engine = TaskEngine(agent, checkpoint_dir=tmp_path)
    task = Task(
        id="resume-me",
        description="resume",
        plan=[
            TaskStep(id="s1", description="already done", status=StepStatus.COMPLETED),
            TaskStep(id="s2", description="run test"),
        ],
        status=TaskStatus.FAILED,
        current_step_index=1,
    )
    engine.tasks[task.id] = task

    checkpoint_id = engine.save_checkpoint(task.id, label="before-resume")
    restored = engine.restore_checkpoint(checkpoint_id)
    assert restored.status is TaskStatus.CREATED
    assert restored.plan[0].status is StepStatus.COMPLETED
    assert restored.plan[1].status is StepStatus.PENDING

    resumed = await engine.resume_from_checkpoint(checkpoint_id)
    assert resumed.status is TaskStatus.COMPLETED
    assert resumed.plan[1].status is StepStatus.COMPLETED
    assert engine.list_checkpoints(task_id=task.id)
