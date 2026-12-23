"""W26 frontend Phase 4: bounded terminal exec, panel family unification, settings polish."""
from __future__ import annotations

from pathlib import Path

import pytest
from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestTerminalExecApi:
    def _client(self, monkeypatch, workspace: Path):
        from entelechy import api_server

        monkeypatch.setenv("ENTELECHY_WORKSPACE_ROOTS", str(workspace))
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        return TestClient(api_server.create_app())

    def test_runs_command_in_workspace_and_captures_output(self, tmp_path, monkeypatch):
        with self._client(monkeypatch, tmp_path) as client:
            resp = client.post("/terminal/exec", json={"command": "echo hello-phase4"})
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["ok"] is True
            assert data["exit_code"] == 0
            assert "hello-phase4" in data["stdout"]
            assert data["cwd"] == str(tmp_path.resolve())
            assert data["timed_out"] is False
            assert data["truncated"] is False
            assert data["duration_ms"] >= 0

    def test_nonzero_exit_and_stderr(self, tmp_path, monkeypatch):
        with self._client(monkeypatch, tmp_path) as client:
            resp = client.post("/terminal/exec", json={"command": "echo oops >&2; exit 3"})
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["ok"] is False
            assert data["exit_code"] == 3
            assert "oops" in data["stderr"]

    def test_timeout_kills_process_group(self, tmp_path, monkeypatch):
        with self._client(monkeypatch, tmp_path) as client:
            resp = client.post("/terminal/exec", json={"command": "sleep 5", "timeout": 1})
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["timed_out"] is True
            assert data["ok"] is False
            assert data["exit_code"] == -1
            assert data["duration_ms"] < 4000

    def test_cwd_outside_workspace_is_rejected(self, tmp_path, monkeypatch):
        with self._client(monkeypatch, tmp_path) as client:
            resp = client.post("/terminal/exec", json={"command": "pwd", "cwd": "/"})
            assert resp.status_code == 403

    def test_validation_and_loopback_only(self, tmp_path, monkeypatch):
        from entelechy import api_server

        with self._client(monkeypatch, tmp_path) as client:
            assert client.post("/terminal/exec", json={"command": "   "}).status_code == 400
            assert client.post("/terminal/exec", json={"command": "x" * 2001}).status_code == 413

            monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: False)
            assert client.post("/terminal/exec", json={"command": "echo nope"}).status_code == 403

    def test_secret_env_vars_are_not_inherited(self, tmp_path, monkeypatch):
        monkeypatch.setenv("PHASE4_DEMO_API_KEY", "should-not-leak")
        with self._client(monkeypatch, tmp_path) as client:
            resp = client.post("/terminal/exec", json={"command": "printenv PHASE4_DEMO_API_KEY || true"})
            assert resp.status_code == 200, resp.text
            assert "should-not-leak" not in resp.json()["stdout"]


class TestTerminalFrontend:
    def test_api_client_exposes_bounded_terminal_exec(self):
        api = _read(SRC / "api.ts")
        assert "export interface TerminalResult {" in api
        assert 'postJSON<TerminalResult>("/terminal/exec", { command, cwd, timeout, exec_id: execId })' in api
        assert "export const terminalExec" in api
        assert "export const terminalCancel" in api

    def test_terminal_tab_wiring_and_features(self):
        tab = _read(SRC / "components" / "workbench" / "TerminalTab.tsx")
        assert "api.terminalExec(command, cwd, 15, execId)" in tab
        assert "entelechy_terminal_history_v1" in tab
        assert "ArrowUp" in tab and "ArrowDown" in tab
        assert "QUICK_COMMANDS" in tab and "git status --short" in tab
        assert 'tf("terminal.exitCode"' in tab
        assert 't("terminal.timeout")' in tab and 't("terminal.truncated")' in tab
        assert 'from "../../i18n/strings"' in tab
        assert 't("terminal.hint")' in tab
        strings = _read(SRC / "i18n" / "strings.ts")
        assert "受限命令执行" in strings
        assert 'role="log"' in tab
        status = _read(SRC / "components" / "StatusPanel.tsx")
        assert 'import TerminalTab from "./workbench/TerminalTab"' in status
        assert "<TerminalTab folder={folder} />" in status

    def test_terminal_css(self):
        css = _read(SRC / "styles" / "09-workbench.css")
        for sel in (".wbt-log", ".wbt-entry", ".wbt-stdout", ".wbt-stderr", ".wbt-input", ".wbt-hint"):
            assert sel in css, sel


class TestPanelFamilyUnification:
    def test_shared_panel_shell_used_by_major_panels(self):
        shell = _read(SRC / "components" / "PanelShell.tsx")
        assert "extra?: ReactNode;" in shell
        assert "{extra}" in shell
        for name, marker in (
            ("FileBrowser.tsx", 'title={t("fb.title")}'),
            ("CodePanel.tsx", 'title={t("code.title")}'),
            ("GatewayPanel.tsx", 'title={t("gw.title")}'),
        ):
            src = _read(SRC / "components" / name)
            assert 'from "./PanelShell"' in src, name
            assert "<PanelShell" in src and "</PanelShell>" in src, name
            assert marker in src, name
        strings = _read(SRC / "i18n" / "strings.ts")
        assert '"fb.title": "项目浏览器"' in strings

    def test_settings_uses_unified_header_icon_and_tokens(self):
        settings = _read(SRC / "components" / "SettingsPanel.tsx")
        assert '<Icon name="settings" size={16} /> {t("settings.title")}' in settings
        css = _read(SRC / "styles" / "09-workbench.css")
        for sel in (
            "html[data-theme] .panel-head",
            "html[data-theme] .settings-tabs button.active",
            "html[data-theme] .settings-card",
            "html[data-theme] .task-center__head",
            "html[data-theme] .capability-hub__head",
            "html[data-theme] .panel-state",
        ):
            assert sel in css, sel
