"""W41: fourth rectification batch — PPTX->PDF fallback export + research facet rerun plumbing."""
from __future__ import annotations

import asyncio
from pathlib import Path
from types import SimpleNamespace

import pymupdf as fitz


def _make_deck(tmp_path: Path) -> Path:
    from entelechy.tools import document_gen

    original = document_gen.get_generated_dir
    document_gen.get_generated_dir = lambda: tmp_path
    try:
        res = asyncio.run(
            document_gen.make_pptx(
                title="2025年CPI走势",
                filename="pdf_source",
                slides=[
                    {"title": "核心结论", "layout": "bullets", "bullets": ["同比上涨 0.8%", "核心 CPI 稳定"], "notes": "备注"},
                    {"title": "趋势图", "layout": "chart", "chart": {"type": "bar", "labels": ["一月", "二月"], "values": [1, 2]}},
                ],
            )
        )
    finally:
        document_gen.get_generated_dir = original
    assert res["success"] is True, res
    return tmp_path / "pdf_source.pptx"


class TestPdfExportFallback:
    def test_pptx_fallback_pdf_contains_chinese_text(self, tmp_path):
        from entelechy.artifacts.edit import _pptx_fallback_pdf

        source = _make_deck(tmp_path)
        dest = tmp_path / "exported.pdf"
        _pptx_fallback_pdf(source, dest)
        assert dest.is_file() and dest.stat().st_size > 1000
        doc = fitz.open(str(dest))
        try:
            assert doc.page_count == 3
            text = "\n".join(page.get_text() for page in doc)
            assert "2025年CPI走势" in text
            assert "同比上涨 0.8%" in text
            assert "趋势图" in text
            assert "[图表]" in text
        finally:
            doc.close()

    def test_export_artifact_pdf_fallback_result(self, tmp_path, monkeypatch):
        from entelechy.artifacts import edit

        source = _make_deck(tmp_path)
        monkeypatch.setattr(edit, "_find_soffice", lambda: None)
        monkeypatch.setattr(edit, "resolve_generated_name", lambda name: source)

        class FakeStore:
            def get_artifact(self, artifact_id):
                return {
                    "id": artifact_id,
                    "name": "pdf_source.pptx",
                    "latest_version": 1,
                    "version": {
                        "version": 1,
                        "name": "pdf_source.pptx",
                        "content_hash": "abc",
                        "size": source.stat().st_size,
                        "mime": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
                    },
                }

        out_dir = tmp_path / "out"
        result = edit.export_artifact(
            "art_pdf", target_dir=str(out_dir), overwrite=True, format="pdf", store=FakeStore()
        )
        assert result["ok"] is True
        assert result["format"] == "pdf"
        assert result["mime"] == "application/pdf"
        assert result["renderer"] == "pymupdf_text_fallback"
        assert "warning" in result and "LibreOffice" in result["warning"]
        assert result["filename"] == "pdf_source.pdf"
        out = Path(result["path"])
        assert out.is_file()
        doc = fitz.open(str(out))
        try:
            assert doc.page_count == 3
        finally:
            doc.close()

    def test_export_artifact_rejects_unknown_format(self, tmp_path, monkeypatch):
        import pytest

        from entelechy.artifacts import edit
        from entelechy.artifacts.model import ArtifactExportError

        class FakeStore:
            def get_artifact(self, artifact_id):
                return {
                    "version": {
                        "version": 1, "name": "x.pptx", "content_hash": "h",
                        "size": 1, "mime": "application/octet-stream",
                    }
                }

        monkeypatch.setattr(edit, "resolve_generated_name", lambda name: tmp_path / "x.pptx")
        with pytest.raises(ArtifactExportError) as exc:
            edit.export_artifact("a", target_dir=str(tmp_path), format="exe", store=FakeStore())
        assert exc.value.code == "unsupported_format"


class TestResearchFacetApiWiring:
    def test_api_export_passes_format_and_facet_endpoint_exists(self):
        root = Path(__file__).resolve().parents[1]
        text = (root / "entelechy/api_server.py").read_text(encoding="utf-8")
        text += (root / "entelechy/api_artifacts.py").read_text(encoding="utf-8")
        text += (root / "entelechy/api_automations_research_routes.py").read_text(encoding="utf-8")
        assert "format=payload.get(\"format\")" in text
        assert '@app.post("/research/facet")' in text
