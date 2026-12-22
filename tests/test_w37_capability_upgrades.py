"""W37: data analysis / PPT / deep-research capability upgrades."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pandas as pd
import pytest
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE


class TestPythonAnalysisUpgrade:
    def test_auto_saves_open_figures_and_isolates_outputs(self, tmp_path, monkeypatch):
        from entelechy.tools import document_gen

        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        code = (
            "import matplotlib.pyplot as plt\n"
            "plt.figure(); plt.plot([1, 2], [1, 3]); plt.title('中文测试'); plt.savefig('explicit.png')\n"
            "plt.figure(); plt.bar(['甲', '乙'], [2, 3]); plt.title('自动保存图'); plt.show()\n"
            "print('ANALYSIS_OK')\n"
        )
        res = asyncio.run(document_gen.run_python_analysis(code, filename="demo"))
        assert res["success"] is True, res
        assert "ANALYSIS_OK" in res["stdout"]
        names = {f["name"] for f in res["files"]}
        assert "explicit.png" in names
        assert "demo_fig1.png" in names
        assert len(names) == 2  # saved figure is not duplicated by auto-save

        res2 = asyncio.run(document_gen.run_python_analysis("print('second run')", filename="demo2"))
        assert res2["success"] is True
        assert res2["files"] == []  # no stale files from the previous run


class TestSpreadsheetProfile:
    def test_profile_csv_gbk_duplicates_missing_and_correlation(self, tmp_path):
        from entelechy.tools.file_tools import analyze_spreadsheet

        csv_path = tmp_path / "macro.csv"
        csv_path.write_text(
            "地区,年份,收入,消费\n"
            "北京,2020,100,70\n"
            "北京,2021,110,75\n"
            "上海,2020,120,80\n"
            "上海,2021,130,85\n"
            "上海,2021,130,85\n",
            encoding="gb18030",
        )
        res = asyncio.run(analyze_spreadsheet(str(csv_path), context={"workspace": str(tmp_path)}))
        assert res["success"] is True, res
        assert res["metadata"]["encoding"] == "gb18030"
        assert res["metadata"]["row_count"] == 5
        sheet = res["profile"]["sheets"][0]
        assert sheet["duplicates"] == 1
        assert any(c["a"] == "收入" and c["b"] == "消费" for c in sheet["strong_correlations"])
        assert "数值统计" in res["text"] and "数据预览" in res["text"]
        assert res["tables"][0] == ["地区", "年份", "收入", "消费"]

    def test_profile_reads_all_excel_sheets_and_missing_values(self, tmp_path):
        from entelechy.tools.file_tools import analyze_spreadsheet

        xlsx = tmp_path / "book.xlsx"
        with pd.ExcelWriter(xlsx, engine="openpyxl") as writer:
            pd.DataFrame({"a": [1, 2, None], "b": ["x", "y", "z"]}).to_excel(
                writer, sheet_name="SheetA", index=False
            )
            pd.DataFrame({"k": [10, 20], "m": [0.5, 0.7]}).to_excel(
                writer, sheet_name="SheetB", index=False
            )
        res = asyncio.run(analyze_spreadsheet(str(xlsx), context={"workspace": str(tmp_path)}))
        assert res["success"] is True, res
        assert res["metadata"]["sheet_names"] == ["SheetA", "SheetB"]
        assert res["metadata"]["sheet_count"] == 2
        sheet_a = res["profile"]["sheets"][0]
        col_a = next(c for c in sheet_a["column_info"] if c["name"] == "a")
        assert col_a["missing"] == 1
        assert "SheetB" in res["text"]


class TestPptxUpgrade:
    def test_chart_accepts_numeric_strings_and_series_names(self, tmp_path, monkeypatch):
        from entelechy.tools import document_gen

        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        res = asyncio.run(
            document_gen.make_pptx(
                title="图表测试",
                subtitle="中文副标题",
                filename="chart_deck",
                slides=[
                    {
                        "title": "收入与成本",
                        "layout": "chart",
                        "chart": {
                            "type": "bar",
                            "labels": ["一月", "二月"],
                            "values": ["1,200", "1,500"],
                            "values2": ["900", "1,100"],
                            "series_names": ["收入", "成本"],
                            "title": "月度对比",
                        },
                    }
                ],
            )
        )
        assert res["success"] is True, res
        path = tmp_path / "chart_deck.pptx"
        assert path.is_file()
        prs = Presentation(str(path))
        slide = prs.slides[1]
        chart_shapes = [sh for sh in slide.shapes if getattr(sh, "has_chart", False)]
        assert chart_shapes, "expected a native editable PPT chart"
        chart = chart_shapes[0].chart
        assert len(chart.plots[0].series) == 2
        assert prs.core_properties.title == "图表测试"
        assert prs.core_properties.author == "Entelechy"

    def test_table_handles_ragged_long_rows_without_overflow(self, tmp_path, monkeypatch):
        from entelechy.tools import document_gen

        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        rows = [[f"r{i}", f"名称{i}", i, "extra", "more"] for i in range(15)]
        res = asyncio.run(
            document_gen.make_pptx(
                title="表格测试",
                filename="table_deck",
                slides=[{
                    "title": "明细",
                    "layout": "table",
                    "table": {"headers": ["编号", "名称", "数值"], "rows": rows},
                }],
            )
        )
        assert res["success"] is True, res
        prs = Presentation(str(tmp_path / "table_deck.pptx"))
        slide = prs.slides[1]
        tables = [sh.table for sh in slide.shapes if sh.has_table]
        assert len(tables) == 1
        t = tables[0]
        assert len(t.columns) == 3
        assert len(t.rows) == 14  # header + 12 rows + ellipsis row
        assert t.cell(13, 0).text == "…"
        assert t.cell(1, 2).text == "0"

    def test_dense_bullets_auto_shrink(self, tmp_path, monkeypatch):
        from entelechy.tools import document_gen

        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        slides = [{"title": "要点", "layout": "bullets", "bullets": [f"第{i}条要点" * 8 for i in range(10)]}]
        res = asyncio.run(document_gen.make_pptx(title="字号测试", filename="dense", slides=slides))
        assert res["success"] is True, res
        prs = Presentation(str(tmp_path / "dense.pptx"))
        sizes = [
            run.font.size.pt
            for sh in prs.slides[1].shapes
            if sh.has_text_frame
            for p in sh.text_frame.paragraphs
            for run in p.runs
            if run.font.size is not None and "第" in run.text
        ]
        assert sizes and max(sizes) <= 15


class TestDeepResearchUpgrade:
    def test_source_extraction_references_and_citation_audit(self):
        from entelechy.research.deep_research import (
            _ensure_references,
            audit_citations,
            extract_sources,
        )

        text = (
            "事实A [报告](https://example.com/a)。重复 https://example.com/a "
            "和 <https://example.com/b>。"
        )
        sources = extract_sources(text)
        assert [s["url"] for s in sources] == ["https://example.com/a", "https://example.com/b"]
        assert sources[0]["title"] == "报告"
        report = _ensure_references("# 标题\n\n正文", sources)
        assert "## 参考来源" in report
        assert "1. [报告](https://example.com/a)" in report
        audit = audit_citations(report + "\n[假](https://fake.example/x)", sources)
        assert audit["grounded"] is False
        assert "https://fake.example/x" in audit["unverified"]
        assert audit["verified_count"] >= 2

    def test_run_deep_research_exports_md_docx_pptx_with_audit(self, tmp_path, monkeypatch):
        from entelechy.research import deep_research
        from entelechy.tools import document_gen

        monkeypatch.setattr(deep_research, "get_generated_dir", lambda: tmp_path)
        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)

        class FakeLLM:
            async def chat(self, messages, **kwargs):
                content = (
                    "# 测试主题\n\n## 执行摘要\n\n摘要内容，说明研究背景、主要结论及其对决策的意义。\n\n"
                    "## 背景\n\n背景说明，介绍行业环境、数据来源与研究范围。\n\n"
                    "## 关键发现\n\n"
                    "- 事实A [报告](https://ok.example/a)\n"
                    "- 虚构引用 [假](https://fake.example/x)\n\n"
                    "## 争议与风险\n\n存在不确定性，需关注政策、口径与样本偏差。\n\n"
                    "## 建议与展望\n\n持续跟踪数据与政策变化，并在下一阶段补充更多来源交叉验证。\n"
                )
                return SimpleNamespace(content=content)

            async def close(self):
                return None

        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: FakeLLM())

        async def fake_facet(facet, config, max_sources, timeout_per):
            if "失败" in facet:
                return {"facet": facet, "findings": "（研究失败：timeout）", "sources": []}
            findings = "- 事实A [报告](https://ok.example/a)\n- 事实B https://ok.example/b"
            return {"facet": facet, "findings": findings, "sources": deep_research.extract_sources(findings)}

        monkeypatch.setattr(deep_research, "research_facet", fake_facet)

        result = asyncio.run(
            deep_research.run_deep_research(
                "测试主题",
                config=SimpleNamespace(),
                facets=["角度一", "失败角度"],
                export_pptx=True,
            )
        )
        assert result["success"] is True, result
        assert result["source_count"] == 2
        assert result["report_complete"] is True
        assert "## 参考来源" in result["report"]
        assert result["citation_audit"]["grounded"] is False
        assert "https://fake.example/x" in result["citation_audit"]["unverified"]
        assert result["failed_facets"] == ["失败角度"]
        assert result["docx"]["url"].endswith(result["docx"]["filename"])
        assert (tmp_path / result["docx"]["filename"]).is_file()
        assert result["pptx"]["url"].endswith(result["pptx"]["filename"])
        pptx_path = tmp_path / result["pptx"]["filename"]
        assert pptx_path.is_file()
        assert len(Presentation(str(pptx_path)).slides) >= 2
        assert (tmp_path / result["filename"]).is_file()

    def test_incomplete_synthesis_retries_and_flags_warning(self, tmp_path, monkeypatch):
        from entelechy.research import deep_research
        from entelechy.tools import document_gen

        monkeypatch.setattr(deep_research, "get_generated_dir", lambda: tmp_path)
        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        calls = []

        class TruncatedLLM:
            async def chat(self, messages, **kwargs):
                calls.append(kwargs)
                return SimpleNamespace(content="# 主题\n\n## 执行摘要\n\n只有摘要并且被截断")

            async def close(self):
                return None

        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: TruncatedLLM())

        async def fake_plan(*a, **k):
            return ["角度"]

        monkeypatch.setattr(deep_research, "plan_facets", fake_plan)

        async def fake_facet(facet, config, max_sources, timeout_per):
            return {
                "facet": facet,
                "findings": "- 事实 [源](https://ok.example/a)",
                "sources": [{"title": "源", "url": "https://ok.example/a"}],
            }

        monkeypatch.setattr(deep_research, "research_facet", fake_facet)
        result = asyncio.run(deep_research.run_deep_research("主题", config=SimpleNamespace()))
        assert len(calls) == 3  # synthesis attempt + retry + repair pass
        assert calls[0]["reasoning_effort"] == "low"
        assert result["report_complete"] is False
        assert "报告可能未完整生成" in result["report"]
        assert "## 参考来源" in result["report"]

    def test_completeness_requires_headings_not_body_keywords(self):
        from entelechy.research.deep_research import (
            _is_report_complete,
            _missing_required_sections,
        )

        truncated = (
            "# 标题\n\n## 1. 执行摘要\n\n说明风险与建议。\n\n## 2. 背景\n\n背景。\n\n"
            "## 3. 关键发现\n\n" + "正文内容。" * 40
        )
        assert _missing_required_sections(truncated) == ["争议与风险", "建议与展望"]
        assert _is_report_complete(truncated) is False

    def test_deck_spec_skips_preamble_rules_and_uses_top_level_agenda(self):
        from entelechy.research.deep_research import _markdown_to_deck_spec

        report = (
            "# 标题\n\n**报告撰写：研究主编**\n\n---\n\n"
            "## 1) 执行摘要\n\n摘要段落。\n\n## 2) 背景\n\n背景段落。\n"
        )
        spec = _markdown_to_deck_spec("主题", report)
        titles = [s["title"] for s in spec["slides"]]
        assert "概述" not in titles
        assert spec["slides"][0]["layout"] == "agenda"
        assert spec["slides"][0]["agenda"] == ["1) 执行摘要", "2) 背景"]
        all_bullets = [b for s in spec["slides"] for b in s.get("bullets", [])]
        assert all(b != "---" for b in all_bullets)


class TestResearchFacet:
    def test_truncated_llm_answer_falls_back_to_complete_links(self, monkeypatch):
        from entelechy.research import deep_research

        async def fake_web_search(facet, max_results=8, fetch_content=True, **kwargs):
            return {
                "results": [
                    {
                        "title": "国家统计局：2025年CPI总体平稳",
                        "link": "https://www.stats.gov.cn/sj/zxfbhjd/202601/t20260119_1962341.html",
                        "snippet": "2025年全年CPI同比持平。",
                        "content": "详细内容" * 20,
                    },
                    {
                        "title": "2025年我国CPI与上年持平",
                        "link": "https://news.10jqka.com.cn/20260113/c673956179.shtml",
                        "snippet": "国家统计局发布数据。",
                    },
                ]
            }

        class TruncatingLLM:
            async def chat(self, messages, **kwargs):
                return SimpleNamespace(
                    content="- **2025年CPI持平**。[中国青年网](http://news.youth.cn/jsxw/202601/t2"
                )

            async def close(self):
                return None

        monkeypatch.setattr(deep_research, "web_search", fake_web_search)
        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: TruncatingLLM())

        res = asyncio.run(deep_research.research_facet("2025年CPI走势", SimpleNamespace(), 3, 30))
        assert not deep_research._has_unclosed_markdown_link(res["findings"])
        links = [s["url"] for s in res["sources"]]
        assert "https://www.stats.gov.cn/sj/zxfbhjd/202601/t20260119_1962341.html" in links
        assert len(links) == 2
        assert "国家统计局" in res["findings"]

    def test_no_search_results_returns_failure_not_fabrication(self, monkeypatch):
        from entelechy.research import deep_research

        async def empty_search(*args, **kwargs):
            return {"results": []}

        monkeypatch.setattr(deep_research, "web_search", empty_search)
        res = asyncio.run(deep_research.research_facet("x", SimpleNamespace(), 3, 30))
        assert res["sources"] == []
        assert res["findings"].startswith("（研究失败")


class TestDocxAndArtifactUpgrade:
    def test_make_docx_renders_markdown_bullets_bold_links_and_tables(self, tmp_path, monkeypatch):
        from docx import Document
        from entelechy.tools import document_gen

        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        sections = [{
            "heading": "核心发现",
            "body": [
                "- 2025年CPI同比 **持平**，详见 [国家统计局](https://www.stats.gov.cn/report)。",
                "| 指标 | 数值 |",
                "| --- | --- |",
                "| CPI | 0.0% |",
                "| PPI | -2.0% |",
            ],
        }]
        res = asyncio.run(document_gen.make_docx("测试报告", sections=sections, filename="md_report"))
        assert res["success"] is True, res
        doc = Document(str(tmp_path / "md_report.docx"))
        texts = [p.text for p in doc.paragraphs]
        assert any("持平" in t and "**" not in t for t in texts)
        # real hyperlink relationship emitted
        rels = [r for r in doc.part.rels.values() if "hyperlink" in r.reltype]
        assert any("stats.gov.cn/report" in r.target_ref for r in rels)
        assert len(doc.tables) == 1
        assert doc.tables[0].cell(1, 0).text == "CPI"

    def test_run_python_analysis_accepts_excel_input(self, tmp_path, monkeypatch):
        from entelechy.tools import document_gen

        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        xlsx = tmp_path / "source.xlsx"
        pd.DataFrame({"x": [1, 2, 3], "y": [2, 4, 6]}).to_excel(xlsx, index=False)
        code = (
            "import pandas as pd\n"
            "df = pd.read_excel('input_data.xlsx')\n"
            "print('EXCEL_ROWS', len(df))\n"
        )
        res = asyncio.run(document_gen.run_python_analysis(code, filename="xl", input_data=str(xlsx)))
        assert res["success"] is True, res
        assert res["input_file"] == "input_data.xlsx"
        assert "EXCEL_ROWS 3" in res["stdout"]
        assert res["files"] == []

    def test_artifact_pptx_supports_chart_kpi_agenda_steps_cards(self, tmp_path, monkeypatch):
        from entelechy.artifacts import generate as artifact_generate

        monkeypatch.setattr(artifact_generate, "generated_root", lambda: tmp_path)

        class FakeStore:
            def create_artifact(self, **kwargs):
                out = {"id": "test-artifact", **kwargs}
                out.update(kwargs.get("metadata") or {})
                return out

        monkeypatch.setattr(artifact_generate, "ArtifactStore", lambda: FakeStore())
        result = artifact_generate.create_pptx_artifact(
            {
                "title": "能力测试",
                "slides": [
                    {"title": "目录", "layout": "agenda", "agenda": ["背景", "发现", "建议"]},
                    {
                        "title": "指标",
                        "layout": "kpi",
                        "kpis": [
                            {"value": "261.5万", "label": "出口量", "delta": "+100%"},
                            {"value": "41%", "label": "占比"},
                        ],
                    },
                    {
                        "title": "趋势",
                        "layout": "chart",
                        "chart": {"type": "bar", "labels": ["一月", "二月"], "values": ["100", "120"]},
                    },
                    {"title": "路径", "layout": "steps", "steps": ["发现问题", "分析原因", "提出建议"]},
                    {
                        "title": "要点",
                        "layout": "cards",
                        "cards": [{"title": "政策", "body": "关注补贴变化"}, {"title": "市场", "body": "欧洲与东南亚"}],
                    },
                ],
            },
            filename="artifact_caps.pptx",
        )
        assert result["name"].endswith(".pptx")
        path = tmp_path / result["name"]
        assert path.is_file()
        prs = Presentation(str(path))
        assert len(prs.slides) == 6  # cover + 5 layouts
        chart_slide = prs.slides[3]
        assert any(getattr(sh, "has_chart", False) for sh in chart_slide.shapes)


class TestResearchDeckEnrichment:
    def test_deck_spec_parses_tables_notes_and_continuation_slides(self):
        from entelechy.research.deep_research import _markdown_to_deck_spec

        bullets = "\n".join(f"- 要点{i} 内容说明 [来源](https://example.com/{i})" for i in range(8))
        report = (
            "# 标题\n\n## 1. 关键发现\n\n" + bullets + "\n\n"
            "| 指标 | 数值 |\n| --- | --- |\n| CPI | 0.0% |\n| PPI | -2.0% |\n\n"
            "## 2. 建议与展望\n\n建议段落一。\n"
        )
        spec = _markdown_to_deck_spec("主题", report)
        titles = [s["title"] for s in spec["slides"]]
        assert "1. 关键发现" in titles
        assert "1. 关键发现（续）" in titles
        table_slides = [s for s in spec["slides"] if s.get("layout") == "table"]
        assert len(table_slides) == 1
        assert table_slides[0]["table"]["headers"] == ["指标", "数值"]
        assert table_slides[0]["table"]["rows"] == [["CPI", "0.0%"], ["PPI", "-2.0%"]]
        notes_slides = [s for s in spec["slides"] if s.get("layout") == "bullets" and s.get("title", "").startswith("1.")]
        assert notes_slides and "要点0" in notes_slides[0]["notes"]

    def test_research_facet_uses_parallel_multi_query(self, monkeypatch):
        from entelechy.research import deep_research

        seen = []

        async def fake_search(query, **kwargs):
            seen.append((query, kwargs.get("queries")))
            return {
                "results": [{
                    "title": "来源A",
                    "link": "https://example.com/a",
                    "snippet": "事实A",
                }]
            }

        class GoodLLM:
            async def chat(self, messages, **kwargs):
                return SimpleNamespace(content="- 事实A [来源A](https://example.com/a)")

            async def close(self):
                return None

        monkeypatch.setattr(deep_research, "web_search", fake_search)
        monkeypatch.setattr(deep_research, "create_adapter", lambda cfg: GoodLLM())
        res = asyncio.run(deep_research.research_facet("中国CPI走势", SimpleNamespace(), 4, 30))
        assert seen and "中国CPI走势 最新 数据 分析" in (seen[0][1] or [])
        assert [s["url"] for s in res["sources"]] == ["https://example.com/a"]


class TestPptxNotesAndFrozenPackaging:
    def test_make_pptx_persists_speaker_notes(self, tmp_path, monkeypatch):
        from entelechy.tools import document_gen

        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        res = asyncio.run(
            document_gen.make_pptx(
                title="备注测试",
                filename="notes_deck",
                slides=[{"title": "要点", "layout": "bullets", "bullets": ["A"], "notes": "演讲者备注内容"}],
            )
        )
        assert res["success"] is True, res
        prs = Presentation(str(tmp_path / "notes_deck.pptx"))
        slide = prs.slides[1]
        assert slide.has_notes_slide
        assert slide.notes_slide.notes_text_frame.text == "演讲者备注内容"

    def test_frozen_spec_bundles_pptx_oxml_dir_for_templates(self):
        spec = (Path(__file__).resolve().parents[1] / "client/packaging/entelechy-backend.spec").read_text(encoding="utf-8")
        assert '"pptx/oxml"' in spec
        assert 'templates' in spec and 'oxml' in spec


class TestWebFetchUpgrade:
    def test_decode_gbk_html_meta_charset(self):
        from entelechy.tools.web_fetch import _decode_response_text

        html = '<html><head><meta charset="gb2312"></head><body>中文经济学</body></html>'
        raw = html.encode("gb18030")

        class FakeResp:
            content = raw
            headers = {"content-type": "text/html"}
            text = raw.decode("latin1")

        out = _decode_response_text(FakeResp())
        assert "中文经济学" in out

    def test_extract_pdf_text_with_pymupdf(self):
        from entelechy.tools.web_fetch import _extract_pdf_text

        import fitz

        doc = fitz.open()
        page = doc.new_page()
        page.insert_text((72, 72), "Entelechy Research Report Page 1")
        data = doc.tobytes()
        doc.close()
        title, text, pages = _extract_pdf_text(data, "https://example.com/report.pdf")
        assert pages == 1
        assert "Entelechy Research Report" in text
        assert title

    def test_web_fetch_default_still_rejects_pdf_binary(self):
        from entelechy.tools.web_fetch import web_fetch

        res = asyncio.run(web_fetch("https://example.com/file.pdf"))
        assert res["success"] is False
        assert "Binary file" in res["error"]
