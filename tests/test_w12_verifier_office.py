"""W12 independent verifier, Office golden evaluation and packaging checks."""
from __future__ import annotations

import uuid
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from entelechy.artifacts import (
    ArtifactStore,
    edit_artifact,
    export_artifact,
    generate_artifact,
    get_preview_environment,
    verify_artifact_file,
)
from entelechy.artifacts.model import resolve_generated_name
from entelechy.eval.office_tasks import (
    OFFICE_EVAL_TASKS,
    get_office_eval_tasks,
    run_golden_evaluation,
)

CITATIONS = ["[1] 固定资料包-财务明细.xlsx", "[2] 固定资料包-市场简报.pdf"]
NUMBERS = ["1280", "12%", "230", "600", "420"]
SOURCE = "固定资料包 Q3 财务：营收 1280 万元，同比增长 12%，利润 230 万元，华东 600 万元，华北 420 万元。"


def _docx_spec(title: str = "季度经营研究报告") -> dict:
    return {
        "title": title,
        "author": "研究组",
        "sections": [
            {
                "heading": "核心结论",
                "paragraphs": ["营收 1280 万元，同比增长 12% [1]，利润 230 万元 [1]。"],
                "bullets": ["回款周期拉长 [2]"],
            },
            {
                "heading": "区域数据",
                "table": {"headers": ["区域", "收入"], "rows": [["华东", "600"], ["华北", "420"]]},
            },
        ],
        "citations": CITATIONS,
    }


def _pptx_spec(title: str = "季度经营复盘") -> dict:
    return {
        "title": title,
        "subtitle": "固定资料包",
        "slides": [
            {"title": "核心结论", "bullets": ["营收 1280 万元，同比增长 12% [1]", "利润 230 万元 [1]"]},
            {
                "title": "区域表现",
                "layout": "table",
                "table": {"headers": ["区域", "收入"], "rows": [["华东", "600"], ["华北", "420"]]},
                "citations": [CITATIONS[0]],
            },
            {"title": "风险与建议", "bullets": ["回款周期拉长 [2]", "聚焦高毛利产品 [2]"]},
        ],
        "citations": CITATIONS,
    }


class TestIndependentVerifier:
    def test_docx_pass_with_structure_citations_numbers_and_export(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact("docx", _docx_spec(), template="report", store=store)
        export = export_artifact(
            artifact["artifact_id"], target_dir=str(tmp_path), filename="exported.docx", store=store
        )
        result = verify_artifact_file(
            artifact["name"],
            constraints={"required_sections": ["核心结论", "区域数据", "参考资料"], "min_tables": 1, "min_paragraphs": 6},
            expected_citations=CITATIONS,
            expected_numbers=NUMBERS,
            source_text=SOURCE,
            strict_numbers=True,
            exported_path=export["path"],
        )
        assert result["verdict"] == "pass", result
        assert result["verified_success"] is True
        assert result["failure_categories"] == []
        assert {c["id"] for c in result["checks"]} == {
            "file_openable", "structure", "citations", "numbers", "layout_qa", "export",
        }
        assert all(c["status"] == "pass" for c in result["checks"])
        citation_check = next(c for c in result["checks"] if c["id"] == "citations")
        assert citation_check["markers"] == ["1", "2"]
        assert citation_check["references"] == ["1", "2"]

    def test_pptx_constraints_and_numbers(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact("pptx", _pptx_spec(), template="briefing", store=store)
        ok = verify_artifact_file(
            artifact["name"],
            constraints={
                "expected_slides": 5,
                "required_titles": ["核心结论", "区域表现", "风险与建议", "参考资料"],
            },
            expected_citations=CITATIONS,
            expected_numbers=NUMBERS,
            source_text=SOURCE,
            strict_numbers=True,
        )
        assert ok["verified_success"] is True, ok
        bad = verify_artifact_file(
            artifact["name"], constraints={"expected_slides": 9, "required_titles": ["不存在的页"]}
        )
        assert bad["verified_success"] is False
        assert "structure_mismatch" in bad["failure_categories"]
        assert "missing_section" in bad["failure_categories"]

    def test_failure_categories_and_number_mismatch(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact("docx", _docx_spec(), template="report", store=store)

        missing_section = verify_artifact_file(
            artifact["name"], constraints={"required_sections": ["不存在的章节"]}
        )
        assert missing_section["verdict"] == "fail"
        assert "missing_section" in missing_section["failure_categories"]

        missing_citation = verify_artifact_file(
            artifact["name"], expected_citations=["[9] 不存在的来源"]
        )
        assert "missing_citation" in missing_citation["failure_categories"]

        missing_number = verify_artifact_file(artifact["name"], expected_numbers=["99999"])
        assert "missing_number" in missing_number["failure_categories"]

        mismatch = verify_artifact_file(
            artifact["name"], source_text="营收 7777 万元，利润 8888 万元", strict_numbers=True
        )
        assert mismatch["verdict"] == "fail"
        assert "number_mismatch" in mismatch["failure_categories"]

        export_missing = verify_artifact_file(
            artifact["name"], exported_path=str(tmp_path / "missing-export.docx")
        )
        assert "export_missing" in export_missing["failure_categories"]

        export_bad = tmp_path / "bad.docx"
        export_bad.write_bytes(b"different bytes")
        export_mismatch = verify_artifact_file(artifact["name"], exported_path=str(export_bad))
        assert "export_mismatch" in export_mismatch["failure_categories"]

    def test_unresolved_citation_and_unreadable_file(self):
        from docx import Document
        from entelechy.generated import get_generated_dir

        generated = get_generated_dir()
        generated.mkdir(parents=True, exist_ok=True)
        bad_doc = generated / f"w12_unresolved_{uuid.uuid4().hex[:6]}.docx"
        d = Document()
        d.add_paragraph("正文引用了 [3]，但没有参考资料章节。")
        d.save(str(bad_doc))
        result = verify_artifact_file(bad_doc.name)
        assert result["verified_success"] is False
        assert "unresolved_citation" in result["failure_categories"]

        corrupt = generated / f"w12_corrupt_{uuid.uuid4().hex[:6]}.docx"
        corrupt.write_bytes(b"not a docx")
        broken = verify_artifact_file(corrupt.name)
        assert broken["verdict"] == "fail"
        assert broken["failure_categories"] == ["unreadable_file"]


class TestVerifiedVsAcceptedIsolation:
    def test_store_separates_verified_success_from_user_accepted(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        artifact = generate_artifact("docx", _docx_spec(), template="memo", store=store)
        detail = store.get_artifact(artifact["artifact_id"])
        assert detail["verified_success"] is False
        assert detail["user_accepted"] is None

        passed = verify_artifact_file(artifact["name"], expected_citations=CITATIONS)
        store.record_verification(artifact["artifact_id"], passed)
        detail = store.get_artifact(artifact["artifact_id"])
        assert detail["verified_success"] is True
        assert detail["user_accepted"] is None
        assert detail["verification"]["verdict"] == "pass"

        # Explicit user acceptance is recorded independently.
        accept = store.record_user_acceptance(artifact["artifact_id"], accepted=True, note="looks good")
        assert accept["accepted"] is True
        detail = store.get_artifact(artifact["artifact_id"])
        assert detail["verified_success"] is True
        assert detail["user_accepted"] is True

        # A later failed verification flips verified_success only.
        failed = verify_artifact_file(artifact["name"], expected_numbers=["99999"])
        store.record_verification(artifact["artifact_id"], failed)
        detail = store.get_artifact(artifact["artifact_id"])
        assert detail["verified_success"] is False
        assert detail["user_accepted"] is True


class TestPreviewEnvironmentAndPackaging:
    def test_preview_environment_reports_libreoffice_and_quicklook(self):
        env = get_preview_environment()
        assert "libreoffice" in env and "quicklook" in env and "office_preview" in env
        assert isinstance(env["libreoffice"]["available"], bool)
        assert isinstance(env["quicklook"]["available"], bool)
        assert env["dependencies"]["pandas"] is True
        assert env["dependencies"]["matplotlib"] is True
        if env["quicklook"]["platform"] == "Darwin":
            assert env["quicklook"]["macos_path"] == "/usr/bin/qlmanage"

    def test_sidecar_spec_includes_pandas_and_matplotlib(self):
        spec_path = Path(__file__).resolve().parent.parent / "client/packaging/entelechy-backend.spec"
        content = spec_path.read_text(encoding="utf-8")
        for dep in ('"pandas"', '"matplotlib"', '"matplotlib.pyplot"', '"numpy"'):
            assert dep in content
        excludes_block = content.split("excludes = [", 1)[1].split("]", 1)[0]
        assert '"pandas"' not in excludes_block
        assert '"matplotlib"' not in excludes_block


class TestOfficeGoldenEvaluation:
    def test_fixed_task_catalog_is_10_to_20_tasks(self):
        tasks = get_office_eval_tasks()
        assert 10 <= len(tasks) <= 20
        assert len(tasks) == len(OFFICE_EVAL_TASKS)
        scenarios = {t["scenario"] for t in tasks}
        assert {"G04", "G05", "G06"} <= scenarios
        for task in tasks:
            assert task["id"] and task["prompt"] and task["materials"] and task["failure_categories"]
            assert task["expected"]

    def test_golden_evaluation_passes_and_keeps_acceptance_empty(self, tmp_path):
        store = ArtifactStore(tmp_path / "artifacts.db")
        report = run_golden_evaluation(store=store, workdir=tmp_path)
        assert report["verified_success"] is True, report
        assert report["summary"]["passed"] == 3 and report["summary"]["failed"] == 0
        assert report["summary"]["user_accepted"] is None
        assert report["user_accepted"] is None
        assert report["suite"]["task_count"] == len(OFFICE_EVAL_TASKS)
        assert report["failure_categories"] == []
        for name in ("G04", "G05", "G06"):
            result = report["golden"][name]
            assert result["verified_success"] is True, result
            assert result["verdict"] == "pass"
        # Artifacts recorded verification but no implicit acceptance.
        for artifact_id in report["golden"]["G05"]["artifacts"]:
            detail = store.get_artifact(artifact_id)
            assert detail["verified_success"] is True
            assert detail["user_accepted"] is None

    def test_api_verify_accept_and_golden_three_runs(self, monkeypatch):
        from entelechy import api_server

        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        with TestClient(api_server.create_app()) as client:
            env_resp = client.get("/artifacts/environment")
            assert env_resp.status_code == 200
            assert "libreoffice" in env_resp.json() and "quicklook" in env_resp.json()

            catalog = client.get("/office/eval/tasks").json()
            assert 10 <= catalog["count"] <= 20

            for _ in range(3):
                resp = client.post("/office/eval/golden")
                assert resp.status_code == 200, resp.text
                report = resp.json()
                assert report["verified_success"] is True, report
                assert report["golden"]["G04"]["verified_success"] is True
                assert report["golden"]["G05"]["verified_success"] is True
                assert report["golden"]["G06"]["verified_success"] is True
                assert report["user_accepted"] is None

            artifact_id = report["golden"]["G05"]["artifacts"][0]
            detail = client.get(f"/artifacts/{artifact_id}").json()
            assert detail["verified_success"] is True
            assert detail["user_accepted"] is None

            accepted = client.post(f"/artifacts/{artifact_id}/accept", json={"accepted": True, "note": "交付确认"})
            assert accepted.status_code == 200, accepted.text
            assert accepted.json()["user_accepted"] is True
            detail = client.get(f"/artifacts/{artifact_id}").json()
            assert detail["verified_success"] is True
            assert detail["user_accepted"] is True

            failed_verify = client.post(
                f"/artifacts/{artifact_id}/verify",
                json={"expected_numbers": ["99999"]},
            )
            assert failed_verify.status_code == 200
            data = failed_verify.json()
            assert data["verified_success"] is False
            assert "missing_number" in data["verification"]["failure_categories"]
            detail = client.get(f"/artifacts/{artifact_id}").json()
            assert detail["verified_success"] is False
            assert detail["user_accepted"] is True

            # Loopback guard on verification/accept/eval writes.
            monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: False)
            assert client.post(f"/artifacts/{artifact_id}/verify", json={}).status_code == 403
            assert client.post(f"/artifacts/{artifact_id}/accept", json={"accepted": True}).status_code == 403
            assert client.post("/office/eval/golden").status_code == 403
