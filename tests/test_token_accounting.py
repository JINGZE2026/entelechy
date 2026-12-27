"""Auxiliary model calls must report usage to the runner's token/cost budget."""
from __future__ import annotations

import json

import pytest

from entelechy.core.model_gateway import ModelResponse
from entelechy.core.quality_rubric import RubricItem, RubricReport, llm_quality_review
from entelechy.core.task_planner import generate_plan


class _Gateway:
    def __init__(self, content):
        self.content = content
        self.calls = 0

    async def complete(self, messages, tools=None, **kwargs):
        self.calls += 1
        return ModelResponse(
            content=self.content,
            usage={"prompt_tokens": 11, "completion_tokens": 7, "total_tokens": 18},
        )


@pytest.mark.asyncio
async def test_generate_plan_reports_usage():
    plan_json = json.dumps({
        "goal": "test goal",
        "task_type": "general",
        "milestones": [{"id": "m1", "title": "do work"}],
    })
    gateway = _Gateway(plan_json)
    seen = []

    plan = await generate_plan(gateway, "a long enough task", on_usage=seen.append)

    assert plan is not None
    assert gateway.calls == 1
    assert len(seen) == 1
    assert seen[0].usage["total_tokens"] == 18


@pytest.mark.asyncio
async def test_llm_quality_review_reports_usage():
    gateway = _Gateway("建议：补齐风险页")
    seen = []
    report = RubricReport(
        task_type="ppt",
        items=[RubricItem("sections", "章节", False, "缺风险")],
    )

    note = await llm_quality_review(
        gateway, "做一份 PPT", report, on_usage=seen.append
    )

    assert "风险" in note
    assert gateway.calls == 1
    assert len(seen) == 1
    assert seen[0].usage["prompt_tokens"] == 11
