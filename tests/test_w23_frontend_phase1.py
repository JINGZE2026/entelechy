"""W23 frontend Phase 0 + Phase 1: White & Blue tokens, workbench shell, browser chrome."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIENT = ROOT / "client"
SRC = CLIENT / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestWhiteBlueTokens:
    def test_barrel_imports_workbench_layer(self):
        barrel = _read(SRC / "styles.css")
        assert '@import "./styles/09-workbench.css";' in barrel
        assert (SRC / "styles" / "09-workbench.css").is_file()

    def test_effective_theme_tokens_are_white_and_blue(self):
        panels = _read(SRC / "styles" / "06-panels.css")
        assert panels.count("--accent: #2563eb;") == 1
        assert "--accent: #2a2a2a;" not in panels
        assert "--accent: #d0a15a;" not in panels
        assert "--bg: #ffffff;" in panels and "--surface-0: #ffffff;" in panels
        themes = _read(SRC / "styles" / "07-themes.css")
        assert "--accent: #7c9cff;" in themes
        assert "--bg: #0f1115;" in themes
        css = _read(SRC / "styles" / "09-workbench.css")
        assert "html[data-theme] .sidebar__nav-btn--primary" in css
        assert "background: var(--accent); color: var(--text-on-accent)" in css
        assert ".scene-cap" in css and ".wb-empty" in css and ".ib-tabs" in css

    def test_light_is_white_dominant_and_logo_kept(self):
        css = _read(SRC / "styles" / "09-workbench.css")
        assert "html[data-theme] .sidebar" in css and "background: var(--sidebar-bg)" in css
        tokens = _read(SRC / "styles" / "01-tokens.css")
        assert "--sidebar-bg: #f8f9fc;" in tokens
        sidebar = _read(SRC / "components" / "Sidebar.tsx")
        assert '/logo-mark-transparent.png' in sidebar
        assert "sidebar__brand-tile" in sidebar


class TestPhase1Shell:
    def test_sidebar_has_result_workbench_navigation(self):
        sidebar = _read(SRC / "components" / "Sidebar.tsx")
        strings = _read(SRC / "i18n" / "strings.ts")
        for key, label in (
            ("sidebar.nav.skills", "技能 · 连接器"),
            ("sidebar.nav.evolution", "资料库 · 记忆"),
            ("sidebar.nav.code", "代码工作台"),
            ("sidebar.nav.files", "文件浏览"),
            ("sidebar.nav.gateway", "消息网关"),
        ):
            assert f'tr("{key}")' in sidebar, key
            assert f'"{key}": "{label}"' in strings, label
        assert 'className={`sidebar__nav-btn sidebar__nav-btn--primary' in sidebar

    def test_hero_scene_capsules_and_prompt_preview(self):
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        assert "const SCENES = [" in chat and "调研分析" in chat
        assert "scene-caps" in chat and "scene-cap" in chat
        assert "previewPrompt" in chat
        assert "示例指令：" in chat
        assert "今天想推进哪件事？" in chat
        assert 'role="tablist"' in chat

    def test_right_workbench_tabs_and_empty_states(self):
        status = _read(SRC / "components" / "StatusPanel.tsx")
        strings = _read(SRC / "i18n" / "strings.ts")
        for key, label in (
            ("status.tab.monitor", "任务监控"),
            ("status.tab.artifacts", "产物"),
            ("status.tab.browser", "网页"),
            ("status.tab.files", "文件夹"),
            ("status.tab.changes", "变更"),
            ("status.tab.terminal", "终端"),
        ):
            assert f'labelKey: "{key}"' in status, key
            assert f'"{key}": "{label}"' in strings, key
        assert 'import TerminalTab from "./workbench/TerminalTab"' in status
        assert "<TerminalTab folder={folder} />" in status
        assert 't("status.title")' in status and '"status.title": "成果工作台"' in strings
        assert '<InspectorBrowser toast={toast} sessionId={sessionId} request={browserRequest} />' in status
        for icon in ("layers", "globe", "folder", "code", "terminal"):
            assert f'icon: "{icon}"' in status

    def test_app_opens_workbench_on_wide_screens(self):
        app = _read(SRC / "App.tsx")
        assert "window.innerWidth >= 1180" in app
        assert "sessionId={activeId}" in app
        assert "folder={activeProjectFolder}" in app
        assert "onOpenView={(v) => setView(v)}" in app
        assert 'tr("app.inspector.hide")' in app
        assert '"app.inspector.hide": "隐藏右侧工作台"' in _read(SRC / "i18n" / "strings.ts")


class TestBrowserShell:
    def test_browser_tabs_history_and_persistence(self):
        browser = _read(SRC / "components" / "InspectorBrowser.tsx")
        assert 'className="ib-tabs"' in browser
        assert 'role="tablist" aria-label="浏览器标签页"' in browser
        assert 'aria-label="新建标签页"' in browser
        assert "entelechy_browser_tabs_v1:" in browser
        assert "const addTab =" in browser and "const closeTab =" in browser and "const switchTab =" in browser
        assert "const step = (delta: number)" in browser
        assert "history" in browser and "index" in browser
        assert "open_external_url" in browser
        assert 'aria-label="在系统浏览器打开"' in browser
        assert "browser_nav" in browser

    def test_native_external_open_command_registered(self):
        rust = _read(CLIENT / "src-tauri" / "src" / "lib.rs")
        assert "fn open_external_url(url: String)" in rust
        assert "open_external_url" in rust.split("invoke_handler", 1)[1]
        assert 'url.starts_with("http://")' in rust
