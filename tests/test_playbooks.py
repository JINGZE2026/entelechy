"""Task playbook/brief contracts (Phase B foundation)."""
from __future__ import annotations

import pytest

from entelechy.playbooks import (
    build_playbook_context,
    resolve_playbook,
)


def test_resolve_playbook_by_task_intent():
    assert resolve_playbook("帮我做一份15页PPT").id == "ppt"
    assert resolve_playbook("写一篇关于RAG的论文").id == "paper"
    assert resolve_playbook("做一次行业深度研究").id == "research"
    assert resolve_playbook("分析 sales.csv 并输出图表").id == "data"
    assert resolve_playbook("修复这个 Python bug 并补测试").id == "coding"
    assert resolve_playbook("写一份项目实施方案文档").id == "document"
    assert resolve_playbook("你好，介绍一下你自己") is None


def test_ppt_brief_derives_constraints_sections_numbers_and_sources():
    task = (
        "做一份15页的PPT，包含目录、经营数据、风险和总结，"
        "数字要来自 sales.csv，至少 20% 增长"
    )
    playbook = resolve_playbook(task)
    brief = playbook.build_brief(task)

    assert playbook.id == "ppt"
    assert brief.constraints["min_slides"] == 15
    assert {"目录", "经营数据", "风险", "总结"} <= set(brief.required_sections)
    assert "20%" in brief.expected_numbers
    assert "sales.csv" in brief.source_files
    assert brief.deliverables == ("pptx",)


def test_prompt_injects_ppt_playbook_brief():
    from entelechy.core.runner_prompt import build_runner_system_prompt

    task = "做一份15页PPT，包含目录、经营数据、风险和总结，数字来自 sales.csv"
    prompt = build_runner_system_prompt(
        workspace="/tmp/ws", tool_profile="office", task_text=task
    )

    assert "【任务 Playbook：ppt】" in prompt
    assert "最少页数：15" in prompt
    assert "sales.csv" in prompt
    assert "执行阶段：" in prompt


def test_prompt_injects_runtime_permission_and_sandbox_facts():
    from entelechy.core.runner_prompt import build_runner_system_prompt

    prompt = build_runner_system_prompt(
        workspace="/tmp/ws",
        runtime_facts={
            "permission_mode": "auto_edit",
            "workspace_trusted": True,
            "sandbox": {"backend": "seatbelt", "integrity": "full"},
        },
    )

    assert "【当前运行约束】" in prompt
    assert "权限模式：auto_edit" in prompt
    assert "工作区已信任" in prompt
    assert "沙箱：seatbelt/full" in prompt


def test_playbook_context_is_empty_for_general_chat():
    assert build_playbook_context("你好，介绍一下你自己") == ""


def test_ppt_rubric_checks_brief_sections_and_numbers(tmp_path):
    from pptx import Presentation

    from entelechy.core.quality_rubric import evaluate_rubric

    prs = Presentation()
    for title in ("目录", "风险", "增长 20%"):
        slide = prs.slides.add_slide(prs.slide_layouts[5])
        slide.shapes.title.text = title
    prs.save(tmp_path / "demo.pptx")

    report = evaluate_rubric(
        "ppt",
        workspace=str(tmp_path),
        task_text="做一份3页的demo.pptx，包含目录、风险，关键数字20%",
        invocations=[],
    )
    items = {item.id: item for item in report.items}

    assert items["sections"].passed is True
    assert items["expected_numbers"].passed is True


def test_document_rubric_checks_structure_sections_and_chars(tmp_path):
    from docx import Document

    from entelechy.core.quality_rubric import evaluate_rubric

    doc = Document()
    doc.add_heading("项目背景", level=1)
    doc.add_paragraph("这是一段项目背景说明，用于验证文档结构检查。")
    doc.add_heading("实施计划", level=1)
    doc.add_paragraph("这是一段实施计划说明，用于验证文档结构检查。" * 3)
    doc.save(tmp_path / "plan.docx")

    task = "写一份项目方案文档，包含以下章节：项目背景、实施计划。不少于50字"
    report = evaluate_rubric("document", workspace=str(tmp_path), task_text=task, invocations=[])
    items = {item.id: item for item in report.items}

    assert report.task_type == "document"
    assert items["deliverable_exists"].passed is True
    assert items["structure"].passed is True
    assert items["sections"].passed is True


def test_coding_task_type_and_rubric(tmp_path):
    from entelechy.core.quality_rubric import evaluate_rubric, infer_task_type

    assert infer_task_type("修复这个 Python bug 并补 pytest 测试") == "coding"
    (tmp_path / "app.py").write_text("def answer():\n    return 42\n" * 30, encoding="utf-8")
    report = evaluate_rubric(
        "coding", workspace=str(tmp_path), task_text="修复 Python bug", invocations=[]
    )

    assert report.task_type == "coding"
    assert {item.id for item in report.items} >= {"entry_exists", "has_logic", "smoke_verified"}


@pytest.mark.asyncio
async def test_runner_persists_task_brief_event(tmp_path):
    from types import SimpleNamespace

    from entelechy.core.model_gateway import ModelResponse
    from entelechy.core.run_store import RunStore
    from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner

    class _Gateway:
        async def complete(self, messages, tools=None):
            return ModelResponse(content="done")

    store = RunStore(tmp_path / "brief.db")
    runner = NativeAgentRunner(
        store=store,
        gateway=_Gateway(),
        executor=SimpleNamespace(registry=None),
        policy=AgentRuntimePolicy(
            enable_planning=False,
            enable_rubric_gate=False,
            enable_learning_loop=False,
            compress_at_tokens=0,
        ),
        context={"workspace": str(tmp_path), "workspace_trusted": True},
    )
    result = await runner.run("做一份15页的PPT，包含目录、风险和总结", session_id="brief-test")
    events = [e for e in store.get_events(result.run_id) if e["type"] == "run.task_brief"]

    assert result.status == "succeeded"
    assert len(events) == 1
    assert events[0]["payload"]["playbook"] == "ppt"
    assert events[0]["payload"]["brief"]["constraints"]["min_slides"] == 15
    task_dir = tmp_path / ".entelechy" / "tasks" / result.run_id
    assert (task_dir / "brief.json").is_file()
    assert (task_dir / "manifest.json").is_file()
