"""W38: P0 fixes — code main-chain profile, design a11y baseline, native PPT charts, research sources."""
from __future__ import annotations

import asyncio
import re
import zipfile
from pathlib import Path
from types import SimpleNamespace

import pytest
from pptx import Presentation

ROOT = Path(__file__).resolve().parents[1]


class TestCodeProfileMainChain:
    def test_select_tool_profile_upgrades_coding_tasks(self):
        from entelechy.tools.profiles import select_tool_profile

        assert select_tool_profile("帮我修复这个 bug 并跑 pytest") == "coding"
        assert select_tool_profile("重构 src/main.py 并提交 PR") == "coding"
        assert select_tool_profile("写代码实现登录接口") == "coding"
        # A1: office / web intents are now detected too (previously only coding).
        assert select_tool_profile("生成一份季度营销 PPT") == "office"
        assert select_tool_profile("分析 macrodata.csv 并画图") == "core"
        assert select_tool_profile(
            "用单文件 HTML 制作落地页，完成后用浏览器打开检查控制台无报错"
        ) == "web"
        # A lone weak word must not hijack the tool set.
        assert select_tool_profile("把这段话翻译成英文，不要报错") == "core"
        # explicit non-core profiles are preserved
        assert select_tool_profile("修复 bug", default="office") == "office"

    def test_resolve_task_profile_sets_coding_budget(self):
        from entelechy.tools.profiles import resolve_task_profile

        policy = {"tool_profile": "core", "max_iterations": 15, "max_tool_calls": 50}
        chosen = resolve_task_profile("修复测试失败并提交代码", policy)
        assert chosen == "coding"
        assert policy["tool_profile"] == "coding"
        # Explicit user budgets are respected, never silently raised.
        assert policy["max_iterations"] == 15
        assert policy["max_tool_calls"] == 50
        assert policy["auto_plan"] is True

        # Missing budgets receive profile defaults.
        policy2 = {"tool_profile": "core"}
        assert resolve_task_profile("写一份周报", policy2) == "core"
        assert policy2["max_iterations"] == 30
        assert policy2["max_tool_calls"] == 60
        assert policy2["auto_plan"] is True

        coding_defaults = {"tool_profile": "core"}
        resolve_task_profile("修复 bug", coding_defaults)
        assert coding_defaults["max_iterations"] == 45
        assert coding_defaults["max_tool_calls"] == 80

        # explicit override wins
        policy3 = {"tool_profile": "core", "auto_plan": False}
        assert resolve_task_profile("修复 bug", policy3, explicit="web") == "web"
        assert policy3["tool_profile"] == "web"
        assert policy3["auto_plan"] is False

    def test_task_request_accepts_tool_profile_field(self):
        from entelechy.api_server import TaskRequest

        req = TaskRequest(task="修复 bug", tool_profile="coding")
        assert req.tool_profile == "coding"
        assert TaskRequest(task="普通任务").tool_profile is None


class TestDesignA11yBaseline:
    def test_no_low_contrast_light_theme_greys_remain(self):
        css = "\n".join(
            p.read_text(encoding="utf-8") for p in (ROOT / "client/src/styles").glob("*.css")
        )
        for bad in ("#969696", "#a1a1a1", "#a2a2a2", "#8b8b86"):
            assert not re.search(rf"(?<![-a-z])color:\s*{bad}\b", css, re.I), bad

    def test_no_css_font_size_below_12px(self):
        offline = []
        for p in (ROOT / "client/src/styles").glob("*.css"):
            for m in re.finditer(r"font-size:\s*([0-9.]+)px", p.read_text(encoding="utf-8")):
                if float(m.group(1)) < 12:
                    offline.append((p.name, m.group(0)))
        assert offline == [], offline

    def test_global_focus_visible_ring_exists(self):
        css = (ROOT / "client/src/styles/layers/08-a11y.css").read_text(encoding="utf-8")
        assert ":focus-visible" in css
        assert "outline: 2px solid var(--accent)" in css


class TestNativePptCharts:
    def test_local_chart_has_embedded_workbook(self, tmp_path, monkeypatch):
        from entelechy.tools import document_gen

        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        res = asyncio.run(
            document_gen.make_pptx(
                title="原生图表",
                filename="native_chart",
                slides=[{
                    "title": "趋势",
                    "layout": "chart",
                    "chart": {
                        "type": "line",
                        "labels": ["一月", "二月"],
                        "values": ["10", "20"],
                        "values2": ["5", "8"],
                        "series_names": ["收入", "成本"],
                    },
                }],
            )
        )
        assert res["success"] is True, res
        path = tmp_path / "native_chart.pptx"
        prs = Presentation(str(path))
        chart_shapes = [sh for sh in prs.slides[1].shapes if getattr(sh, "has_chart", False)]
        assert chart_shapes
        chart = chart_shapes[0].chart
        assert len(chart.plots[0].series) == 2
        with zipfile.ZipFile(path) as z:
            names = z.namelist()
        assert any(n.startswith("ppt/charts/chart") and n.endswith(".xml") for n in names)
        assert any(n.startswith("ppt/embeddings/") for n in names)

    def test_artifact_native_chart_has_chart_slide(self, tmp_path, monkeypatch):
        from entelechy.artifacts import generate as artifact_generate

        monkeypatch.setattr(artifact_generate, "generated_root", lambda: tmp_path)

        class FakeStore:
            def create_artifact(self, **kwargs):
                out = {"id": "x", **kwargs}
                out.update(kwargs.get("metadata") or {})
                return out

        monkeypatch.setattr(artifact_generate, "ArtifactStore", lambda: FakeStore())
        result = artifact_generate.create_pptx_artifact(
            {
                "title": "图表",
                "slides": [{
                    "title": "指标",
                    "layout": "chart",
                    "chart": {"type": "bar", "labels": ["A", "B"], "values": ["1", "2"]},
                }],
            },
            filename="native_artifact.pptx",
        )
        prs = Presentation(str(tmp_path / result["name"]))
        assert any(getattr(sh, "has_chart", False) for sh in prs.slides[1].shapes)


class TestResearchSources:
    def test_source_quality_tiers(self):
        from entelechy.research.deep_research import source_quality

        assert source_quality("https://www.stats.gov.cn/sj/zxfb/1.html")["score"] == 5
        assert source_quality("https://www.caixin.com/2026/1.html")["score"] == 4
        assert source_quality("https://example-blog.org/post")["score"] == 3
        assert source_quality("https://example-blog.org/post")["tier"] == "general"

    def test_research_result_includes_source_summary_and_quality(self, tmp_path, monkeypatch):
        from entelechy.research import deep_research
        from entelechy.tools import document_gen

        monkeypatch.setattr(deep_research, "get_generated_dir", lambda: tmp_path)
        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)

        class FakeLLM:
            async def chat(self, messages, **kwargs):
                return SimpleNamespace(
                    content=(
                        "# 主题\n\n## 执行摘要\n\n摘要有依据。\n\n## 背景\n\n背景。\n\n"
                        "## 关键发现\n\n- 事实 [统计局](https://www.stats.gov.cn/1.html)\n\n"
                        "## 争议与风险\n\n谨慎。\n\n## 建议与展望\n\n继续观察。\n"
                    )
                )

            async def close(self):
                return None

        async def fake_facet(facet, config, max_sources, timeout_per):
            f = "- 事实 [统计局](https://www.stats.gov.cn/1.html)"
            return {"facet": facet, "findings": f, "sources": deep_research.extract_sources(f)}

        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: FakeLLM())
        monkeypatch.setattr(deep_research, "research_facet", fake_facet)
        result = asyncio.run(
            deep_research.run_deep_research("主题", SimpleNamespace(), facets=["现状"])
        )
        assert result["success"] is True
        assert result["sources"][0]["quality"]["tier"] == "official"
        assert result["source_summary"]["total"] == 1
        assert result["source_summary"]["authoritative"] == 1
