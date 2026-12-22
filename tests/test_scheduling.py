"""Regression tests for the unified automation/scheduling path."""

from __future__ import annotations

import time

import pytest

from entelechy.automation.engine import AutomationEngine
from entelechy.tools import scheduling


class _Result:
    answer = "done"


class _FakeAgent:
    def __init__(self) -> None:
        self.closed = False

    async def run(self, prompt: str):
        assert prompt == "do the thing"
        return _Result()

    async def close(self) -> None:
        self.closed = True


@pytest.mark.asyncio
async def test_automation_without_executor_is_an_error(tmp_path):
    engine = AutomationEngine(tmp_path / "automations.json")
    automation = await engine.create(
        name="test",
        prompt="do the thing",
        schedule_type="once",
        at=time.time(),
    )

    await engine.force_run(automation.id)

    assert automation.last_status == "error"
    assert automation.runs[0].status == "error"
    assert "executor is not configured" in (automation.runs[0].error or "").lower()
    assert automation.enabled is False


@pytest.mark.asyncio
async def test_automation_executes_and_closes_agent(tmp_path):
    engine = AutomationEngine(tmp_path / "automations.json")
    fake_agent = _FakeAgent()

    async def factory(prompt: str):
        return fake_agent

    engine.set_agent_factory(factory)
    automation = await engine.create(
        name="test",
        prompt="do the thing",
        schedule_type="once",
        at=time.time(),
    )

    await engine.force_run(automation.id)

    assert automation.last_status == "success"
    assert automation.runs[0].status == "success"
    assert automation.runs[0].output == "done"
    assert fake_agent.closed is True


@pytest.mark.asyncio
async def test_legacy_run_task_never_reports_false_success(monkeypatch, tmp_path):
    engine = AutomationEngine(tmp_path / "automations.json")
    monkeypatch.setattr(scheduling, "get_engine", lambda: engine)

    scheduled = await scheduling.schedule_task("do the thing", delay=0)
    assert scheduled["success"] is True

    result = await scheduling.run_task(scheduled["task_id"])

    assert result["success"] is False
    assert "executor" in result["error"].lower()
