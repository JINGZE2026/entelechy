"""W33 Phase 5E: interactive PTY terminal sessions (local-only, audited, cancelled on close)."""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"

pytestmark = pytest.mark.skipif(sys.platform == "win32", reason="PTY is POSIX-only")


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestPtySessions:
    def _client(self, monkeypatch, tmp_path: Path) -> TestClient:
        from entelechy import api_server

        monkeypatch.setenv("ENTELECHY_WORKSPACE_ROOTS", str(tmp_path))
        monkeypatch.setenv("ENTELECHY_TERMINAL_AUDIT_LOG", str(tmp_path / "terminal_audit.jsonl"))
        monkeypatch.setenv("SHELL", "/bin/sh")
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        return TestClient(api_server.create_app())

    def _poll_until(self, client: TestClient, sid: str, needle: str, timeout: float = 6.0) -> str:
        deadline = time.time() + timeout
        collected = ""
        offset = 0
        while time.time() < deadline:
            res = client.get(f"/terminal/session/{sid}", params={"after": offset})
            assert res.status_code == 200, res.text
            data = res.json()
            offset = data["offset"]
            collected += data["chunk"]
            if needle in collected:
                return collected
            time.sleep(0.05)
        raise AssertionError(f"PTY output never contained {needle!r}: {collected!r}")

    def test_create_interact_close_and_audit(self, tmp_path, monkeypatch):
        with self._client(monkeypatch, tmp_path) as client:
            created = client.post("/terminal/session", json={"cwd": str(tmp_path)})
            assert created.status_code == 200, created.text
            info = created.json()
            sid = info["session_id"]
            assert info["shell"] and Path(info["cwd"]).resolve() == tmp_path.resolve()
            assert info["exited"] is False

            time.sleep(0.2)
            sent = client.post(f"/terminal/session/{sid}/input", json={"data": "echo pty-phase5e\r"})
            assert sent.status_code == 200, sent.text
            assert sent.json()["ok"] is True
            output = self._poll_until(client, sid, "pty-phase5e")
            assert "pty-phase5e" in output

            closed = client.delete(f"/terminal/session/{sid}")
            assert closed.status_code == 200, closed.text
            assert closed.json()["ok"] is True

            deadline = time.time() + 3
            polled = {}
            while time.time() < deadline:
                polled = client.get(f"/terminal/session/{sid}").json()
                if polled["exited"]:
                    break
                time.sleep(0.05)
            assert polled["exited"] is True

            entries: list[dict] = []
            deadline = time.time() + 3
            audit_path = tmp_path / "terminal_audit.jsonl"
            while time.time() < deadline:
                if audit_path.is_file():
                    entries = [json.loads(line) for line in audit_path.read_text(encoding="utf-8").splitlines()]
                    if any(e["type"] == "pty_close" and e.get("session_id") == sid for e in entries):
                        break
                time.sleep(0.05)
            types = {entry["type"] for entry in entries}
            assert "pty_open" in types and "pty_close" in types
            close_entry = next(e for e in entries if e["type"] == "pty_close")
            assert close_entry["bytes_in"] >= len("echo pty-phase5e\r")
            assert close_entry["duration_ms"] >= 0

    def test_unknown_session_and_remote_peer_denied(self, tmp_path, monkeypatch):
        from entelechy import api_server

        monkeypatch.setenv("ENTELECHY_WORKSPACE_ROOTS", str(tmp_path))
        monkeypatch.setenv("ENTELECHY_TERMINAL_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
        with self._client(monkeypatch, tmp_path) as client:
            assert client.get("/terminal/session/does-not-exist").status_code == 404
            assert client.post("/terminal/session/does-not-exist/input", json={"data": "x"}).status_code == 404

        with TestClient(api_server.create_app(), client=("10.0.0.9", 50000)) as remote:
            denied = remote.post("/terminal/session", json={"cwd": str(tmp_path)})
            assert denied.status_code == 403, denied.text
            assert "local request required" in denied.text

    def test_origin_guard_and_session_limit(self, tmp_path, monkeypatch):
        with self._client(monkeypatch, tmp_path) as client:
            evil = client.post(
                "/terminal/session",
                json={"cwd": str(tmp_path)},
                headers={"Origin": "https://evil.example"},
            )
            assert evil.status_code == 403
            assert "untrusted origin" in evil.text

            first = client.post("/terminal/session", json={"cwd": str(tmp_path)})
            second = client.post("/terminal/session", json={"cwd": str(tmp_path)})
            third = client.post("/terminal/session", json={"cwd": str(tmp_path)})
            assert first.status_code == 200, first.text
            assert second.status_code == 200, second.text
            assert third.status_code == 429
            for response in (first, second):
                client.delete(f"/terminal/session/{response.json()['session_id']}")


class TestPtyFrontendWiring:
    def test_api_client_exposes_pty_endpoints(self):
        api_src = _read(SRC / "api.ts")
        for token in (
            "export interface TerminalSessionInfo",
            "export interface TerminalPollResult",
            "createTerminalSession",
            "sendTerminalInput",
            "pollTerminalSession",
            "closeTerminalSession",
            '"/terminal/session"',
            "/terminal/session/${encodeURIComponent(sessionId)}/input",
            "/terminal/session/${encodeURIComponent(sessionId)}?after=${after}",
        ):
            assert token in api_src, token

    def test_terminal_tab_renders_interactive_pty(self):
        tab = _read(SRC / "components" / "workbench" / "TerminalTab.tsx")
        for token in (
            "api.createTerminalSession",
            "api.pollTerminalSession",
            "api.sendTerminalInput",
            "api.closeTerminalSession",
            "wbt-pty",
            't("terminal.ptyOpen")',
            't("terminal.ptyClose")',
        ):
            assert token in tab, token
        strings = _read(SRC / "i18n" / "strings.ts")
        for key in ("terminal.ptyOpen", "terminal.ptyClose", "terminal.ptyTitle", "terminal.ptySend"):
            assert f'"{key}":' in strings, key
        css = _read(SRC / "styles" / "layers" / "09-workbench.css")
        assert ".wbt-pty" in css
