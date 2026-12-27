"""W35: regression tests for remaining trial findings.

Covers:
- code_execute default timeout raised to 30s
- PPTX image layouts in /artifacts/generate and document_gen.make_pptx
- managed science Python environment detection / terminal PATH / status API
"""
from __future__ import annotations

import asyncio
import base64
import importlib
import inspect
import io
import uuid
from pathlib import Path

import pytest
from PIL import Image
from pptx import Presentation
from pptx.enum.shapes import MSO_SHAPE_TYPE

from entelechy.artifacts.generate import generate_artifact
from entelechy.artifacts.model import resolve_generated_name
from entelechy.artifacts.store import ArtifactStore


def _make_png(path: Path) -> Path:
    buf = io.BytesIO()
    Image.new("RGB", (320, 180), (40, 100, 180)).save(buf, format="PNG")
    path.write_bytes(buf.getvalue())
    return path


class TestDefaultTimeouts:
    def test_tool_config_default_code_execute_timeout_is_30(self):
        from entelechy.config import ToolConfig

        assert ToolConfig().code_execute_timeout == 30.0

    def test_code_execute_signature_default_is_30(self):
        ce = importlib.import_module("entelechy.tools.code_execute")
        sig = inspect.signature(ce.code_execute)
        assert sig.parameters["timeout"].default == 30.0


class TestPptxImageSupport:
    def test_artifact_generate_supports_image_layout_and_data_uri(self, tmp_path):
        img = _make_png(tmp_path / "fig.png")
        data_uri = "data:image/png;base64," + base64.b64encode(img.read_bytes()).decode()
        unique = f"w35_img_{uuid.uuid4().hex[:8]}"
        spec = {
            "title": "插图测试",
            "slides": [
                {"title": "本地路径", "layout": "image", "image": str(img), "caption": "图1"},
                {"title": "Data URI", "image": {"data": data_uri, "caption": "图2"}},
                {"title": "缺失图片回退", "layout": "image", "image": str(tmp_path / "missing.png"),
                 "bullets": ["回退要点"]},
            ],
        }
        artifact = generate_artifact(
            "pptx", spec, template="briefing", store=ArtifactStore(tmp_path / "a.db"), filename=unique
        )
        name = artifact["version"]["name"]
        path = resolve_generated_name(name)
        try:
            prs = Presentation(str(path))
            assert len(prs.slides) == 4  # cover + 3 content slides
            pic_counts = [
                len([sh for sh in s.shapes if sh.shape_type == MSO_SHAPE_TYPE.PICTURE])
                for s in prs.slides
            ]
            assert pic_counts[1] == 1
            assert pic_counts[2] == 1
            assert pic_counts[3] == 0  # invalid image falls back to bullets
            fallback_text = " ".join(
                sh.text_frame.text for sh in prs.slides[3].shapes if sh.has_text_frame
            )
            assert "回退要点" in fallback_text
        finally:
            path.unlink(missing_ok=True)

    def test_document_gen_image_accepts_local_path_and_data_uri(self, tmp_path):
        from entelechy.tools.document_gen import make_pptx

        img = _make_png(tmp_path / "fig2.png")
        data_uri = "data:image/png;base64," + base64.b64encode(img.read_bytes()).decode()
        res = asyncio.run(
            make_pptx(
                title=f"文档工具插图{uuid.uuid4().hex[:6]}",
                slides=[
                    {"title": "本地图片", "layout": "image", "image": {"path": str(img), "caption": "cap"}},
                    {"title": "DataURI", "layout": "image", "image": {"data": data_uri, "caption": "cap2"}},
                ],
            )
        )
        assert res["success"] is True, res
        path = Path(res["path"])
        try:
            prs = Presentation(str(path))
            pics = sum(
                1 for s in prs.slides for sh in s.shapes
                if sh.shape_type == MSO_SHAPE_TYPE.PICTURE
            )
            assert pics == 2
        finally:
            path.unlink(missing_ok=True)


class TestOutputFilenameSupport:
    def test_make_pptx_honors_filename_and_strips_dirs(self, tmp_path):
        from entelechy.tools.document_gen import make_pptx

        unique = f"w35_named_{uuid.uuid4().hex[:6]}"
        res = asyncio.run(
            make_pptx(
                title="原标题",
                filename=f"slides/{unique}.pptx",
                slides=[{"title": "page", "bullets": ["a"]}],
            )
        )
        assert res["success"] is True
        assert res["filename"] == f"{unique}.pptx"
        path = Path(res["path"])
        try:
            assert path.is_file()
            assert path.parent.name == "generated"
        finally:
            path.unlink(missing_ok=True)

    def test_make_docx_honors_filename_and_blocks_traversal(self, tmp_path):
        from entelechy.tools.document_gen import make_docx

        unique = f"w35_doc_{uuid.uuid4().hex[:6]}"
        res = asyncio.run(
            make_docx(title="原标题", filename=f"../../evil/{unique}.docx", body="hello")
        )
        assert res["success"] is True
        assert res["filename"] == f"{unique}.docx"
        path = Path(res["path"])
        try:
            assert path.is_file()
            assert path.parent.name == "generated"
        finally:
            path.unlink(missing_ok=True)

    def test_tool_schemas_expose_filename(self):
        root = Path(__file__).resolve().parents[1]
        tools_dir = root / "entelechy" / "tools"
        src = "\n".join(
            p.read_text(encoding="utf-8")
            for p in [tools_dir / "__init__.py", *sorted(tools_dir.glob("builtin_*_tools.py"))]
        )
        assert 'filename=kwargs.get("filename", "")' in src
        assert src.count('"filename": {"type": "string"') >= 2


class TestSciencePythonEnv:
    def test_detect_prefers_explicit_override(self, monkeypatch):
        pe = importlib.import_module("entelechy.core.python_env")
        import sys

        monkeypatch.setenv("ENTELECHY_PYTHON", sys.executable)
        monkeypatch.setattr(pe, "science_venv_python", lambda: "/nonexistent/venv/python")
        assert pe.detect_science_python() == sys.executable

    def test_detect_uses_managed_venv_when_ready(self, tmp_path, monkeypatch):
        pe = importlib.import_module("entelechy.core.python_env")
        venv_py = tmp_path / "bin" / "python"
        venv_py.parent.mkdir(parents=True)
        venv_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
        monkeypatch.delenv("ENTELECHY_PYTHON", raising=False)
        monkeypatch.setattr(pe, "science_venv_python", lambda: str(venv_py))
        monkeypatch.setattr(pe, "venv_has_science", lambda py: py == str(venv_py))
        assert pe.detect_science_python() == str(venv_py)

    def test_terminal_env_prepends_managed_science_venv(self, monkeypatch):
        from entelechy import api_server

        pe = importlib.import_module("entelechy.core.python_env")
        monkeypatch.setattr(pe, "science_venv_python", lambda: "/tmp/science-venv/bin/python")
        env = api_server._terminal_env()
        assert env["PATH"].startswith("/tmp/science-venv/bin" + ":")
        assert env.get("VIRTUAL_ENV") == "/tmp/science-venv"

    def test_install_science_env_success_with_mocked_runner(self, tmp_path, monkeypatch):
        pe = importlib.import_module("entelechy.core.python_env")
        fake_venv = tmp_path / "science-venv"
        fake_py = fake_venv / "bin" / "python"
        # Isolate SCIENCE_VENV so the mocked install never touches the real
        # managed environment under ~/.entelechy.
        monkeypatch.setattr(pe, "SCIENCE_VENV", str(fake_venv))

        async def fake_run(cmd, label, timeout=1200, env=None):
            fake_py.parent.mkdir(parents=True, exist_ok=True)
            fake_py.write_text("#!/bin/sh\nexit 0\n", encoding="utf-8")
            return "ok"

        monkeypatch.setattr(pe, "_bootstrap_candidates", lambda: ["/usr/bin/python3"])
        monkeypatch.setattr(pe, "_run", fake_run)
        monkeypatch.setattr(pe, "science_venv_python", lambda: str(fake_py) if fake_py.exists() else None)
        monkeypatch.setattr(pe, "venv_has_science", lambda py: py == str(fake_py) and fake_py.exists())
        res = asyncio.run(pe.install_science_env())
        assert res["ok"] is True
        assert res["already_installed"] is False
        assert str(fake_py) in res["message"] or "安装完成" in res["message"]
        # pip upgrade must not be attempted (can stall for minutes on slow index)
        labels = []
        # fake_run logs labels via closure if needed; here just assert no pip-upgrade marker exists in source
        src = Path(pe.__file__).read_text(encoding="utf-8")
        assert '"--upgrade", "pip"' not in src

    def test_install_science_env_no_interpreter_returns_error(self, tmp_path, monkeypatch):
        pe = importlib.import_module("entelechy.core.python_env")
        monkeypatch.setattr(pe, "SCIENCE_VENV", str(tmp_path / "science-venv"))
        monkeypatch.setattr(pe, "science_venv_python", lambda: None)
        monkeypatch.setattr(pe, "_bootstrap_candidates", lambda: [])
        res = asyncio.run(pe.install_science_env())
        assert res["ok"] is False
        assert "Python 3.9+" in res["message"]

    def test_python_status_endpoint_and_local_guard_prefix(self, monkeypatch):
        from fastapi.testclient import TestClient

        from entelechy import api_server

        pe = importlib.import_module("entelechy.core.python_env")
        monkeypatch.setattr(pe, "science_status", lambda: {
            "venv_python": None, "venv_ready": False,
            "detected_python": "/opt/anaconda3/bin/python3",
            "packages": ["numpy"], "message": "ok",
        })
        assert "/python/install-science" in api_server._LOCAL_ONLY_MUTATION_PREFIXES
        with TestClient(api_server.create_app()) as client:
            resp = client.get("/python/status")
            assert resp.status_code == 200
            body = resp.json()
            assert body["detected_python"] == "/opt/anaconda3/bin/python3"
            assert "packages" in body
