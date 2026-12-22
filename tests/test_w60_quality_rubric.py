"""W60 / C3 分域质量 rubric + 验证-修复闭环契约测试（无网络）。"""
from __future__ import annotations

import json
from pathlib import Path

import pytest

from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.quality_rubric import (
    RubricReport,
    evaluate_rubric,
    infer_task_type,
)
from entelechy.core.run_events import LegacyEventAdapter
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.session_replay import project_run
from entelechy.models.llm_adapter import ToolCall


def _inv(tool: str, status: str = "succeeded", **kwargs) -> dict:
    return {"tool_name": tool, "status": status, **kwargs}


class TestRubricResearch:
    def test_good_report_passes(self, tmp_path):
        report = tmp_path / "report.md"
        report.write_text(
            "# RAG 进展\n## 技术演进\nRAG 在 2024-2026 年快速发展[1][2]。\n"
            "## 代表性方法\n方法 A 提升召回[3]，方法 B 降低幻觉[4]。\n"
            "## 评测基准\n基准 X 显示提升 12%[5]。\n## 开放问题\n长上下文仍是挑战[1]。\n"
            "## 参考文献\n[1] https://a.example/1\n[2] https://b.example/2\n"
            "[3] https://c.example/3\n[4] https://d.example/4\n[5] https://e.example/5\n"
            + "研究内容补充说明。" * 160,
            encoding="utf-8",
        )
        rep = evaluate_rubric("research", workspace=tmp_path, task_text="调研近两年进展，正文不少于 1000 字")
        assert rep.passed, [i.to_dict() for i in rep.failed_items]
        assert rep.score == 1.0
        assert "质量自检报告" in rep.render_text()

    def test_poor_report_blocked_with_fix_hints(self, tmp_path):
        (tmp_path / "report.md").write_text("# 标题\n只有一句话", encoding="utf-8")
        rep = evaluate_rubric("research", workspace=tmp_path, task_text="调研近两年进展")
        assert not rep.passed
        ids = {i.id for i in rep.failed_items}
        assert {"min_chars", "citation_markers", "sections", "sources"} <= ids
        feedback = rep.repair_feedback(1, 2)
        assert "第 1/2 轮" in feedback and "修复建议" in feedback
        assert "min_chars" in rep.to_dict()["items"][1]["id"]

    def test_missing_deliverable(self, tmp_path):
        rep = evaluate_rubric("research", workspace=tmp_path, task_text="调研")
        assert not rep.passed
        assert rep.items[0].id == "deliverable_exists"


class TestRubricData:
    def test_data_report_with_chart_and_analysis(self, tmp_path):
        (tmp_path / "sales.png").write_bytes(b"\x89PNG\r\n\x1a\nfake")
        (tmp_path / "report.md").write_text(
            "# 销售分析\n总营收 1,234,567 元，同比增长 12.5%，华东占比 45%。\n"
            "2025-07 华南出现异常低值，可能与促销节奏有关。\n"
            "![chart](sales.png)\n",
            encoding="utf-8",
        )
        rep = evaluate_rubric(
            "data", workspace=tmp_path,
            task_text="分析 sales.csv，找出异常点，输出图表和结论报告",
            invocations=[_inv("run_python_analysis", arguments={"code": "..."})],
        )
        assert rep.passed, [i.to_dict() for i in rep.failed_items]
        assert {i.id for i in rep.items} >= {"report_exists", "chart_exists", "anomaly_handling", "reproducible"}

    def test_missing_chart_and_analysis_fail(self, tmp_path):
        (tmp_path / "report.md").write_text("# 报告\n收入 100 元。", encoding="utf-8")
        rep = evaluate_rubric("data", workspace=tmp_path, task_text="分析数据并出图")
        failed = {i.id for i in rep.failed_items}
        assert "chart_exists" in failed
        assert "reproducible" in failed


class TestRubricApp:
    def test_app_with_smoke_passes(self, tmp_path):
        (tmp_path / "todo.html").write_text(
            "<html><body><script>const data=[]; localStorage.setItem('t', JSON.stringify(data));"
            + "function add(){}" * 80 + "</script></body></html>",
            encoding="utf-8",
        )
        rep = evaluate_rubric(
            "app", workspace=tmp_path,
            task_text="做一个待办事项网页应用 todo.html，用 localStorage 持久化",
            invocations=[
                _inv("file_write", arguments={"path": "todo.html"}),
                _inv("browser_navigate", result_preview=json.dumps({"ok": True})),
            ],
        )
        assert rep.passed, [i.to_dict() for i in rep.failed_items]
        assert {i.id for i in rep.items} >= {"entry_exists", "persistence", "smoke_verified"}

    def test_write_without_smoke_fails(self, tmp_path):
        (tmp_path / "todo.html").write_text("<html><script>" + "x" * 600 + "</script></html>", encoding="utf-8")
        rep = evaluate_rubric(
            "app", workspace=tmp_path, task_text="做一个网页应用 todo.html",
            invocations=[_inv("file_write", arguments={"path": "todo.html"})],
        )
        assert not rep.passed
        assert "smoke_verified" in {i.id for i in rep.failed_items}


class TestRubricPaperPpt:
    def test_paper_docx_passes(self, tmp_path):
        from docx import Document

        doc = Document()
        doc.add_heading("摘要", level=1)
        doc.add_paragraph("本文研究检索增强生成。" * 60)
        for sec in ("引言", "相关工作", "方法", "实验与分析", "结论"):
            doc.add_heading(sec, level=1)
            doc.add_paragraph(f"{sec}内容[1]。" * 80)
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = "指标"
        table.cell(1, 0).text = "准确率"
        doc.add_heading("参考文献", level=1)
        for i in range(1, 9):
            doc.add_paragraph(f"[{i}] 作者. 文献{i}. https://ref.example/{i}")
        doc.save(str(tmp_path / "paper.docx"))
        rep = evaluate_rubric(
            "paper", workspace=tmp_path,
            task_text="写一篇论文初稿输出 docx，包含摘要、引言、相关工作、方法、实验、结论、参考文献，参考文献不少于 8 条，正文不少于 4000 字，实验部分要有表格",
        )
        assert rep.passed, [i.to_dict() for i in rep.failed_items]
        assert {i.id for i in rep.items} >= {"sections", "references", "data_table"}

    def test_paper_missing_sections_and_refs(self, tmp_path):
        (tmp_path / "paper.md").write_text("# 论文\n摘要\n只有一点内容", encoding="utf-8")
        rep = evaluate_rubric("paper", workspace=tmp_path, task_text="写论文，不少于 3000 字，参考文献不少于 8 条")
        failed = {i.id for i in rep.failed_items}
        assert {"sections", "min_chars", "references"} <= failed

    def test_ppt_slide_range_and_layout(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ENTELECHY_PPT_RENDER", "0")
        from pptx import Presentation
        from pptx.util import Inches

        prs = Presentation()
        for idx in range(15):
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            box = slide.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(8), Inches(1))
            box.text_frame.text = f"第 {idx + 1} 页 收入 4,860 万元" if idx else "封面"
        from pptx.chart.data import CategoryChartData
        from pptx.enum.chart import XL_CHART_TYPE

        chart_slide = prs.slides.add_slide(prs.slide_layouts[6])
        chart_data = CategoryChartData()
        chart_data.categories = ["Q1", "Q2"]
        chart_data.add_series("收入", (10, 20))
        chart_slide.shapes.add_chart(
            XL_CHART_TYPE.COLUMN_CLUSTERED,
            Inches(1), Inches(1), Inches(6), Inches(4), chart_data,
        )
        prs.save(str(tmp_path / "deck.pptx"))
        rep = evaluate_rubric(
            "ppt", workspace=tmp_path,
            task_text="做一份 PPT，15 页左右，12–18 页均可，至少包含一页图表",
        )
        assert rep.passed, [i.to_dict() for i in rep.failed_items]

    def test_ppt_out_of_range_fails(self, tmp_path):
        from pptx import Presentation
        from pptx.util import Inches

        prs = Presentation()
        for _ in range(5):
            slide = prs.slides.add_slide(prs.slide_layouts[6])
            box = slide.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(6), Inches(1))
            box.text_frame.text = "内容 123"
        prs.save(str(tmp_path / "deck.pptx"))
        rep = evaluate_rubric("ppt", workspace=tmp_path, task_text="做一份 PPT，15 页左右，12–18 页均可")
        failed = {i.id for i in rep.failed_items}
        assert "slide_range" in failed


class TestInferTaskType:
    def test_plan_type_wins(self):
        assert infer_task_type("随便写点", "paper") == "paper"

    def test_keyword_fallback(self):
        assert infer_task_type("帮我做一份 PPT") == "ppt"
        assert infer_task_type("写一篇论文初稿") == "paper"
        assert infer_task_type("分析 sales.csv 数据") == "data"
        assert infer_task_type("做个待办事项网页应用") == "app"
        assert infer_task_type("深度调研某个领域进展") == "research"
        assert infer_task_type("你好") == "general"


# ---------------------------------------------------------------------------
# Runner integration
# ---------------------------------------------------------------------------


class _Registry:
    def to_openai_functions(self, profile=None):
        return [{"type": "function", "function": {
            "name": "file_write", "description": "write", "parameters": {"type": "object", "properties": {}},
        }}]

    def get(self, name):
        return None


class FileWritingExecutor:
    def __init__(self, ws: Path):
        self.ws = ws
        self.registry = _Registry()
        self.calls: list[tuple[str, dict]] = []

    async def execute_tool(self, tool_name, arguments, context=None):
        self.calls.append((tool_name, arguments))
        if tool_name == "file_write":
            path = self.ws / str(arguments.get("path") or "out.md")
            path.parent.mkdir(parents=True, exist_ok=True)
            content = str(arguments.get("content") or "")
            if arguments.get("mode") == "append" and path.exists():
                content = path.read_text(encoding="utf-8") + content
            path.write_text(content, encoding="utf-8")
            return ExecutionResult(True, {"success": True, "path": str(path)}, tool_name, None)
        return ExecutionResult(True, {"success": True}, tool_name, None)


class ScriptedGateway:
    def __init__(self, responses):
        self.responses = list(responses)
        self.calls = 0
        self.messages_seen: list[list] = []

    async def complete(self, messages, tools=None, **kwargs):
        self.messages_seen.append(list(messages))
        response = self.responses[self.calls]
        self.calls += 1
        if callable(response):
            return response(messages, tools)
        return response


def _write_call(call_id: str, path: str, content: str) -> ModelResponse:
    return ModelResponse(tool_calls=[ToolCall(
        id=call_id, name="file_write",
        arguments=json.dumps({"path": path, "content": content}, ensure_ascii=False),
    )])


GOOD_REPORT = (
    "# 调研报告\n## 背景\n2025 年进展概述[1][2][3]。\n## 方法\n2024-2026 年方法对比[4][5]。\n"
    "## 结论\n结论总结[1]。\n## 参考文献\n[1] https://a.example/1\n[2] https://b.example/2\n"
    "[3] https://c.example/3\n[4] https://d.example/4\n[5] https://e.example/5\n"
    + "详细分析内容。" * 260
)
POOR_REPORT = "# 报告\n只有一句话。"
RESEARCH_TASK = "深度调研检索增强生成近两年的进展，输出一份带引用的中文研究报告，正文不少于 1500 字"


@pytest.mark.asyncio
async def test_runner_rubric_repair_loop_fixes_and_reports(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    executor = FileWritingExecutor(tmp_path)
    gateway = ScriptedGateway([
        _write_call("c1", "report.md", POOR_REPORT),
        ModelResponse(content="完成了，报告在 report.md。"),
        _write_call("c2", "report.md", GOOD_REPORT),
        ModelResponse(content="已修复报告，见 report.md。"),
    ])
    runner = NativeAgentRunner(
        store=store, gateway=gateway, executor=executor,
        policy=AgentRuntimePolicy(max_tool_calls=20, enable_planning=False),
        context={"workspace": str(tmp_path)},
    )
    result = await runner.run(RESEARCH_TASK, session_id="s1")
    assert result.status == "succeeded"
    assert gateway.calls == 4
    events = store.get_events(result.run_id, limit=1000)
    types = [e["type"] for e in events]
    assert "run.rubric_gate" in types
    assert "run.quality_report" in types
    row = store.get_run(result.run_id)
    payload = row["result"]
    assert payload["quality_report"]["passed"] is True
    assert "质量自检报告" in payload["answer"]
    report = payload["execution_report"]
    assert report["task_type"] == "research"
    assert report["tools"].get("file_write") == 2
    # 修复反馈（rubric 失败项）确实注入到了第二轮模型调用。
    nudge_text = "\n".join(str(getattr(m, "content", "")) for m in gateway.messages_seen[2])
    assert "质量自检" in nudge_text and "修复建议" in nudge_text


@pytest.mark.asyncio
async def test_runner_rubric_repair_limit_delivers_honestly(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    executor = FileWritingExecutor(tmp_path)
    gateway = ScriptedGateway([
        _write_call("c1", "report.md", POOR_REPORT),
        ModelResponse(content="完成了。"),
        ModelResponse(content="仍然只有一句话。"),
    ])
    runner = NativeAgentRunner(
        store=store, gateway=gateway, executor=executor,
        policy=AgentRuntimePolicy(
            max_tool_calls=20, enable_planning=False, rubric_repair_limit=1,
        ),
        context={"workspace": str(tmp_path)},
    )
    result = await runner.run(RESEARCH_TASK, session_id="s2")
    assert result.status == "succeeded"
    assert gateway.calls == 3
    payload = store.get_run(result.run_id)["result"]
    assert payload["quality_report"]["passed"] is False
    assert "未通过" in payload["answer"]


@pytest.mark.asyncio
async def test_runner_rubric_skipped_for_plain_qa(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    gateway = ScriptedGateway([ModelResponse(content="你好，有什么可以帮你？")])
    runner = NativeAgentRunner(
        store=store, gateway=gateway, executor=FileWritingExecutor(tmp_path),
        policy=AgentRuntimePolicy(enable_planning=False),
        context={"workspace": str(tmp_path)},
    )
    result = await runner.run("你好", session_id="s3")
    assert result.status == "succeeded"
    assert gateway.calls == 1
    payload = store.get_run(result.run_id)["result"]
    assert "quality_report" not in payload


def test_rubric_report_score_and_dict():
    from entelechy.core.quality_rubric import RubricItem

    rep = RubricReport("research", [
        RubricItem("a", "A", True, "ok"),
        RubricItem("b", "B", False, "bad", fix_hint="fix"),
    ])
    assert rep.passed is False
    assert rep.score == 0.5
    data = rep.to_dict()
    assert data["summary"] == "1/2"
    assert data["items"][1]["fix_hint"] == "fix"


def test_sse_mapping_and_replay_projection(tmp_path):
    adapter = LegacyEventAdapter()
    out = adapter.feed({
        "run_id": "r1", "seq": 1, "event_id": "e1", "type": "run.rubric_gate",
        "payload": {"attempt": 1, "task_type": "research", "score": 0.4,
                    "failed": [{"id": "min_chars", "title": "字数"}]},
    })
    assert out[0]["type"] == "quality" and out[0]["event"] == "rubric_gate"
    out2 = adapter.feed({
        "run_id": "r1", "seq": 2, "event_id": "e2", "type": "run.quality_report",
        "payload": {"run_id": "r1", "task_type": "research", "passed": True, "score": 1.0,
                    "summary": "5/5", "items": []},
    })
    assert out2[0]["type"] == "quality" and out2[0]["report"]["passed"] is True

    store = RunStore(tmp_path / "runs.db")
    run = store.create_run(session_id="s1", spec={"task": "调研"}, status="queued")
    store.claim_run(run["run_id"], "w1")
    store.finish_run(
        run["run_id"], status="succeeded",
        result={
            "answer": "ok",
            "deliverables": [{"name": "report.md", "path": "/tmp/report.md"}],
            "quality_report": {"passed": True, "score": 1.0, "items": []},
            "execution_report": {"task_type": "research", "sources": ["https://a.example/1"]},
        },
    )
    projected = project_run(store, store.get_run(run["run_id"]))
    assert projected["quality_report"]["passed"] is True
    assert projected["execution_report"]["sources"] == ["https://a.example/1"]
    adapter2 = LegacyEventAdapter(store)
    done = adapter2.feed({
        "run_id": run["run_id"], "seq": 9, "event_id": "e9", "type": "run.succeeded",
        "payload": {},
    })
    done_event = [e for e in done if e["type"] == "done"][0]
    assert done_event["quality"]["passed"] is True
    assert done_event["execution_report"]["task_type"] == "research"
