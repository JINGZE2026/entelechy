"""W28 Phase 5A hardening: local API guard, terminal policy/audit/cancel, Tauri capability."""
from __future__ import annotations

import json
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestLocalRequestGuard:
    def test_origin_and_host_helpers(self):
        from entelechy import api_server

        for origin in (
            "tauri://localhost",
            "http://tauri.localhost",
            "http://localhost:1420",
            "http://127.0.0.1:5173",
            "tauri://localhost/",
        ):
            assert api_server._is_trusted_local_origin(origin), origin
        assert not api_server._is_trusted_local_origin("https://evil.example")
        assert not api_server._is_trusted_local_origin("null")
        assert api_server._host_is_local("testclient")
        assert api_server._host_is_local("127.0.0.1")
        assert api_server._host_is_local("::1")
        assert api_server._host_is_local("localhost")
        assert not api_server._host_is_local("192.168.1.20")

    def test_denial_matrix(self):
        from entelechy.api_server import _local_request_denial as deny

        assert deny("GET", "/health", "https://evil.example", "127.0.0.1") is None
        assert deny("POST", "/terminal/exec", "https://evil.example", "127.0.0.1") == "untrusted origin"
        assert deny("DELETE", "/fs/delete", "null", "127.0.0.1") == "untrusted origin"
        assert deny("POST", "/terminal/exec", "tauri://localhost", "127.0.0.1") is None
        assert deny("POST", "/chat", None, "127.0.0.1") is None
        assert deny("POST", "/fs/write", None, "10.0.0.8") == "local request required"
        assert deny("DELETE", "/fs/delete", "https://evil.example", "10.0.0.8") == "local request required"
        assert deny("POST", "/chat", None, "10.0.0.8") is None
        assert deny("POST", "/chat", "https://evil.example", "10.0.0.8") is None

    def test_evil_origin_rejected_trusted_origin_allowed(self, tmp_path, monkeypatch):
        from entelechy import api_server

        monkeypatch.setenv("ENTELECHY_TERMINAL_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        with TestClient(api_server.create_app()) as client:
            blocked = client.post(
                "/terminal/exec",
                json={"command": "echo origin-check"},
                headers={"Origin": "https://evil.example"},
            )
            assert blocked.status_code == 403, blocked.text
            assert "untrusted origin" in blocked.text

            allowed = client.post(
                "/terminal/exec",
                json={"command": "echo origin-check"},
                headers={"Origin": "tauri://localhost"},
            )
            assert allowed.status_code == 200, allowed.text
            assert "origin-check" in allowed.json()["stdout"]

    def test_remote_peer_cannot_call_local_only_mutation(self, tmp_path, monkeypatch):
        from entelechy import api_server

        monkeypatch.setenv("ENTELECHY_BIND_HOST", "127.0.0.1")
        monkeypatch.setenv("ENTELECHY_WORKSPACE_ROOTS", str(tmp_path))
        with TestClient(api_server.create_app(), client=("10.0.0.8", 50000)) as client:
            response = client.post(
                "/fs/write", json={"path": str(tmp_path / "x.txt"), "content": "x"}
            )
            assert response.status_code == 403, response.text
            assert "local request required" in response.text


class TestTerminalHardening:
    def _client(self, monkeypatch, tmp_path: Path) -> TestClient:
        from entelechy import api_server

        monkeypatch.setenv("ENTELECHY_WORKSPACE_ROOTS", str(tmp_path))
        monkeypatch.setenv("ENTELECHY_TERMINAL_AUDIT_LOG", str(tmp_path / "terminal_audit.jsonl"))
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        return TestClient(api_server.create_app())

    def test_dangerous_commands_blocked_and_audited(self, tmp_path, monkeypatch):
        with self._client(monkeypatch, tmp_path) as client:
            for command in ("sudo ls", "rm -rf /", "mkfs.ext4 /dev/sda1"):
                response = client.post("/terminal/exec", json={"command": command})
                assert response.status_code == 403, (command, response.text)
            lines = (tmp_path / "terminal_audit.jsonl").read_text(encoding="utf-8").splitlines()
            entries = [json.loads(line) for line in lines]
            assert len(entries) == 3
            assert all(e["type"] == "denied" for e in entries)
            assert any(e["command"] == "sudo ls" and e["reason"] for e in entries)

    def test_exec_writes_audit_and_audit_endpoint_returns_it(self, tmp_path, monkeypatch):
        with self._client(monkeypatch, tmp_path) as client:
            response = client.post(
                "/terminal/exec",
                json={"command": "echo audited-phase5a", "exec_id": "audit-1"},
            )
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["exec_id"] == "audit-1"
            assert data["cancelled"] is False
            assert "audited-phase5a" in data["stdout"]

            audit = client.get("/terminal/audit", params={"limit": 10})
            assert audit.status_code == 200, audit.text
            entries = audit.json()["entries"]
            assert entries, "audit log should contain the command"
            last = entries[-1]
            assert last["type"] == "exec"
            assert last["command"] == "echo audited-phase5a"
            assert last["exit_code"] == 0 and last["ok"] is True
            assert last["duration_ms"] >= 0

    def test_running_command_can_be_cancelled(self, tmp_path, monkeypatch):
        with self._client(monkeypatch, tmp_path) as client:
            with ThreadPoolExecutor(max_workers=1) as pool:
                future = pool.submit(
                    client.post,
                    "/terminal/exec",
                    json={"command": "sleep 8", "timeout": 20, "exec_id": "cancel-1"},
                )
                cancelled = False
                deadline = time.time() + 5
                while time.time() < deadline:
                    result = client.post("/terminal/cancel/cancel-1")
                    if result.status_code == 200 and result.json().get("cancelled"):
                        cancelled = True
                        break
                    time.sleep(0.1)
                assert cancelled, "running command was not found for cancellation"
                response = future.result(timeout=10)
            assert response.status_code == 200, response.text
            data = response.json()
            assert data["cancelled"] is True
            assert data["ok"] is False
            assert data["duration_ms"] < 6000
            assert client.post("/terminal/cancel/cancel-1").json()["cancelled"] is False


class TestFrontendAndCapability:
    def test_terminal_cancel_wiring(self):
        api = _read(SRC / "api.ts")
        assert "export const terminalCancel" in api
        assert "/terminal/cancel/${encodeURIComponent(execId)}" in api
        tab = _read(SRC / "components" / "workbench" / "TerminalTab.tsx")
        assert "api.terminalCancel(activeExecId)" in tab
        assert 't("terminal.cancelled")' in tab and 't("terminal.stop")' in tab
        assert "crypto.randomUUID" in tab
        css = _read(SRC / "styles" / "layers" / "09-workbench.css")
        assert ".wbt-cancel" in css

    def test_tauri_capability_is_minimal(self):
        cap = json.loads(_read(ROOT / "client" / "src-tauri" / "capabilities" / "default.json"))
        permissions = cap["permissions"]
        flat = json.dumps(permissions, ensure_ascii=False)
        assert "shell:allow-spawn" not in flat
        assert "shell:default" not in flat
        assert "python3" not in flat
        assert '"entelechy"' not in flat
        for allowed in ("core:default", "dialog:default"):
            assert allowed in permissions
        lib = _read(ROOT / "client" / "src-tauri" / "src" / "lib.rs")
        assert '.sidecar("entelechy-backend")' in lib
        assert "open_external_url" in lib
        for path in SRC.rglob("*.ts*"):
            if path.is_file() and "node_modules" not in path.parts:
                assert "@tauri-apps/plugin-shell" not in _read(path), path
