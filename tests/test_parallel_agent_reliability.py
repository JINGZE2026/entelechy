"""Reliability regressions for real parallel Agent orchestration."""

from __future__ import annotations

import asyncio

import pytest

from entelechy.core.agent_pool import AgentPool, AgentState, PoolConfig
from entelechy.swarm.parallel import ParallelSwarm, SubResult


@pytest.mark.asyncio
async def test_pool_honors_concurrency_limit(monkeypatch):
    pool = AgentPool(PoolConfig(max_agents=2, verification_enabled=False))
    active = 0
    peak = 0

    async def fake_run(task):
        nonlocal active, peak
        active += 1
        peak = max(peak, active)
        await asyncio.sleep(0.02)
        active -= 1
        return task.prompt

    monkeypatch.setattr(pool, "_run_agent", fake_run)
    for i in range(6):
        pool.submit(f"task-{i}")
    results = await pool.execute_all()
    assert len(results) == 6
    assert peak == 2
    assert pool.get_status()["running"] == 0


@pytest.mark.asyncio
async def test_pool_can_cancel_active_task(monkeypatch):
    pool = AgentPool(PoolConfig(max_agents=1, verification_enabled=False))
    started = asyncio.Event()

    async def fake_run(_task):
        started.set()
        await asyncio.sleep(60)

    monkeypatch.setattr(pool, "_run_agent", fake_run)
    task = pool.submit("long task")
    execution = asyncio.create_task(pool.execute_all())
    await started.wait()
    assert await pool.cancel(task.id)
    await execution
    assert task.state == AgentState.CANCELLED
    assert task.id not in pool._completed_results


def test_pool_marks_cycles_failed():
    pool = AgentPool(PoolConfig())
    first = pool.submit("first")
    second = pool.submit("second", depends_on=[first.id])
    first.depends_on = [second.id]
    assert pool._build_execution_layers({first.id: first, second.id: second}) == []
    assert first.state == AgentState.FAILED
    assert second.state == AgentState.FAILED


@pytest.mark.asyncio
async def test_verifier_failure_fails_closed(monkeypatch):
    pool = AgentPool(PoolConfig())

    async def broken(_task):
        raise RuntimeError("reviewer unavailable")

    monkeypatch.setattr(pool, "_run_agent", broken)
    task = pool.submit("work")
    assert await pool._verify_result(task) is False


@pytest.mark.asyncio
async def test_one_swarm_timeout_does_not_abort_other_roles(monkeypatch, tmp_path):
    swarm = object.__new__(ParallelSwarm)
    swarm.run_dir = tmp_path
    swarm.llm = None

    async def fake_one(role, _task):
        if role["name"] == "slow":
            await asyncio.sleep(1)
        return SubResult(role=role["name"], answer="ok", ok=True)

    monkeypatch.setattr(swarm, "_run_one", fake_one)
    roles = [
        {"name": "slow", "system": "", "task": ""},
        {"name": "fast", "system": "", "task": ""},
    ]
    result = await swarm.run("task", roles=roles, timeout_per=0.02, synthesize=False)
    by_role = {item.role: item for item in result.sub_results}
    assert not by_role["slow"].ok
    assert "timed out" in (by_role["slow"].error or "")
    assert by_role["fast"].ok
