"""W39: second rectification batch — iterative research reflection + PPT brand templates."""
from __future__ import annotations

import asyncio
import json
from types import SimpleNamespace

from pptx import Presentation


class TestIterativeResearchReflection:
    def test_weak_sources_trigger_second_search_wave(self, monkeypatch):
        from entelechy.research import deep_research

        search_calls: list[str] = []

        async def fake_search(query, **kwargs):
            search_calls.append(query)
            if len(search_calls) == 1:
                return {
                    "results": [{
                        "title": "普通博客",
                        "link": "https://blog.example.org/a",
                        "snippet": "初步数据",
                    }]
                }
            return {
                "results": [{
                    "title": "国家统计局",
                    "link": "https://www.stats.gov.cn/sj/zxfb/2026.html",
                    "snippet": "官方统计",
                }]
            }

        class RefiningLLM:
            def __init__(self):
                self.calls = 0

            async def chat(self, messages, **kwargs):
                self.calls += 1
                content = messages[0].content
                if "补充检索" in content or "官方/学术" in content and self.calls > 1:
                    return SimpleNamespace(
                        content=(
                            "- 官方统计 [国家统计局](https://www.stats.gov.cn/sj/zxfb/2026.html)\n"
                            "- 初步事实 [普通博客](https://blog.example.org/a)"
                        )
                    )
                return SimpleNamespace(content="- 初步事实 [普通博客](https://blog.example.org/a)")

            async def close(self):
                return None

        llm = RefiningLLM()
        monkeypatch.setattr(deep_research, "web_search", fake_search)
        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: llm)
        res = asyncio.run(deep_research.research_facet("2025年CPI走势", SimpleNamespace(), 4, 30))
        assert res["rounds"] == 2
        assert len(search_calls) >= 2
        urls = [s["url"] for s in res["sources"]]
        assert "https://www.stats.gov.cn/sj/zxfb/2026.html" in urls
        assert any(s["quality"]["tier"] == "official" for s in res["sources"])

    def test_strong_sources_skip_reflection(self, monkeypatch):
        from entelechy.research import deep_research

        calls = 0

        async def fake_search(query, **kwargs):
            nonlocal calls
            calls += 1
            return {
                "results": [
                    {"title": "统计局", "link": "https://www.stats.gov.cn/1.html", "snippet": "a"},
                    {"title": "财新", "link": "https://www.caixin.com/2.html", "snippet": "b"},
                    {"title": "新华", "link": "https://www.xinhuanet.com/3.html", "snippet": "c"},
                ]
            }

        class GoodLLM:
            async def chat(self, messages, **kwargs):
                return SimpleNamespace(content=(
                    "- 事实一 [统计局](https://www.stats.gov.cn/1.html)\n"
                    "- 事实二 [财新](https://www.caixin.com/2.html)\n"
                    "- 事实三 [新华](https://www.xinhuanet.com/3.html)"
                ))

            async def close(self):
                return None

        monkeypatch.setattr(deep_research, "web_search", fake_search)
        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: GoodLLM())
        res = asyncio.run(deep_research.research_facet("2025年CPI走势", SimpleNamespace(), 4, 30))
        assert res["rounds"] == 1
        assert calls == 1
        assert len(res["sources"]) == 3


class TestPptBrandTemplates:
    def test_builtin_scenario_templates_listed(self):
        from entelechy.artifacts.templates import list_templates

        pptx_ids = {t["id"] for t in list_templates("pptx")}
        assert {"briefing", "executive", "review", "academic", "product", "minimal"} <= pptx_ids

    def test_custom_brand_json_template_and_colors(self, tmp_path, monkeypatch):
        from entelechy.artifacts import generate as artifact_generate
        from entelechy.artifacts.templates import get_template, list_templates

        monkeypatch.setenv("ENTELECHY_TEMPLATES_DIR", str(tmp_path))
        (tmp_path / "mybrand.json").write_text(
            json.dumps({
                "id": "mybrand",
                "kind": "pptx",
                "name": "我的品牌",
                "description": "客户品牌模板",
                "theme": "blue",
                "colors": {
                    "accent": "#123456",
                    "bg": "#F7F9FC",
                    "heading": "#0F172A",
                    "muted": "#64748B",
                },
            }),
            encoding="utf-8",
        )
        assert any(t["id"] == "mybrand" and t.get("custom") for t in list_templates("pptx"))
        tmpl = get_template("pptx", "mybrand")
        assert tmpl["name"] == "我的品牌"
        assert tmpl["colors"]["accent"] == "#123456"

        monkeypatch.setattr(artifact_generate, "generated_root", lambda: tmp_path / "out")

        class FakeStore:
            def create_artifact(self, **kwargs):
                out = {"id": "brand-test", **kwargs}
                out.update(kwargs.get("metadata") or {})
                return out

        monkeypatch.setattr(artifact_generate, "ArtifactStore", lambda: FakeStore())
        result = artifact_generate.create_pptx_artifact(
            {"title": "品牌演示", "slides": [{"title": "页一", "bullets": ["要点"]}]},
            template="mybrand",
            filename="brand_deck.pptx",
        )
        prs = Presentation(str(tmp_path / "out" / result["name"]))
        cover = prs.slides[0]
        fills = []
        for sh in cover.shapes:
            try:
                if sh.fill.type is not None:
                    fills.append(str(sh.fill.fore_color.rgb))
            except Exception:
                continue
        assert "123456" in fills, fills
