"""W13c: VS Code extension minimal alignment with the desktop API."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXT = ROOT / "client" / "extensions" / "vscode-entelechy"


def _read(rel: str) -> str:
    return (EXT / rel).read_text(encoding="utf-8")


class TestVersionAndConfigAlignment:
    def test_extension_version_matches_app_and_client(self):
        import entelechy

        client_pkg = json.loads((ROOT / "client" / "package.json").read_text(encoding="utf-8"))
        ext_pkg = json.loads((EXT / "package.json").read_text(encoding="utf-8"))
        lock = json.loads((EXT / "package-lock.json").read_text(encoding="utf-8"))
        assert client_pkg["version"] == entelechy.__version__ == "1.26.0"
        assert ext_pkg["version"] == entelechy.__version__
        assert lock["version"] == entelechy.__version__
        assert lock["packages"][""]["version"] == entelechy.__version__

    def test_server_url_defaults_to_auto_discovery_18755_and_8000(self):
        ext_pkg = json.loads((EXT / "package.json").read_text(encoding="utf-8"))
        props = ext_pkg["contributes"]["configuration"]["properties"]
        server_url = props["entelechy.serverUrl"]
        assert server_url["default"] in ("", "auto")
        assert "18755" in server_url["description"] and "8000" in server_url["description"]
        source = _read("src/client.ts")
        assert "AUTO_SERVER_CANDIDATES" in source
        assert "http://127.0.0.1:18755" in source
        assert "http://127.0.0.1:8000" in source
        assert "resolveClientFromConfig" in source

    def test_no_default_auto_confirm_true_in_extension(self):
        for rel in ("src/client.ts", "out/client.js"):
            source = _read(rel)
            assert "autoConfirm ?? true" not in source
            assert "auto_confirm: opts.autoConfirm ?? true" not in source
            assert "autoConfirm ?? false" not in source  # 仅显式 true 才发送
            assert "opts.autoConfirm === true" in source or "autoConfirm === true" in source


class TestApprovalCancelStatusAlignment:
    def test_client_exposes_desktop_aligned_methods(self):
        source = _read("src/client.ts")
        for token in [
            "decideApproval",
            "pendingApprovals",
            "streamRunEvents",
            "cancelRun",
            "getRun",
            "/permissions/approve",
            "/approvals/pending",
            "/runs/${encodeURIComponent(runId)}/events?format=legacy",
        ]:
            assert token in source, token

    def test_panel_handles_approvals_resume_cancel_and_pending_restore(self):
        source = _read("src/panel.ts")
        for token in [
            "approvalDecision",
            "previewDiff",
            "decideApproval",
            "streamRunEvents",
            "pendingApprovals",
            "cancelRun",
            "followRun",
            "waitingApproval",
            "任务仍在后台运行",
            "断开输出",
            "showInlineDiff",
            "vscode.diff",
        ]:
            assert token in source, token
        # Auto-discovered client used everywhere instead of stale sync client.
        ext_source = _read("src/extension.ts")
        assert "clientFromConfig()" not in ext_source
        assert "resolveClientFromConfig" in ext_source

    def test_webview_has_approval_cards_cancel_and_diff_buttons(self):
        js = _read("media/main.js")
        for token in [
            "approvalDecision",
            "allowed_once",
            "denied",
            "previewDiff",
            "查看 Diff",
            "允许一次",
            "拒绝",
            "approvals",
            "approvalResult",
            "runStatus",
            "cancel",
            "任务仍在后台运行",
        ]:
            assert token in js, token
        css = _read("media/style.css")
        for token in [".msg.approval", ".approval-actions", ".approval-result", "result-approved"]:
            assert token in css, token

    def test_compiled_outputs_are_present_and_current(self):
        client_js = _read("out/client.js")
        panel_js = _read("out/panel.js")
        ext_js = _read("out/extension.js")
        assert "permissions/approve" in client_js
        assert "18755" in client_js and "8000" in client_js
        assert "vscode.diff" in panel_js
        assert "buildSelectionTaskText" in ext_js


class TestSelectionContextAndInlineDiff:
    def test_selection_context_includes_language_lines_and_surrounding_code(self):
        source = _read("src/extension.ts")
        for token in [
            "buildSelectionTaskText",
            "document.languageId",
            "相对路径：",
            "语言：",
            "选区：L",
            "上下文（±",
            "先给出简短计划并等待确认",
        ]:
            assert token in source, token

    def test_inline_diff_uses_untitled_documents_and_vscode_diff(self):
        source = _read("src/panel.ts")
        assert "openTextDocument({ content: original, language: languageId })" in source
        assert "openTextDocument({ content: proposed, language: languageId })" in source
        assert "'vscode.diff'" in source

    def test_readme_documents_plan_approval_deferral_and_auto_discovery(self):
        readme = _read("README.md")
        assert "18755" in readme and "8000" in readme
        assert "自动探测" in readme
        assert "Plan 审批延后" in readme
        assert "不默认自动确认" in readme
        assert "0.5.66" not in readme

    def test_vsix_artifact_is_packaged_and_versioned(self):
        import zipfile

        vsix = EXT / "entelechy-vscode-1.26.0.vsix"
        assert vsix.is_file(), "VSIX not built"
        with zipfile.ZipFile(vsix) as z:
            names = set(z.namelist())
            assert {"extension.vsixmanifest", "[Content_Types].xml", "extension/package.json",
                    "extension/out/extension.js", "extension/out/client.js", "extension/media/main.js"} <= names
            manifest = z.read("extension.vsixmanifest").decode("utf-8")
            assert 'Id="entelechy-vscode"' in manifest and 'Version="1.26.0"' in manifest
            pkg = json.loads(z.read("extension/package.json").decode("utf-8"))
            assert pkg["version"] == "1.26.0"
