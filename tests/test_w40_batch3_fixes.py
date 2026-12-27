"""W40: third rectification batch — claim coverage, single facet API, PPT layout QA."""
from __future__ import annotations

import asyncio
import re
from pathlib import Path

from pptx import Presentation
from pptx.util import Inches

ROOT = Path(__file__).resolve().parents[1]


class TestClaimCoverage:
    def test_claim_coverage_splits_cited_and_uncited_claims(self):
        from entelechy.research.deep_research import audit_citations

        report = (
            "## 执行摘要\n\n"
            "整体价格温和回升，核心 CPI 保持稳定。\n\n"
            "## 背景\n\n"
            "背景段落没有任何来源引用。\n\n"
            "## 关键发现\n\n"
            "- 一季度 CPI 上涨 0.8% [统计局](https://www.stats.gov.cn/1.html)\n"
            "- 二季度 PPI 降幅收窄 [财新](https://www.caixin.com/2.html)\n"
            "- 没有链接的结论句\n\n"
            "## 建议与展望\n\n"
            "后续走势仍需观察两个季度。\n\n"
            "## 参考来源\n\n"
            "- 统计局 https://www.stats.gov.cn/1.html\n"
        )
        audit = audit_citations(report, [{"url": "https://www.stats.gov.cn/1.html"}])
        cov = audit["claim_coverage"]
        assert cov["total_claims"] >= 5
        assert cov["cited_claims"] == 2
        assert cov["uncited_claims"] == cov["total_claims"] - 2
        assert cov["sections_total"] >= 4
        assert "背景" in cov["sections_missing_citations"]
        assert 0 < cov["coverage"] < 1

    def test_all_cited_report_has_full_coverage(self):
        from entelechy.research.deep_research import _audit_claim_coverage

        report = (
            "## 关键发现\n\n"
            "- 事实一 [来源](https://a.example/1)\n"
            "- 事实二 [来源](https://a.example/2)\n"
        )
        cov = _audit_claim_coverage(report)
        assert cov["total_claims"] == 2
        assert cov["cited_claims"] == 2
        assert cov["coverage"] == 1.0

    def test_single_facet_endpoint_registered(self):
        src = (ROOT / "entelechy/api_server.py").read_text(encoding="utf-8")
        src += (ROOT / "entelechy/api_automations_research_routes.py").read_text(encoding="utf-8")
        assert '@app.post("/research/facet")' in src
        assert "research_facet(facet" in src


class TestPptLayoutQa:
    def test_normal_deck_passes_layout_audit(self, tmp_path, monkeypatch):
        from entelechy.artifacts.verifier import audit_pptx_layout, verify_artifact_file
        from entelechy.tools import document_gen

        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        res = asyncio.run(
            document_gen.make_pptx(
                title="正常演示",
                filename="qa_ok",
                slides=[
                    {"title": "要点", "layout": "bullets", "bullets": ["要点一", "要点二"], "notes": "讲稿"},
                    {"title": "趋势", "layout": "chart", "chart": {"type": "bar", "labels": ["甲", "乙"], "values": [1, 2]}},
                ],
            )
        )
        assert res["success"] is True, res
        path = tmp_path / "qa_ok.pptx"
        audit = audit_pptx_layout(path)
        assert audit["ok"] is True, audit
        assert audit["slide_count"] == 3
        assert audit["native_charts"] == 1
        assert audit["slides_with_notes"] == 1
        assert audit["score"] == 100

        verdict = verify_artifact_file(path)
        assert verdict["verified_success"] is True
        assert verdict["layout_audit"]["ok"] is True
        check_ids = {c["id"] for c in verdict["checks"]}
        assert "layout_qa" in check_ids

    def test_bad_deck_flags_empty_slide_and_long_title(self, tmp_path):
        from entelechy.artifacts.verifier import audit_pptx_layout

        prs = Presentation()
        prs.slides.add_slide(prs.slide_layouts[6])  # intentionally empty
        s = prs.slides.add_slide(prs.slide_layouts[6])
        tb = s.shapes.add_textbox(Inches(0.5), Inches(0.4), Inches(8), Inches(0.8))
        tb.text_frame.text = "这是一个极其冗长的标题" * 8
        s2 = prs.slides.add_slide(prs.slide_layouts[6])
        tb2 = s2.shapes.add_textbox(Inches(0.5), Inches(1.5), Inches(4), Inches(2))
        tb2.text_frame.text = "很长的正文内容" * 120
        path = tmp_path / "bad.pptx"
        prs.save(path)
        audit = audit_pptx_layout(path)
        codes = {i["code"] for i in audit["issues"]}
        assert "empty_slide" in codes
        assert "title_overflow_risk" in codes
        assert "text_overflow_risk" in codes
        assert audit["ok"] is False
        assert audit["score"] < 100


class TestCssCleanup:
    def test_no_outline_none_left(self):
        css = "\n".join(
            p.read_text(encoding="utf-8") for p in (ROOT / "client/src/styles").glob("*.css")
        )
        assert not re.search(r"outline\s*:\s*none", css, re.I)
        assert ":focus-visible" in (ROOT / "client/src/styles/layers/08-a11y.css").read_text(encoding="utf-8")
