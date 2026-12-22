"""产物预览：结构化回退、缩略图、缓存与安全边界。"""

from __future__ import annotations

import os

import pytest
from fastapi.testclient import TestClient

from entelechy.artifacts.preview import ArtifactPreviewError, build_artifact_preview


@pytest.fixture()
def generated(tmp_path, monkeypatch):
    root = tmp_path / "generated"
    root.mkdir()
    monkeypatch.setenv("ENTELECHY_GENERATED_DIR", str(root))
    return root


def _docx(path):
    from docx import Document

    doc = Document()
    doc.add_heading("周报", level=1)
    doc.add_paragraph("本周完成产物预览。")
    doc.save(path)


def _pptx(path):
    from pptx import Presentation

    deck = Presentation()
    slide = deck.slides.add_slide(deck.slide_layouts[1])
    slide.shapes.title.text = "季度汇报"
    slide.placeholders[1].text = "收入增长 20%\n成本下降 8%"
    deck.save(path)


def _xlsx(path):
    from openpyxl import Workbook

    book = Workbook()
    sheet = book.active
    sheet.append(["月份", "收入"])
    sheet.append(["1 月", 100])
    book.save(path)


class TestNativePreviews:
    def test_html(self, generated):
        (generated / "page.html").write_text("<h1>Hi</h1>", encoding="utf-8")
        data = build_artifact_preview("page.html")
        assert data["kind"] == "html"
        assert data["url"] == "/generated/page.html"

    def test_image(self, generated):
        from PIL import Image

        Image.new("RGB", (20, 10), (0, 0, 0)).save(generated / "chart.png")
        data = build_artifact_preview("chart.png")
        assert data["kind"] == "image"
        assert data["url"] == "/generated/chart.png"

    def test_csv_table(self, generated):
        (generated / "data.csv").write_text(
            "城市,销售额\n乌鲁木齐,120\n北京,300\n", encoding="utf-8"
        )
        data = build_artifact_preview("data.csv")
        assert data["kind"] == "table"
        assert data["rows"][0] == ["城市", "销售额"]
        assert data["row_count"] == 3


class TestOfficeFallbacks:
    def test_docx_has_usable_preview(self, generated):
        _docx(generated / "report.docx")
        data = build_artifact_preview("report.docx")
        assert data["kind"] in {"pdf", "text"}
        if data["kind"] == "text":
            assert "周报" in data["paragraphs"]
            assert "本周完成产物预览。" in data["paragraphs"]

    def test_pptx_has_slides_or_pdf(self, generated):
        _pptx(generated / "deck.pptx")
        data = build_artifact_preview("deck.pptx")
        assert data["kind"] in {"pdf", "slides"}
        if data["kind"] == "slides":
            assert data["slides"][0]["title"] == "季度汇报"

    def test_xlsx_table(self, generated):
        _xlsx(generated / "book.xlsx")
        data = build_artifact_preview("book.xlsx")
        assert data["kind"] == "table"
        assert data["rows"][0] == ["月份", "收入"]


class TestSafety:
    def test_path_traversal_rejected(self, generated):
        with pytest.raises(ArtifactPreviewError) as err:
            build_artifact_preview("../secret.txt")
        assert err.value.status == 400

    def test_absolute_path_rejected(self, generated):
        with pytest.raises(ArtifactPreviewError):
            build_artifact_preview(str(generated / "data.csv"))

    def test_missing_file(self, generated):
        with pytest.raises(ArtifactPreviewError) as err:
            build_artifact_preview("nope.pptx")
        assert err.value.status == 404

    def test_large_file_only_download(self, generated):
        path = generated / "huge.pdf"
        path.write_bytes(b"%PDF-1.4\n")
        os.truncate(path, 51 * 1024 * 1024)
        data = build_artifact_preview("huge.pdf")
        assert data["kind"] == "unsupported"
        assert "50MB" in data["warning"]


class TestPreviewAPI:
    def test_preview_endpoint_and_html_csp(self, generated, tmp_path, monkeypatch):
        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path / "config"))
        (generated / "t.csv").write_text("a,b\n1,2\n", encoding="utf-8")
        (generated / "t.html").write_text("<h1>hi</h1>", encoding="utf-8")

        from entelechy.api_server import create_app

        with TestClient(create_app()) as client:
            response = client.get("/artifacts/preview", params={"name": "t.csv"})
            assert response.status_code == 200
            assert response.json()["kind"] == "table"

            html = client.get("/generated/t.html")
            assert html.status_code == 200
            assert "sandbox" in html.headers.get("content-security-policy", "")

    def test_preview_missing_returns_404(self, generated, tmp_path, monkeypatch):
        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path / "config"))
        from entelechy.api_server import create_app

        with TestClient(create_app()) as client:
            response = client.get("/artifacts/preview", params={"name": "nope.pptx"})
            assert response.status_code == 404
            assert response.json()["code"] == "not_found"
