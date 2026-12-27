"""W43: sixth rectification batch — LLM slide rewrite backend + API wiring."""
from __future__ import annotations

import asyncio
from pathlib import Path

from pptx import Presentation

ROOT = Path(__file__).resolve().parents[1]


def _deck(tmp_path: Path) -> Path:
    from entelechy.tools import document_gen

    orig = document_gen.get_generated_dir
    document_gen.get_generated_dir = lambda: tmp_path
    try:
        res = asyncio.run(
            document_gen.make_pptx(
                title="旧标题",
                filename="ai_slide",
                slides=[{"title": "要点", "layout": "bullets", "bullets": ["旧要点一", "旧要点二"]}],
            )
        )
    finally:
        document_gen.get_generated_dir = orig
    assert res["success"] is True, res
    return tmp_path / "ai_slide.pptx"


class _FakeStore:
    def __init__(self, source_path: Path):
        self.source_path = source_path
        self.added = []

    def get_artifact(self, artifact_id):
        return {
            "artifact_id": artifact_id,
            "name": self.source_path.name,
            "latest_version": 1,
            "source_run_id": None,
            "version": {
                "version": 1,
                "name": self.source_path.name,
                "content_hash": "h",
                "size": self.source_path.stat().st_size,
                "mime": "application/vnd.openxmlformats-officedocument.presentationml.presentation",
            },
        }

    def add_version(self, artifact_id, *, name, source_run_id=None, lineage=None):
        self.added.append({"artifact_id": artifact_id, "name": name, "lineage": lineage})
        return {
            "artifact_id": artifact_id,
            "latest_version": 2,
            "version": {"version": 2, "name": name},
            "lineage": lineage,
        }


class TestSlideRewriteBackend:
    def test_extract_pptx_slide_title_and_lines(self, tmp_path, monkeypatch):
        from entelechy.artifacts import edit

        source = _deck(tmp_path)
        monkeypatch.setattr(edit, "resolve_generated_name", lambda name: source)
        store = _FakeStore(source)
        info = edit.extract_pptx_slide("art_1", 1, store=store)
        assert info["slide_count"] == 2
        assert info["title"] == "旧标题"
        assert any("Old" not in ln for ln in info["lines"])
        info2 = edit.extract_pptx_slide("art_1", 2, store=store)
        assert info2["title"] == "要点"
        assert any("旧要点一" in ln for ln in info2["lines"])

    def test_upgrade_pptx_slide_creates_new_version_and_rewrites_text(self, tmp_path, monkeypatch):
        from entelechy.artifacts import edit

        source = _deck(tmp_path)
        monkeypatch.setattr(edit, "resolve_generated_name", lambda name: source)
        monkeypatch.setattr(edit, "generated_root", lambda: tmp_path)
        store = _FakeStore(source)
        updated = edit.upgrade_pptx_slide(
            "art_1", 1,
            title="新标题",
            bullets=["新要点一", "新要点二", "新要点三"],
            instruction="更精炼",
            store=store,
        )
        assert updated["latest_version"] == 2
        assert store.added and store.added[0]["lineage"]["operation"] == "ai_rewrite_slide"
        new_path = tmp_path / store.added[0]["name"]
        assert new_path.is_file()
        prs = Presentation(str(new_path))
        texts = [sh.text_frame.text for sh in prs.slides[0].shapes if getattr(sh, "has_text_frame", False)]
        assert any("新标题" in t for t in texts)
        assert any("新要点一" in t for t in texts)

    def test_rewrite_api_route_registered(self):
        text = (ROOT / "entelechy/api_artifacts.py").read_text(encoding="utf-8")
        assert '@app.post("/artifacts/{artifact_id}/rewrite")' in text
        assert "upgrade_pptx_slide" in text
        api_client = (ROOT / "client/src/api.ts").read_text(encoding="utf-8")
        assert "rewriteArtifactSlide" in api_client
