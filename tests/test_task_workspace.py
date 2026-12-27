"""TaskWorkspace contract tests."""
from __future__ import annotations

from entelechy.core.quality_rubric import RubricItem, RubricReport
from entelechy.core.task_workspace import TaskWorkspace


def test_task_workspace_saves_brief_verification_manifest(tmp_path):
    ws = TaskWorkspace(tmp_path, "run_123/../x")
    assert ws.root.parent == (tmp_path / ".entelechy" / "tasks").resolve()

    brief_path = ws.save_brief({
        "task_type": "ppt",
        "constraints": {"min_slides": 15},
    })
    report = RubricReport(
        task_type="ppt",
        items=[RubricItem("sections", "指定章节", True, "all present")],
    )
    verification_path = ws.save_verification(report)
    manifest_path = ws.save_manifest(
        deliverables=[{"name": "demo.pptx", "path": str(tmp_path / "demo.pptx")}],
        quality=report.to_dict(),
    )

    assert brief_path.is_file()
    assert verification_path.is_file()
    assert manifest_path.is_file()
    assert ws.load_json("brief.json")["constraints"]["min_slides"] == 15
    assert ws.load_json("verification.json")["task_type"] == "ppt"
    assert ws.load_json("manifest.json")["deliverables"][0]["name"] == "demo.pptx"


def test_task_workspace_rejects_unsupported_file(tmp_path):
    ws = TaskWorkspace(tmp_path, "run_1")
    try:
        ws.load_json("../secret.json")
    except ValueError as exc:
        assert "unsupported" in str(exc)
    else:
        raise AssertionError("unsupported path must be rejected")
