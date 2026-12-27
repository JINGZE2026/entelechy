"""W90 / 1.15.0 顶部标签工作区（对标豆包）：右侧按钮开新标签页 · 标签关闭规则 · 资料库入口。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_workspace_tabs_hook_encodes_confirmed_close_rules():
    hook = _read(SRC / "hooks" / "useWorkspaceTabs.ts")
    # 进入标签工作区：原页面登记为 origin 标签 + 打开新标签页
    assert 'kind: "origin", title: origin.title' in hook
    assert 'makeTab({ kind: "newtab", title: t("ws.tab.new"), icon: "newTab" })' in hook
    # 新标签页去重：已存在空白新标签页时只聚焦
    assert 'const existing = base.tabs.find((tab) => tab.kind === "newtab");' in hook
    assert "if (existing) return activateTab(base, existing.id);" in hook
    # 关闭激活标签：优先右侧相邻，没有右侧落左侧
    assert "const next = rest[Math.min(idx, rest.length - 1)];" in hook
    # 关闭非激活标签：当前标签不变
    assert "if (id !== state.activeId) return { ...state, tabs: rest, back, forward };" in hook
    # 关闭最后一个标签：退出标签工作区，回到进标签前的原页面
    assert "if (rest.length === 0) return EMPTY;" in hook
    # 产物标签按文件名去重聚焦
    assert 'openTab({ kind: "artifact", title: base, icon: "artifact", path: trimmed, fsPath });' in hook
    # 后退 / 前进
    assert "const goBack = useCallback" in hook and "const goForward = useCallback" in hook


def test_tabbar_and_newtab_components_expose_entries_and_close_buttons():
    bar = _read(SRC / "components" / "WorkspaceTabBar.tsx")
    # 标签用按钮组 + aria-current（tablist 会因并列的关闭按钮触发 axe aria-required-children）
    assert 'role="group" aria-label={t("ws.tab.list")}' in bar
    assert 'aria-current={active ? "page" : undefined}' in bar
    assert 'aria-label={`${t("ws.tab.close")}：${tab.title}`}' in bar
    assert 'aria-label={t("ws.tab.newTab")}' in bar
    assert 'aria-label={t("ws.tab.back")}' in bar
    assert 'aria-label={t("ws.tab.forward")}' in bar
    assert "onClose(tab.id)" in bar
    page = _read(SRC / "components" / "NewTabPage.tsx")
    for key in ("ws.newtab.search", "ws.newtab.folder", "ws.newtab.newFile", "ws.newtab.terminal"):
        assert f't("{key}")' in page, key
    assert "onSearch(value)" in page
    # 资料库入口已移除（1.15.0）
    assert "ws.newtab.library" not in page
    assert "onOpenLibrary" not in page


def test_app_mounts_tab_workspace_instead_of_right_drawer():
    app = _read(SRC / "App.tsx")
    assert "useWorkspaceTabs({ title: originTitle, icon: \"pen\" })" in app
    assert "<WorkspaceTabBar" in app
    assert "<NewTabPage" in app
    assert "onToggleInspector={openWorkspace}" in app
    assert 'inspectorToggleLabel={tr("app.workspace.open")}' in app
    assert "onOpenArtifacts={handleOpenArtifacts}" in app
    assert "closeWorkspaceTab(wsActiveId)" in app
    assert "activateWorkspaceTab(target.id)" in app
    assert "openArtifactTab(name)" in app
    assert "handleOpenArtifacts" in app
    # 资料库标签与资料库入口已移除（1.15.0）
    assert "openLibraryTab" not in app
    assert "ArtifactsTab" not in app
    assert 'kind: "library"' not in app
    # 右侧抽屉与自动展开已下线
    assert "StatusPanel" not in app
    assert "drawer-open" not in app
    assert "drawer-scrim" not in app
    assert "autoOpenedRef" not in app
    # 标签内容区复用真实工作台组件；网页标签使用专用内置浏览器 BrowserTab（旧 InspectorBrowser 仅作 legacy 保留）
    for token in ("FilesTab", "TerminalTab", "BrowserTab", "ArtifactPreview"):
        assert token in app, token
    assert "CodePanel" not in app
    assert "FileBrowser" not in app


def test_chat_deliverables_open_as_tab_and_panel_button_label():
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    assert "onOpenArtifacts?: (name?: string) => void;" in chat
    assert "onClick={() => onOpenArtifacts?.(item)}" in chat
    assert 'title="在标签页打开"' in chat
    assert 'title={inspectorToggleLabel || "打开新标签页"}' in chat
    assert 'aria-label={inspectorToggleLabel || "打开新标签页"}' in chat


def test_sidebar_library_entry_removed_and_styles_layer_intact():
    # 1.15.0：侧栏「资料库」入口与置顶高亮一并移除
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert "onOpenLibrary" not in sidebar
    assert "sidebar.nav.library" not in sidebar
    assert 'className="sidebar__nav-pin"' not in sidebar
    app = _read(SRC / "App.tsx")
    assert "onOpenLibrary={openLibraryTab}" not in app
    assert "libraryActive" not in app
    entry = _read(SRC / "styles.css")
    assert entry.index('@import "./styles/19-workspace-tabs.css";') > entry.index('@import "./styles/18-trae-align.css";')
    css = _read(SRC / "styles" / "19-workspace-tabs.css")
    assert "!important" not in css
    assert "html[data-theme][data-theme] .ws-tabbar {" in css
    assert "html[data-theme][data-theme] .ws-newtab__search {" in css
    assert "html[data-theme][data-theme] .ws-tabbody--artifact .preview-overlay {" in css
    assert "@media (max-width: 720px)" in css
    assert "sidebar__nav-pin" not in css


def test_i18n_keys_for_workspace_tabs_exist_in_both_locales():
    strings = _read(SRC / "i18n" / "strings.ts")
    for line in (
        '"ws.tab.new": "新标签页"',
        '"ws.tab.newTab": "新建标签页"',
        '"ws.tab.close": "关闭标签页"',
        '"ws.tab.back": "后退"',
        '"ws.tab.forward": "前进"',
        '"ws.tab.list": "全部标签页"',
        '"ws.newtab.search": "搜索或输入网址"',
        '"ws.newtab.folder": "打开项目文件夹"',
        '"ws.newtab.newFile": "新建文件"',
        '"ws.newtab.terminal": "打开终端"',
        '"app.workspace.open": "打开新标签页"',
        '"app.cmd.newtab.name": "打开新标签页"',
        '"ws.tab.new": "New tab"',
        '"ws.tab.close": "Close tab"',
        '"ws.newtab.search": "Search or enter URL"',
        '"ws.newtab.folder": "Open project folder"',
        '"ws.newtab.terminal": "Open terminal"',
        '"app.workspace.open": "Open in new tab"',
        '"app.cmd.newtab.name": "Open a new tab"',
    ):
        assert line in strings, line
    # 右侧抽屉旧文案已移除
    assert '"app.inspector.hide"' not in strings
    assert '"app.cmd.inspector.name"' not in strings
    # 资料库 / 新建文件旧标签文案已随入口移除
    for gone in ('"ws.tab.library"', '"ws.newtab.library"', '"sidebar.nav.library"', '"ws.tab.editor"'):
        assert gone not in strings, gone
