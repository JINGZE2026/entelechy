"""P1: DOCX render-level visual QA (geometry + optional render audit + integration)."""
from __future__ import annotations

import asyncio

import pytest
from docx import Document
from docx.shared import Inches, Pt
from PIL import Image


def _clean_docx(path) -> None:
    doc = Document()
    doc.add_heading("季度报告", level=1)
    doc.add_paragraph("这是正文内容，用于几何与渲染自检。")
    doc.save(path)


def _wide_table_docx(path) -> None:
    doc = Document()
    doc.add_paragraph("含超宽表格的文档")
    table = doc.add_table(rows=2, cols=3)
    for col in table.columns:
        col.width = Inches(4)  # 3 * 4in = 12in > usable ~6in
    doc.save(path)


def _invalid_margin_docx(path) -> None:
    doc = Document()
    doc.add_paragraph("页边距无效的文档")
    section = doc.sections[0]
    section.left_margin = Inches(5)
    section.right_margin = Inches(5)
    doc.save(path)


def _image_docx(path, image_path, width=None, height=None) -> None:
    doc = Document()
    doc.add_paragraph("含图片的文档")
    doc.add_picture(str(image_path), width=width, height=height)
    doc.save(path)


class TestDocxGeometryAudit:
    def test_clean_docx_passes(self, tmp_path):
        from entelechy.core.docx_render_audit import audit_docx_geometry

        path = tmp_path / "clean.docx"
        _clean_docx(path)
        audit = audit_docx_geometry(path)
        assert audit["kind"] == "docx"
        assert audit["ok"] is True, audit
        assert audit["issues"] == []
        assert audit["issue_count"] == 0
        assert audit["score"] == 100

    def test_invalid_margins_detected(self, tmp_path):
        from entelechy.core.docx_render_audit import audit_docx_geometry

        path = tmp_path / "bad_margins.docx"
        _invalid_margin_docx(path)
        audit = audit_docx_geometry(path)
        codes = {i["code"] for i in audit["issues"]}
        assert "invalid_margins" in codes, audit
        assert audit["ok"] is False
        assert audit["score"] < 100

    def test_oversized_table_detected(self, tmp_path):
        from entelechy.core.docx_render_audit import audit_docx_geometry

        path = tmp_path / "wide_table.docx"
        _wide_table_docx(path)
        audit = audit_docx_geometry(path)
        issues = [i for i in audit["issues"] if i["code"] == "table_too_wide"]
        assert issues, audit
        assert issues[0]["severity"] == "error"
        assert audit["ok"] is False

    def test_oversized_image_detected(self, tmp_path):
        from entelechy.core.docx_render_audit import audit_docx_geometry

        img = tmp_path / "chart.png"
        Image.new("RGB", (200, 100), "blue").save(img)
        wide_path = tmp_path / "wide_img.docx"
        _image_docx(wide_path, img, width=Inches(9))
        wide_audit = audit_docx_geometry(wide_path)
        assert any(i["code"] == "image_overflow" for i in wide_audit["issues"]), wide_audit
        assert wide_audit["ok"] is False

        tall_path = tmp_path / "tall_img.docx"
        _image_docx(tall_path, img, height=Inches(12))
        tall_audit = audit_docx_geometry(tall_path)
        assert any(
            i["code"] == "image_overflow" and "高度" in i["message"]
            for i in tall_audit["issues"]
        ), tall_audit

    def test_blank_page_risks_from_page_breaks(self, tmp_path):
        from entelechy.core.docx_render_audit import audit_docx_geometry

        path = tmp_path / "breaks.docx"
        doc = Document()
        doc.add_paragraph("第一页正文")
        doc.add_page_break()
        doc.add_page_break()  # consecutive breaks -> blank page
        doc.add_paragraph("第二页正文")
        doc.add_page_break()  # trailing break -> blank page at end
        doc.save(path)
        audit = audit_docx_geometry(path)
        risks = [i for i in audit["issues"] if i["code"] == "blank_page_risk"]
        assert len(risks) >= 2, audit
        assert all(i["severity"] == "warn" for i in risks)
        assert audit["ok"] is True  # warnings do not fail the geometry gate

        leading_path = tmp_path / "leading.docx"
        doc2 = Document()
        doc2.add_page_break()
        doc2.add_paragraph("正文")
        doc2.save(leading_path)
        leading = audit_docx_geometry(leading_path)
        assert any(
            i["code"] == "blank_page_risk" and i.get("page") == 1
            for i in leading["issues"]
        ), leading

    def test_empty_docx_detected(self, tmp_path):
        from entelechy.core.docx_render_audit import audit_docx_geometry

        path = tmp_path / "empty.docx"
        Document().save(path)
        audit = audit_docx_geometry(path)
        assert any(
            i["code"] == "empty_document" and i["severity"] == "error"
            for i in audit["issues"]
        ), audit
        assert audit["ok"] is False
        assert audit["score"] < 100

    def test_small_font_warning(self, tmp_path):
        from entelechy.core.docx_render_audit import audit_docx_geometry

        path = tmp_path / "small_font.docx"
        doc = Document()
        para = doc.add_paragraph()
        run = para.add_run("很小的字")
        run.font.size = Pt(5)
        doc.save(path)
        audit = audit_docx_geometry(path)
        issues = [i for i in audit["issues"] if i["code"] == "font_too_small"]
        assert issues and issues[0]["severity"] == "warn", audit
        assert audit["ok"] is True


class TestDocxRenderAudit:
    def test_probe_returns_known_renderer(self):
        from entelechy.core.docx_render_audit import probe_docx_renderer

        assert probe_docx_renderer() in {"libreoffice", "quicklook", "none"}

    def test_render_disabled_reports_none_but_keeps_geometry(self, tmp_path, monkeypatch):
        from entelechy.core.docx_render_audit import audit_docx_render

        path = tmp_path / "bad_margins.docx"
        _invalid_margin_docx(path)
        monkeypatch.setenv("ENTELECHY_DOCX_RENDER", "0")
        audit = audit_docx_render(path)
        assert audit["renderer"] == "none"
        assert audit["rendered_pages"] == 0
        assert any(i["code"] == "invalid_margins" for i in audit["issues"])
        assert audit["ok"] is False
        assert audit["issues"]

    def test_render_disabled_clean_doc_passes(self, tmp_path, monkeypatch):
        from entelechy.core.docx_render_audit import audit_docx_render

        path = tmp_path / "clean.docx"
        _clean_docx(path)
        monkeypatch.setenv("ENTELECHY_DOCX_RENDER", "off")
        audit = audit_docx_render(path)
        assert audit["renderer"] == "none"
        assert audit["rendered_pages"] == 0
        assert audit["ok"] is True, audit
        assert audit["issue_count"] == 0
        assert audit["score"] == 100

    def test_visual_audit_merge_helper(self, tmp_path, monkeypatch):
        from entelechy.core.docx_render_audit import docx_visual_audit

        path = tmp_path / "clean.docx"
        _clean_docx(path)
        monkeypatch.setenv("ENTELECHY_DOCX_RENDER", "no")
        geometry_only = docx_visual_audit(path, render=False)
        assert geometry_only["kind"] == "docx"
        assert geometry_only["renderer"] == "none"
        assert geometry_only["render_checked"] is False
        assert geometry_only["ok"] is True

        with_render = docx_visual_audit(path, render=True)
        assert with_render["kind"] == "docx"
        assert with_render["renderer"] == "none"
        assert with_render["render_checked"] is True
        assert with_render["ok"] is True

    def test_missing_file_never_raises(self, tmp_path):
        from entelechy.core.docx_render_audit import audit_docx_geometry, audit_docx_render

        missing = tmp_path / "nope.docx"
        geo = audit_docx_geometry(missing)
        assert geo["ok"] is False and geo["issues"][0]["code"] == "file_missing"
        rendered = audit_docx_render(missing)
        assert rendered["renderer"] == "none" and rendered["ok"] is False


class TestMakeDocxVisualAudit:
    def test_make_docx_attaches_layout_audit(self, tmp_path, monkeypatch):
        from entelechy.tools import document_gen

        monkeypatch.setenv("ENTELECHY_DOCX_RENDER", "0")
        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)
        res = asyncio.run(document_gen.make_docx(
            title="版式自检文档",
            sections=[{"heading": "一、概述", "body": "这是测试正文内容。"}],
            filename="layout_doc",
        ))
        assert res["success"] is True, res
        assert "layout_audit" in res
        assert res["layout_audit"]["kind"] == "docx"
        assert res["layout_audit"]["ok"] is True, res["layout_audit"]
        assert res["layout_audit"]["renderer"] == "none"
        assert res["visual_audit"]["issue_count"] == 0

    def test_make_docx_warns_when_audit_has_issues(self, tmp_path, monkeypatch):
        from entelechy.core import docx_render_audit
        from entelechy.tools import document_gen

        monkeypatch.setattr(document_gen, "get_generated_dir", lambda: tmp_path)

        async def fake_audit(path, render=False):
            return {
                "kind": "docx", "ok": False,
                "issues": [{
                    "code": "blank_page_risk", "severity": "warn",
                    "message": "文档末尾存在显式分页符",
                }],
                "issue_count": 1, "score": 92,
                "renderer": "none", "rendered_pages": 0, "render_checked": render,
            }

        monkeypatch.setattr(docx_render_audit, "audit_docx_visual_async", fake_audit)
        res = asyncio.run(document_gen.make_docx(
            title="告警文档", body="正文内容", filename="warn_doc",
        ))
        assert res["success"] is True, res
        assert "layout_audit" in res and res["layout_audit"]["ok"] is False
        assert any("分页符" in w and "重新生成" in w for w in res.get("warnings", [])), res

    def test_attach_docx_visual_warnings_appends_actionable_warning(self):
        from entelechy.core.docx_render_audit import attach_docx_visual_warnings

        audit = {
            "kind": "docx", "ok": False, "score": 82,
            "issues": [{
                "code": "image_overflow", "severity": "error",
                "message": "第 1 张图片宽度超过可用页宽",
            }],
            "issue_count": 1, "renderer": "none",
            "rendered_pages": 0, "render_checked": False,
        }
        out = attach_docx_visual_warnings({"success": True}, audit)
        assert out["layout_audit"] is audit
        assert any("超过可用页宽" in w for w in out["warnings"])
        assert any("调整页边距" in w for w in out["warnings"])


class TestDocxRubricVisualItem:
    def _workspace_doc(self, tmp_path):
        doc = Document()
        doc.add_heading("项目方案", level=1)
        doc.add_paragraph("项目背景与实施内容说明。" * 40)
        doc.add_heading("实施计划", level=1)
        doc.add_paragraph("实施步骤与里程碑安排。" * 40)
        path = tmp_path / "plan.docx"
        doc.save(path)
        return path

    def test_visual_item_passes_with_renderer(self, tmp_path, monkeypatch):
        from entelechy.core import docx_render_audit
        from entelechy.core.quality_rubric import evaluate_rubric

        self._workspace_doc(tmp_path)
        monkeypatch.setattr(docx_render_audit, "audit_docx_render", lambda path: {
            "ok": True, "renderer": "libreoffice", "rendered_pages": 2,
            "issues": [], "issue_count": 0, "score": 100,
        })
        rep = evaluate_rubric(
            "document", workspace=tmp_path,
            task_text="写一份项目方案文档，包含项目背景、实施计划", invocations=[],
        )
        item = next(i for i in rep.items if i.id == "visual_render")
        assert item.passed is True and "libreoffice" in item.detail

    def test_visual_item_fails_on_rendered_blank(self, tmp_path, monkeypatch):
        from entelechy.core import docx_render_audit
        from entelechy.core.quality_rubric import evaluate_rubric

        self._workspace_doc(tmp_path)
        monkeypatch.setattr(docx_render_audit, "audit_docx_render", lambda path: {
            "ok": False, "renderer": "quicklook", "rendered_pages": 1,
            "issues": [{
                "page": 1, "code": "rendered_blank", "severity": "error",
                "message": "第 1 页渲染后几乎空白",
            }],
            "issue_count": 1, "score": 80,
        })
        rep = evaluate_rubric(
            "document", workspace=tmp_path,
            task_text="写一份项目方案文档，包含项目背景、实施计划", invocations=[],
        )
        item = next(i for i in rep.items if i.id == "visual_render")
        assert item.passed is False
        assert "渲染后几乎空白" in item.detail
        assert "重新生成" in item.fix_hint

    def test_visual_item_no_renderer_still_fails_on_geometry_error(self, tmp_path, monkeypatch):
        from entelechy.core import docx_render_audit
        from entelechy.core.quality_rubric import evaluate_rubric

        self._workspace_doc(tmp_path)
        monkeypatch.setattr(docx_render_audit, "audit_docx_render", lambda path: {
            "ok": False, "renderer": "none", "rendered_pages": 0,
            "issues": [{
                "code": "invalid_margins", "severity": "error",
                "message": "第 1 节页边距无效",
            }],
            "issue_count": 1, "score": 82,
        })
        rep = evaluate_rubric(
            "document", workspace=tmp_path,
            task_text="写一份项目方案文档，包含项目背景、实施计划", invocations=[],
        )
        item = next(i for i in rep.items if i.id == "visual_render")
        assert item.passed is False
        assert "跳过渲染级检查" in item.detail
        assert "页边距无效" in item.detail

    def test_visual_item_no_renderer_clean_passes(self, tmp_path, monkeypatch):
        from entelechy.core import docx_render_audit
        from entelechy.core.quality_rubric import evaluate_rubric

        self._workspace_doc(tmp_path)
        monkeypatch.setattr(docx_render_audit, "audit_docx_render", lambda path: {
            "ok": True, "renderer": "none", "rendered_pages": 0,
            "issues": [], "issue_count": 0, "score": 100,
        })
        rep = evaluate_rubric(
            "document", workspace=tmp_path,
            task_text="写一份项目方案文档，包含项目背景、实施计划", invocations=[],
        )
        item = next(i for i in rep.items if i.id == "visual_render")
        assert item.passed is True and "跳过渲染级检查" in item.detail


class TestVerifierDocxLayoutQa:
    def test_clean_docx_layout_qa_passes(self, tmp_path):
        from entelechy.artifacts.verifier import verify_artifact_file

        path = tmp_path / "clean.docx"
        _clean_docx(path)
        result = verify_artifact_file(path)
        check = next(c for c in result["checks"] if c["id"] == "layout_qa")
        assert check["status"] == "pass", result
        assert result["layout_audit"]["kind"] == "docx"
        assert result["layout_audit"]["ok"] is True

    def test_bad_docx_layout_qa_warns(self, tmp_path):
        from entelechy.artifacts.verifier import verify_artifact_file

        path = tmp_path / "bad.docx"
        _invalid_margin_docx(path)
        result = verify_artifact_file(path)
        check = next(c for c in result["checks"] if c["id"] == "layout_qa")
        assert check["status"] == "warn", result
        assert result["verdict"] == "warning"
        assert result["layout_audit"]["ok"] is False
        codes = {i["code"] for i in result["layout_audit"]["issues"]}
        assert "invalid_margins" in codes
