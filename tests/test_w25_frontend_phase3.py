"""W25 frontend Phase 3: real artifacts, files editor, diff review comments, browser settings."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestWorkbenchTabsWiring:
    def test_status_panel_uses_real_workbench_components(self):
        status = _read(SRC / "components" / "StatusPanel.tsx")
        assert 'from "./workbench/ArtifactsTab"' in status
        assert 'from "./workbench/FilesTab"' in status
        assert 'from "./workbench/ChangesTab"' in status
        assert "<ArtifactsTab toast={toast} onQuoteToChat={onQuoteToChat} />" in status
        assert "<FilesTab" in status and "onQuoteToChat={onQuoteToChat}" in status
        assert "<ChangesTab toast={toast} onQuoteToChat={onQuoteToChat} onOpenView={onOpenView} />" in status
        assert "onQuoteToChat?: (text: string) => void;" in status

    def test_quote_to_chat_and_per_session_tabs(self):
        app = _read(SRC / "App.tsx")
        hook = _read(SRC / "hooks" / "useWorkbench.ts")
        assert "const quoteToChat = useCallback" in hook
        assert "setChatDraft({ text, nonce: Date.now() })" in hook
        assert "draftRequest={chatDraft}" in app
        assert "entelechy_workbench_tab_v1:" in hook
        assert "onQuoteToChat={quoteToChat}" in app
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        assert "draftRequest?: { text: string; nonce: number } | null;" in chat
        assert "workbench \"quote to chat\" injects draft text" in chat
        assert "draftRequest?.nonce" in chat


class TestWorkbenchComponents:
    def test_artifacts_tab_uses_real_api(self):
        src = _read(SRC / "components" / "workbench" / "ArtifactsTab.tsx")
        assert "api.listArtifacts(30)" in src
        assert "ArtifactPreview" in src and "previewName" in src
        assert "引用" in src and "onQuoteToChat" in src
        assert "artifact-card__actions" in src
        assert "toast(\"已引用到对话输入框\"" in src

    def test_files_tab_tree_preview_edit_save_and_quote(self):
        src = _read(SRC / "components" / "workbench" / "FilesTab.tsx")
        assert "api.getFsTree(" in src and "api.readFile(" in src and "api.writeFile(" in src
        assert "wbf-tree" in src and "wbf-preview" in src and "wbf-editor" in src
        assert "setEditing" in src and "局部修改" in src
        assert "wb-selection-bar" in src and "onQuoteToChat" in src
        assert "captureSelection" in src and "window.getSelection" in src

    def test_changes_tab_diff_and_inline_comments(self):
        src = _read(SRC / "components" / "workbench" / "ChangesTab.tsx")
        assert "api.listCodeSessions()" in src and "api.getCodeDiff(" in src
        assert "sliceDiff(" in src and "wbc-diff" in src
        assert "DiffComment" in src and "addComment" in src and "quoteComment" in src
        assert "添加评论" in src and "引用到对话" in src
        assert "wbc-comment-form" in src

    def test_phase3_css(self):
        css = _read(SRC / "styles" / "09-workbench.css")
        for sel in (".artifact-card", ".wbf-tree", ".wbf-editor", ".wb-selection-bar", ".wbc-diff", ".wbc-comment", ".ib-settings"):
            assert sel in css, sel


class TestBrowserConfiguration:
    def test_browser_settings_status_install_homepage_and_domain_guard(self):
        src = _read(SRC / "components" / "InspectorBrowser.tsx")
        assert "getBrowserStatus" in src and "browserInstall" in src
        assert "BrowserPrefs" in src and "entelechy_browser_settings_v1" in src
        assert "默认主页" in src and "搜索引擎" in src and "自动化权限策略" in src
        assert "允许域名" in src and "阻止域名" in src
        assert "一键安装 Chromium" in src
        assert "function checkDomain(" in src
        assert "在阻止列表中" in src and "不在允许列表中" in src
        assert "SEARCH_ENDPOINTS" in src and "ib-settings-btn" in src
        assert "const blocked = checkDomain(full, prefs)" in src
        assert "const blocked = checkDomain(full, prefsRef.current)" in src
