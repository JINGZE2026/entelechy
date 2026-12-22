"""W11 artifact model, templates, partial edits, export and API tests."""
from __future__ import annotations

import hashlib
import json
import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from entelechy.artifacts import (
    ArtifactEditError,
    ArtifactExportError,
    ArtifactStore,
    build_artifact_preview,
    edit_artifact,
    export_artifact,
    generate_artifact,
    get_template,
    handoff_artifact,
    list_templates,
)
from entelechy.artifacts.model import mime_for_name, resolve_generated_name
from entelechy.generated import get_generated_dir


def _sha(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _docx_paragraphs(path: Path) -> list[str]:
    from docx import Document

    return [p.text for p in Document(str(path)).paragraphs]


def _pptx_slide_texts(path: Path) -> list[list[str]]:
    from pptx import Presentation

    prs = Presentation(str(path))
    result = []
    for slide in prs.slides:
        texts = []
        for shape in slide.shapes:
            if getattr(shape, "has_text_frame", False) and shape.text_frame.text.strip():
                texts.append(shape.text_frame.text)
            elif getattr(shape, "has_table", False):
                for row in shape.table.rows:
                    texts.append("|".join(cell.text for cell in row.cells))
        result.append(texts)
    return result


DOC_SPEC = {
    "title": "季度研究报告",
    "subtitle": "Q3 复盘",
    "author": "研究组",
    "sections": [
        {
            "heading": "核心结论",
            "paragraphs": ["营收同比增长 12% [1]，利润率保持稳定。"],
            "bullets": ["保持投入", "关注回款风险"],
            "citations": ["[1] Q3 财务数据表"],
        },
        {
            "heading": "关键数据",
            "table": {"headers": ["指标", "数值"], "rows": [["营收", "1280"], ["利润", "230"]]},
        },
    ],
    "citations": ["[2] 内部访谈纪要"],
}

DECK_SPEC = {
    "title": "季度经营汇报",
    "subtitle": "Q3 Review",
    "author": "经营分析组",
    "slides": [
        {"title": "关键进展", "bullets": ["收入增长 15% [1]", "- 华东区域领先"], "notes": "强调增长质量"},
        {
            "title": "区域数据",
            "layout": "table",
            "table": {"headers": ["区域", "收入"], "rows": [["华东", "600"], ["华北", "400"]]},
        },
        {"title": "管理层总结", "layout": "quote", "quote": "稳中求进", "quote_by": "CEO"},
    ],
    "citations": ["[1] Q3 数据表", "[2] 内部访谈"],
}


class TestTemplatesAndGeneration:
    def test_builtin_templates_listing(self):
        templates = list_templates()
        ids = {t["id"] for t in templates}
        assert {"report", "memo", "brief", "briefing", "executive", "review"} <= ids
        assert {t["kind"] for t in list_templates("docx")} == {"docx"}
        assert {t["kind"] for t in list_templates("pptx")} == {"pptx"}
        assert get_template("docx", "report")["name"]
        assert get_template("pptx", "unknown")["id"] == "briefing"

    def test_generate_docx_artifact_with_citations_and_metadata(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact(
            "docx",
            DOC_SPEC,
            template="report",
            store=store,
            source_run_id="run_docx_1",
            source_files=["att_pdf"],
        )
        assert artifact["artifact_id"].startswith("art_")
        assert artifact["latest_version"] == 1
        assert artifact["kind"] == "docx"
        version = artifact["version"]
        assert version["version"] == 1
        assert version["name"].endswith("_v1.docx")
        assert version["uri"].startswith("/generated/")
        assert version["mime"] == mime_for_name(version["name"])
        path = resolve_generated_name(version["name"])
        assert version["content_hash"] == _sha(path)
        assert version["size"] == path.stat().st_size
        assert version["source_run_id"] == "run_docx_1"
        assert version["lineage"]["parent_version"] is None
        assert version["lineage"]["operation"] == "generate"
        assert version["lineage"]["template"] == "report"
        assert "att_pdf" in version["lineage"]["source_files"]
        assert "[1] Q3 财务数据表" in version["lineage"]["citations"]
        assert version["preview_capabilities"]["editable"] == ["paragraph"]
        assert version["preview_capabilities"]["export"] is True
        assert version["validation_status"] == "structural_ok"
        assert version["validation_meta"]["paragraph_count"] > 0
        assert version["validation_meta"]["table_count"] == 1

        from docx import Document

        doc = Document(str(path))
        texts = [p.text for p in doc.paragraphs]
        joined = "\n".join(texts)
        for expected in [
            "季度研究报告", "Q3 复盘", "核心结论", "营收同比增长 12% [1]",
            "保持投入", "关键数据", "参考资料", "[1] Q3 财务数据表", "[2] 内部访谈纪要",
        ]:
            assert expected in joined, expected
        assert len(doc.tables) == 1
        assert [c.text for c in doc.tables[0].rows[0].cells] == ["指标", "数值"]
        assert [c.text for c in doc.tables[0].rows[1].cells] == ["营收", "1280"]
        assert doc.core_properties.title == "季度研究报告"

        preview = build_artifact_preview(version["name"])
        assert preview["kind"] in {"text", "pdf"}
        if preview["kind"] == "text":
            assert "季度研究报告" in "\n".join(preview.get("paragraphs", []))

    def test_generate_pptx_artifact_with_slides_tables_quotes_and_citations(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact(
            "pptx",
            DECK_SPEC,
            template="briefing",
            store=store,
            source_run_id="run_pptx_1",
        )
        version = artifact["version"]
        assert version["name"].endswith("_v1.pptx")
        assert version["lineage"]["template"] == "briefing"
        assert version["preview_capabilities"]["editable"] == ["slide"]
        assert version["validation_status"] == "structural_ok"
        path = resolve_generated_name(version["name"])
        assert version["content_hash"] == _sha(path)

        from pptx import Presentation

        prs = Presentation(str(path))
        slides = list(prs.slides)
        # cover + 3 content slides + references slide
        assert len(slides) == 5
        assert version["validation_meta"]["slide_count"] == 5
        all_text = []
        for slide_texts in _pptx_slide_texts(path):
            all_text.extend(slide_texts)
        joined = "\n".join(all_text)
        for expected in [
            "季度经营汇报", "Q3 Review", "关键进展", "收入增长 15% [1]",
            "区域数据", "华东|600", "管理层总结", "稳中求进", "参考资料",
            "[1] Q3 数据表", "[2] 内部访谈",
        ]:
            assert expected in joined, expected
        # Speaker notes survive.
        notes = slides[1].notes_slide.notes_text_frame.text
        assert "强调增长质量" in notes

        preview = build_artifact_preview(version["name"])
        assert preview["kind"] in {"slides", "pdf"}
        if preview["kind"] == "slides":
            assert preview.get("slide_count", 0) == 5


class TestPartialEdits:
    def test_docx_partial_edit_creates_new_version_and_preserves_rest(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact(
            "docx", DOC_SPEC, template="report", store=store, source_run_id="run_e1"
        )
        old_version = artifact["version"]
        old_path = resolve_generated_name(old_version["name"])
        old_hash = old_version["content_hash"]
        old_before = _docx_paragraphs(old_path)

        updated = edit_artifact(
            artifact["artifact_id"],
            {
                "operation": "replace_paragraph",
                "find": "营收同比增长 12%",
                "replace": "营收同比增长 18%",
            },
            store=store,
        )
        assert updated["latest_version"] == 2
        assert len(updated["versions"]) == 2
        new_version = updated["version"]
        assert new_version["version"] == 2
        assert new_version["name"].endswith("_v2.docx")
        assert new_version["lineage"]["parent_version"] == 1
        assert new_version["lineage"]["operation"] == "replace_paragraph"
        assert new_version["lineage"]["target"].startswith("paragraph:")
        assert new_version["content_hash"] != old_hash
        assert new_version["validation_status"] == "structural_ok"
        assert new_version["source_run_id"] == "run_e1"

        # Old version file is immutable.
        assert old_path.exists()
        assert _sha(old_path) == old_hash
        assert _docx_paragraphs(old_path) == old_before
        # New version changes only the target paragraph; tables/other paragraphs intact.
        new_path = resolve_generated_name(new_version["name"])
        new_after = _docx_paragraphs(new_path)
        assert len(new_after) == len(old_before)
        changed = [i for i, (a, b) in enumerate(zip(old_before, new_after)) if a != b]
        assert len(changed) == 1
        assert "营收同比增长 18%" in new_after[changed[0]]
        assert "[1]" in new_after[changed[0]]
        # References stay intact in the new version.
        assert any("[1] Q3 财务数据表" in p for p in new_after)
        assert any("[2] 内部访谈纪要" in p for p in new_after)
        from docx import Document

        new_doc = Document(str(new_path))
        assert len(new_doc.tables) == 1
        assert [c.text for c in new_doc.tables[0].rows[1].cells] == ["营收", "1280"]

        # Second edit by 1-based paragraph index -> v3.
        heading_idx = old_before.index("核心结论") + 1
        updated3 = edit_artifact(
            artifact["artifact_id"],
            {"operation": "replace_paragraph", "paragraph_index": heading_idx, "text": "核心发现"},
            store=store,
        )
        assert updated3["latest_version"] == 3
        assert updated3["version"]["lineage"]["parent_version"] == 2
        v3_texts = _docx_paragraphs(resolve_generated_name(updated3["version"]["name"]))
        assert "核心发现" in v3_texts
        assert "营收同比增长 18%" in "\n".join(v3_texts)

        with pytest.raises(ArtifactEditError):
            edit_artifact(
                artifact["artifact_id"],
                {"operation": "replace_paragraph", "paragraph_index": 999, "text": "x"},
                store=store,
            )
        with pytest.raises(ArtifactEditError):
            edit_artifact(
                artifact["artifact_id"],
                {"operation": "replace_paragraph", "find": "不存在的文本", "text": "x"},
                store=store,
            )

    def test_pptx_partial_edit_only_changes_target_slide_shape(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact(
            "pptx", DECK_SPEC, template="briefing", store=store, source_run_id="run_p1"
        )
        old_version = artifact["version"]
        old_path = resolve_generated_name(old_version["name"])
        old_texts = _pptx_slide_texts(old_path)

        updated = edit_artifact(
            artifact["artifact_id"],
            {
                "operation": "replace_slide_text",
                "slide_index": 2,
                "find": "15%",
                "replace": "21%",
            },
            store=store,
        )
        assert updated["latest_version"] == 2
        new_version = updated["version"]
        assert new_version["name"].endswith("_v2.pptx")
        assert new_version["lineage"]["parent_version"] == 1
        assert new_version["lineage"]["target"] == "slide:2"
        assert new_version["validation_status"] == "structural_ok"
        new_path = resolve_generated_name(new_version["name"])
        new_texts = _pptx_slide_texts(new_path)
        assert len(new_texts) == len(old_texts)
        # Slides other than slide 2 are untouched.
        for idx in range(len(old_texts)):
            if idx != 1:
                assert new_texts[idx] == old_texts[idx], idx
        # Slide 2: title unchanged, bullet text updated with rest of slide intact.
        assert new_texts[1][0] == old_texts[1][0]
        joined_slide2 = "\n".join(new_texts[1])
        assert "收入增长 21% [1]" in joined_slide2
        assert "华东区域领先" in joined_slide2
        assert "15%" not in joined_slide2
        # Old version stays intact.
        assert _pptx_slide_texts(old_path) == old_texts

        # Shape-level edit on slide 2 -> v3, other shapes/slides untouched.
        updated3 = edit_artifact(
            artifact["artifact_id"],
            {"operation": "replace_slide_text", "slide_index": 2, "shape_index": 1, "text": "增长亮点"},
            store=store,
        )
        assert updated3["latest_version"] == 3
        v3_texts = _pptx_slide_texts(resolve_generated_name(updated3["version"]["name"]))
        assert "增长亮点" in v3_texts[1]
        assert any("收入增长 21% [1]" in t for t in v3_texts[1])
        assert [v3_texts[i] for i in (0, 2, 3, 4)] == [old_texts[i] for i in (0, 2, 3, 4)]

        with pytest.raises(ArtifactEditError):
            edit_artifact(
                artifact["artifact_id"],
                {"operation": "replace_slide_text", "slide_index": 99, "find": "x", "replace": "y"},
                store=store,
            )
        with pytest.raises(ArtifactEditError):
            edit_artifact(
                artifact["artifact_id"],
                {"operation": "replace_slide_text", "slide_index": 2, "find": "不存在的词", "replace": "y"},
                store=store,
            )

    def test_unsupported_type_edit_rejected(self, tmp_path):
        generated = get_generated_dir()
        generated.mkdir(parents=True, exist_ok=True)
        name = f"w11_txt_{uuid.uuid4().hex[:6]}.txt"
        (generated / name).write_text("hello", encoding="utf-8")
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = store.adopt_generated_file(name)
        with pytest.raises(ArtifactEditError):
            edit_artifact(artifact["artifact_id"], {"operation": "replace_paragraph", "text": "x"}, store=store)


class TestExportAndHandoff:
    def test_export_current_version_and_conflict_handling(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact("docx", DOC_SPEC, template="memo", store=store)
        updated = edit_artifact(
            artifact["artifact_id"],
            {"operation": "replace_paragraph", "find": "核心结论", "replace": "核心结论（修订）"},
            store=store,
        )
        out_dir = tmp_path / "exports"
        result = export_artifact(
            artifact["artifact_id"],
            target_dir=str(out_dir),
            filename="final_report.docx",
            store=store,
        )
        assert result["ok"] is True
        assert result["version"] == 2
        exported = Path(result["path"])
        assert exported.exists()
        assert exported.name == "final_report.docx"
        latest_path = resolve_generated_name(updated["version"]["name"])
        assert _sha(exported) == _sha(latest_path) == updated["version"]["content_hash"]
        assert result["size"] == latest_path.stat().st_size

        with pytest.raises(ArtifactExportError) as exc:
            export_artifact(
                artifact["artifact_id"], target_dir=str(out_dir), filename="final_report.docx", store=store
            )
        assert exc.value.status == 409
        overwritten = export_artifact(
            artifact["artifact_id"],
            target_dir=str(out_dir),
            filename="final_report.docx",
            overwrite=True,
            store=store,
        )
        assert overwritten["ok"] is True

        with pytest.raises(ArtifactExportError):
            export_artifact(
                artifact["artifact_id"], target_dir=str(out_dir), filename="../evil.docx", store=store
            )

    def test_external_editor_handoff_dry_run(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact("pptx", DECK_SPEC, template="executive", store=store)
        result = handoff_artifact(artifact["artifact_id"], dry_run=True, store=store)
        assert result["ok"] is True
        assert result["dry_run"] is True
        assert result["external_editor"] is True
        assert result["command"]
        assert resolve_generated_name(artifact["name"]).exists()
        assert result["path"] == str(resolve_generated_name(artifact["name"]))


class TestArtifactApi:
    def _client(self, monkeypatch):
        from entelechy import api_server

        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        return TestClient(api_server.create_app())

    def test_generate_edit_export_adopt_and_preview_api(self, tmp_path, monkeypatch):
        with self._client(monkeypatch) as client:
            templates = client.get("/artifacts/templates").json()
            assert templates["count"] >= 6
            assert any(t["id"] == "report" for t in templates["templates"])

            response = client.post(
                "/artifacts/generate",
                json={
                    "kind": "docx",
                    "template": "report",
                    "source_run_id": f"run_{uuid.uuid4().hex[:6]}",
                    "spec": {"title": f"API 报告 {uuid.uuid4().hex[:4]}", **{k: v for k, v in DOC_SPEC.items() if k != "title"}},
                },
            )
            assert response.status_code == 200, response.text
            artifact = response.json()
            artifact_id = artifact["artifact_id"]
            assert artifact["latest_version"] == 1
            assert artifact["validation_status"] == "structural_ok"

            detail = client.get(f"/artifacts/{artifact_id}").json()
            assert detail["artifact_id"] == artifact_id
            assert len(detail["versions"]) == 1

            listing = client.get("/artifacts").json()
            assert any(item["artifact_id"] == artifact_id for item in listing["artifacts"])

            edited = client.post(
                f"/artifacts/{artifact_id}/edit",
                json={"operation": "replace_paragraph", "find": "核心结论", "replace": "API 修订结论"},
            )
            assert edited.status_code == 200, edited.text
            edited_data = edited.json()
            assert edited_data["latest_version"] == 2
            assert len(edited_data["versions"]) == 2

            export_dir = tmp_path / "api_exports"
            exported = client.post(
                f"/artifacts/{artifact_id}/export",
                json={"target_dir": str(export_dir), "filename": "api_final.docx"},
            )
            assert exported.status_code == 200, exported.text
            export_data = exported.json()
            assert Path(export_data["path"]).exists()
            assert export_data["version"] == 2

            handoff = client.post(f"/artifacts/{artifact_id}/handoff", json={"dry_run": True})
            assert handoff.status_code == 200
            assert handoff.json()["dry_run"] is True

            # Existing /artifacts/preview still works for the new version.
            preview = client.get("/artifacts/preview", params={"name": edited_data["version"]["name"]})
            assert preview.status_code == 200
            assert preview.json()["kind"] in {"text", "pdf"}

            # Adopt an existing generated file (idempotent).
            generated = get_generated_dir()
            generated.mkdir(parents=True, exist_ok=True)
            stray = generated / f"w11_adopt_{uuid.uuid4().hex[:6]}.docx"
            from docx import Document

            d = Document()
            d.add_paragraph("adopt me")
            d.save(str(stray))
            first = client.post("/artifacts/adopt", json={"name": stray.name, "source_run_id": "run_adopt"})
            assert first.status_code == 200, first.text
            adopted = first.json()
            assert adopted["version"]["lineage"]["operation"] == "adopt"
            second = client.post("/artifacts/adopt", json={"name": stray.name}).json()
            assert second["artifact_id"] == adopted["artifact_id"]

            # Error mapping.
            assert client.get("/artifacts/art_missing").status_code == 404
            bad = client.post(
                f"/artifacts/{artifact_id}/edit",
                json={"operation": "replace_paragraph", "paragraph_index": 999, "text": "x"},
            )
            assert bad.status_code == 400
            assert bad.json()["code"] == "invalid_target"

    def test_local_only_guard_on_mutating_artifact_endpoints(self, monkeypatch):
        from entelechy import api_server

        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        with TestClient(api_server.create_app()) as client:
            created = client.post(
                "/artifacts/generate",
                json={"kind": "docx", "spec": {"title": f"Guard {uuid.uuid4().hex[:4]}", "sections": []}},
            ).json()
            artifact_id = created["artifact_id"]
            monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: False)
            assert client.post("/artifacts/generate", json={"kind": "docx", "spec": {"title": "x"}}).status_code == 403
            assert client.post(f"/artifacts/{artifact_id}/edit", json={"operation": "replace_paragraph", "paragraph_index": 1, "text": "x"}).status_code == 403
            assert client.post(f"/artifacts/{artifact_id}/export", json={}).status_code == 403
            assert client.post(f"/artifacts/{artifact_id}/handoff", json={"dry_run": False}).status_code == 403
            # dry_run handoff does not launch a local app and is allowed.
            assert client.post(f"/artifacts/{artifact_id}/handoff", json={"dry_run": True}).status_code == 200

    def test_corrupted_adopted_file_reports_failed_validation(self, monkeypatch):
        generated = get_generated_dir()
        generated.mkdir(parents=True, exist_ok=True)
        bad = generated / f"w11_bad_{uuid.uuid4().hex[:6]}.docx"
        bad.write_bytes(b"not a real docx")
        from entelechy import api_server

        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        with TestClient(api_server.create_app()) as client:
            response = client.post("/artifacts/adopt", json={"name": bad.name})
            assert response.status_code == 200
            data = response.json()
            assert data["validation_status"] == "failed"
            assert "error" in data["validation_meta"]
