"""W67 / C11 PPT 渲染 QA 入 rubric + 模板扩充；C12 检索缓存/风格模板/成本预估。"""
from __future__ import annotations

import asyncio

import pytest

from entelechy.core.quality_rubric import evaluate_rubric
from entelechy.core.task_planner import Plan, Milestone, plan_execution_context


def _make_deck(tmp_path):
    from pptx import Presentation
    from pptx.chart.data import CategoryChartData
    from pptx.enum.chart import XL_CHART_TYPE
    from pptx.util import Inches

    prs = Presentation()
    for idx in range(15):
        slide = prs.slides.add_slide(prs.slide_layouts[6])
        box = slide.shapes.add_textbox(Inches(0.5), Inches(0.5), Inches(8), Inches(1))
        box.text_frame.text = f"第 {idx + 1} 页 收入 4,860 万元" if idx else "封面"
    chart_slide = prs.slides.add_slide(prs.slide_layouts[6])
    data = CategoryChartData()
    data.categories = ["Q1", "Q2"]
    data.add_series("收入", (10, 20))
    chart_slide.shapes.add_chart(XL_CHART_TYPE.COLUMN_CLUSTERED, Inches(1), Inches(1), Inches(6), Inches(4), data)
    prs.save(str(tmp_path / "deck.pptx"))
    return tmp_path / "deck.pptx"


class TestPptRenderRubric:
    def test_render_item_passes_when_renderer_ok(self, tmp_path, monkeypatch):
        _make_deck(tmp_path)
        import entelechy.core.pptx_render_audit as audit_mod

        monkeypatch.setattr(audit_mod, "audit_pptx_render", lambda path: {
            "ok": True, "renderer": "libreoffice", "rendered_slides": 16, "issues": [], "issue_count": 0, "score": 100,
        })
        rep = evaluate_rubric("ppt", workspace=tmp_path, task_text="做一份 PPT，15 页左右，12–18 页均可，至少包含一页图表")
        assert rep.passed, [i.to_dict() for i in rep.failed_items]
        item = next(i for i in rep.items if i.id == "visual_render")
        assert item.passed is True and "libreoffice" in item.detail

    def test_render_item_fails_on_rendered_blank(self, tmp_path, monkeypatch):
        _make_deck(tmp_path)
        import entelechy.core.pptx_render_audit as audit_mod

        monkeypatch.setattr(audit_mod, "audit_pptx_render", lambda path: {
            "ok": False, "renderer": "libreoffice", "rendered_slides": 16,
            "issues": [{"slide": 3, "code": "rendered_blank", "severity": "error", "message": "第 3 页渲染后几乎空白"}],
            "issue_count": 1, "score": 80,
        })
        rep = evaluate_rubric("ppt", workspace=tmp_path, task_text="做一份 PPT，15 页左右，12–18 页均可")
        assert not rep.passed
        item = next(i for i in rep.items if i.id == "visual_render")
        assert item.passed is False and "渲染后几乎空白" in item.detail

    def test_render_item_skips_without_renderer(self, tmp_path, monkeypatch):
        _make_deck(tmp_path)
        import entelechy.core.pptx_render_audit as audit_mod

        monkeypatch.setattr(audit_mod, "audit_pptx_render", lambda path: {
            "ok": True, "renderer": "none", "rendered_slides": 0, "issues": [], "issue_count": 0, "score": 100,
        })
        rep = evaluate_rubric("ppt", workspace=tmp_path, task_text="做一份 PPT，15 页左右，12–18 页均可")
        item = next(i for i in rep.items if i.id == "visual_render")
        assert item.passed is True and "跳过渲染级检查" in item.detail


def test_template_library_expanded():
    from entelechy.artifacts.templates import (
        list_templates, theme_colors, template_colors, get_template,
    )

    pptx_ids = {t["id"] for t in list_templates("pptx")}
    docx_ids = {t["id"] for t in list_templates("docx")}
    assert {"pitch", "forest", "coral"} <= pptx_ids
    assert {"paper", "proposal"} <= docx_ids
    assert theme_colors("forest")["accent"] != theme_colors("blue")["accent"]
    assert theme_colors("coral")["accent"] != theme_colors("blue")["accent"]
    tmpl = get_template("pptx", "pitch")
    assert tmpl["theme"] == "gold"
    assert template_colors(tmpl)["accent"] == theme_colors("gold")["accent"]


class TestReportStyles:
    def test_style_detection_and_guidance(self):
        from entelechy.research.report_styles import render_style_guidance, style_for_task

        assert style_for_task("给我一份高管决策简报") == "executive"
        assert style_for_task("做一份行业咨询报告") == "consulting"
        assert style_for_task("学术综述") == "academic"
        assert style_for_task("写个一页纸要点简报") == "brief"
        assert style_for_task("深度调研 RAG 近两年进展") == "default"
        assert "高管决策简报" in render_style_guidance("executive")
        assert "标准研究报告" in render_style_guidance("unknown-style")

    def test_plan_context_injects_style_for_research_only(self):
        plan = Plan(
            task_type="research", goal="调研",
            milestones=[Milestone(id="m1", title="检索", acceptance=["来源≥5"])],
            deliverables=[{"name": "报告", "kind": "md", "path_hint": "report.md"}],
        )
        ctx = plan_execution_context(plan, budget_note="预算", style="executive")
        assert "报告风格：高管决策简报" in ctx
        data_plan = Plan(task_type="data", goal="分析", milestones=[Milestone(id="m1", title="分析")])
        ctx2 = plan_execution_context(data_plan, style="executive")
        assert "报告风格：高管决策简报" not in ctx2


class TestSearchCache:
    def setup_method(self):
        from entelechy.tools.search_cache import clear_cache

        clear_cache()

    def test_cached_call_hits_and_skips_fn(self, monkeypatch):
        from entelechy.tools.search_cache import cache_stats, cached_call, clear_cache

        monkeypatch.setenv("ENTELECHY_SEARCH_CACHE", "1")
        monkeypatch.setenv("ENTELECHY_SEARCH_CACHE_TTL", "600")
        calls = {"n": 0}

        async def _fn():
            calls["n"] += 1
            return {"query": "rag", "results": [{"title": "a"}], "count": 1}

        payload = {"query": "rag", "max_results": 5}
        first = asyncio.run(cached_call("web_search", payload, _fn))
        assert first["count"] == 1 and "cached" not in first
        second = asyncio.run(cached_call("web_search", payload, _fn))
        assert second["cached"] is True and calls["n"] == 1
        assert cache_stats()["hits"] >= 1
        # 不同参数不命中
        third = asyncio.run(cached_call("web_search", {**payload, "max_results": 8}, _fn))
        assert "cached" not in third and calls["n"] == 2
        clear_cache()

    def test_errors_not_cached_and_disabled_env(self, monkeypatch):
        from entelechy.tools.search_cache import cached_call, clear_cache

        monkeypatch.setenv("ENTELECHY_SEARCH_CACHE", "1")
        calls = {"n": 0}

        async def _err():
            calls["n"] += 1
            return {"query": "x", "results": [], "error": "all backends failed"}

        asyncio.run(cached_call("web_search", {"query": "x"}, _err))
        asyncio.run(cached_call("web_search", {"query": "x"}, _err))
        assert calls["n"] == 2

        monkeypatch.setenv("ENTELECHY_SEARCH_CACHE", "0")
        calls2 = {"n": 0}

        async def _ok():
            calls2["n"] += 1
            return {"success": True, "url": "https://a.example", "content": "hi"}

        asyncio.run(cached_call("web_fetch", {"url": "https://a.example"}, _ok))
        second = asyncio.run(cached_call("web_fetch", {"url": "https://a.example"}, _ok))
        assert "cached" not in second
        assert calls2["n"] == 2
        clear_cache()


class TestCostEstimate:
    def test_estimate_shapes_and_caps(self):
        from entelechy.core.cost_estimate import estimate_run

        est = estimate_run("深度调研 RAG 近两年的进展并输出带引用报告")
        assert est["task_type"] == "research"
        assert est["estimated_iterations"] >= 1
        assert est["estimated_total_tokens"] == est["estimated_input_tokens"] + est["estimated_output_tokens"]
        capped = estimate_run("做一份 PPT", task_type="ppt", max_iterations=3, max_tool_calls=5)
        assert capped["estimated_iterations"] <= 3
        assert capped["estimated_tool_calls"] <= 5
        priced = estimate_run("分析 csv 数据", task_type="data", cost_per_1k_input=0.01, cost_per_1k_output=0.02)
        assert priced["estimated_cost_usd"] > 0

    def test_cost_estimate_endpoint(self, monkeypatch):
        from fastapi.testclient import TestClient
        from entelechy import api_server

        monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
        with TestClient(api_server.create_app()) as client:
            resp = client.get("/cost/estimate", params={"task": "帮我写一篇论文初稿"})
            assert resp.status_code == 200
            data = resp.json()
            assert data["task_type"] in {"paper", "general"}
            assert data["estimated_total_tokens"] > 0
