"""W29 Phase 5C: latent runtime bugs surfaced by ruff's blocking undefined-name gate."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestWebExtractScript:
    @pytest.mark.asyncio
    async def test_webbridge_script_builds_without_name_error(self, monkeypatch):
        from entelechy.tools import web_enhanced

        captured: dict[str, str] = {}
        monkeypatch.setattr(web_enhanced, "_is_webbridge_available", lambda: True)

        async def fake_command(action: str, payload: dict) -> dict:
            captured["action"] = action
            captured["code"] = payload.get("code", "")
            return {"result": {"title": [{"text": "Hello"}]}}

        monkeypatch.setattr(web_enhanced, "_webbridge_command", fake_command)
        result = await web_enhanced.web_extract_structured({"title": "h1"})

        assert result["success"] is True
        assert result["method"] == "webbridge"
        assert captured["action"] == "execute_js"
        assert "text: (el.innerText" in captured["code"]
        assert "selectors = " in captured["code"]


class TestSessionSummaryLogger:
    @pytest.mark.asyncio
    async def test_summarize_failure_returns_empty_without_name_error(self, tmp_path):
        from entelechy.memory.session_manager import SessionManager

        manager = SessionManager(tmp_path / "sessions.db")
        sid = manager.create_session(title="w29")
        manager.add_message(sid, "user", "hello")

        class BrokenLLM:
            async def chat(self, *args, **kwargs):
                raise RuntimeError("llm down")

        assert await manager.summarize_session(sid, BrokenLLM()) == ""


class TestMediaSlideshowFrames:
    def test_slideshow_frames_blends_multiple_images(self):
        pytest.importorskip("PIL")
        from PIL import Image

        from entelechy.models.media_gen import MediaGenerator

        generator = MediaGenerator()
        images = [
            Image.new("RGB", (32, 18), (255, 0, 0)),
            Image.new("RGB", (32, 18), (0, 0, 255)),
        ]
        frames = generator._slideshow_frames(images, 4, "static")
        assert len(frames) == 4
        assert all(isinstance(frame, Image.Image) for frame in frames)


class TestBrowserCloseTool:
    @pytest.mark.asyncio
    async def test_registered_browser_close_resolves_handler(self, monkeypatch):
        import entelechy.tools as tools_pkg
        from entelechy.config import AgentConfig
        from entelechy.tools import register_builtin_tools
        from entelechy.tools.registry import ToolRegistry

        called: list[bool] = []

        async def fake_close():
            called.append(True)
            return {"success": True}

        monkeypatch.setattr(tools_pkg, "browser_close", fake_close)
        registry = ToolRegistry(AgentConfig().tools)
        register_builtin_tools(registry)

        spec = registry.get("browser_close")
        result = await spec.handler()
        assert called == [True]
        assert result == {"success": True}


class TestResearchStreamPersistence:
    def test_report_is_persisted_into_the_session(self, tmp_path, monkeypatch):
        from entelechy import api_server
        from entelechy.research import deep_research

        async def _noop_summary(*args, **kwargs):
            return None

        async def fake_research(topic, cfg, max_sources=8, facets=None, on_progress=None):
            if on_progress is not None:
                await on_progress("research", "done", 1, 1)
            return {"report": "W29-RESEARCH-REPORT", "sources": []}

        monkeypatch.setattr(api_server, "_schedule_session_summary", _noop_summary)
        monkeypatch.setattr(deep_research, "run_deep_research", fake_research)
        with TestClient(api_server.create_app()) as client:
            session_mgr = api_server._api_state["session_mgr"]
            sid = session_mgr.create_session(title="w29-research")
            response = client.post("/research/stream", json={"topic": "test topic", "session_id": sid})
            assert response.status_code == 200, response.text
            assert "W29-RESEARCH-REPORT" in response.text

            messages = client.get(f"/sessions/{sid}").json()
            assert any("W29-RESEARCH-REPORT" in m["content"] for m in messages), messages


class TestQualityGates:
    def test_ci_uses_blocking_ruff_syntax_gate_and_keeps_style_advisory(self):
        ci = _read(ROOT / ".github" / "workflows" / "ci.yml")
        assert "ruff check --select E9,F63,F7,F82 entelechy/ scripts/" in ci
        assert "requirements-dev.txt" not in ci
        assert "bump_version.py --check" in ci

    def test_frontend_component_tests_exist(self):
        terminal_test = SRC / "components" / "workbench" / "TerminalTab.test.tsx"
        shell_test = SRC / "components" / "PanelShell.test.tsx"
        assert terminal_test.is_file() and shell_test.is_file()
        assert "terminalCancel" in _read(terminal_test)
        assert "PanelShell" in _read(shell_test)
