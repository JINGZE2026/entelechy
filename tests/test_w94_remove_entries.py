"""W94 / 1.15.0 去顶部横幅 + 移除资料库 / 代码工作台 / 文件浏览入口与功能。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_app_has_no_top_banners():
    app = _read(SRC / "App.tsx")
    for gone in (
        "approval-banner",
        "offline-banner",
        "bannerApprovals",
        "quickApprovePending",
        "goToApproval",
        "scrollToApproval",
        "inlinePendingIds",
        'app.approval.bannerTitle',
        'app.approval.bannerHint',
        'app.approval.goReview',
        'app.offline.title',
        'app.offline.retry',
    ):
        assert gone not in app, gone
    # 待确认仍走内联审批卡 + 侧栏待确认标记
    assert "onApprovePermission={handleApprovePermission}" in app
    assert "pendingSessionIds={pendingApprovals" in app


def test_no_banner_css_rules_remain():
    styles = SRC / "styles"
    for path in sorted(styles.glob("*.css")):
        css = _read(path)
        assert "approval-banner" not in css, path.name
        assert "offline-banner" not in css, path.name
        assert ".main:has(> .offline-banner)" not in css, path.name
        assert ".main:has(> .approval-banner)" not in css, path.name


def test_sidebar_has_no_library_code_or_files_entries():
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    for gone in (
        "sidebar.nav.library",
        "sidebar.nav.files",
        "sidebar.nav.code",
        "onOpenLibrary",
        "libraryActive",
        "sidebar__nav-pin",
        'onView("files")',
        'onView("code")',
        "资料库",
        "文件浏览",
        "代码工作台",
    ):
        assert gone not in sidebar, gone
    # 1.23.0：更多里保留记忆中心 / 消息网关，轨迹检查与工作台已移除
    assert 'tr("sidebar.nav.evolution")' in sidebar
    assert 'tr("sidebar.nav.gateway")' in sidebar
    assert 'tr("sidebar.more.trace")' not in sidebar
    assert 'tr("sidebar.nav.tasks")' not in sidebar
    assert 'tr("sidebar.more.toggle")' in sidebar


def test_newtab_page_has_no_library_entry():
    page = _read(SRC / "components" / "NewTabPage.tsx")
    assert "onOpenLibrary" not in page
    assert "ws.newtab.library" not in page
    assert "资料库" not in page
    # 三个入口保留
    for key in ("ws.newtab.folder", "ws.newtab.newFile", "ws.newtab.terminal"):
        assert f't("{key}")' in page, key
    assert 't("ws.newtab.search")' in page


def test_workspace_tabs_hook_has_no_library_or_editor_kind():
    hook = _read(SRC / "hooks" / "useWorkspaceTabs.ts")
    assert '"library"' not in hook
    assert '"editor"' not in hook
    for kind in ('"origin"', '"newtab"', '"artifact"', '"files"', '"browser"', '"terminal"'):
        assert kind in hook, kind


def test_code_and_files_views_are_gone():
    app = _read(SRC / "App.tsx")
    assert 'view === "code"' not in app
    assert 'view === "files"' not in app
    assert "CodePanel" not in app
    assert "FileBrowser" not in app
    assert "ArtifactsTab" not in app
    assert 'kind: "library"' not in app
    assert 'kind: "editor"' not in app
    assert "openLibraryTab" not in app
    rail = _read(SRC / "components" / "Rail.tsx")
    assert '| "files"' not in rail and '| "code"' not in rail
    assert 'id: "code"' not in rail and 'id: "files"' not in rail
    assert "rail.code." not in rail and "rail.files." not in rail
    assert not (SRC / "components" / "CodePanel.tsx").exists()
    assert not (SRC / "components" / "FileBrowser.tsx").exists()
    assert not (SRC / "components" / "code" / "CodeDetailPane.tsx").exists()
    # 其它入口不再跳转到已下线的视图
    for name in ("workbench/FilesTab.tsx", "workbench/ChangesTab.tsx"):
        src = _read(SRC / "components" / name)
        assert "onOpenView" not in src, name
        assert "打开完整文件浏览" not in src, name
        assert "打开文件浏览" not in src, name
        assert "打开代码工作台" not in src, name


def test_new_file_creates_markdown_in_project_folder_and_opens_artifact_tab():
    app = _read(SRC / "App.tsx")
    assert 'ws.newFile.untitled' in app
    assert "`${base}.md`" in app
    assert "`${base}-${i}.md`" in app
    assert "await api.getFsTree(folder || \"\", 1)" in app
    assert 'await api.writeFile(path, "")' in app
    assert "openArtifactTab(name)" in app
    assert 'tf("app.toast.newFileFailed"' in app
    strings = _read(SRC / "i18n" / "strings.ts")
    assert '"ws.newFile.untitled": "未命名"' in strings
    assert '"ws.newFile.untitled": "Untitled"' in strings
    assert '"app.toast.newFileFailed": "新建文件失败：{error}"' in strings
    assert '"app.toast.newFileFailed": "Failed to create file: {error}"' in strings


def test_removed_labels_and_i18n_keys_are_gone():
    strings = _read(SRC / "i18n" / "strings.ts")
    for gone in (
        '"rail.code.label"',
        '"rail.files.label"',
        '"sidebar.nav.code"',
        '"sidebar.nav.files"',
        '"sidebar.nav.library"',
        '"ws.tab.library"',
        '"ws.tab.editor"',
        '"ws.newtab.library"',
        '"fb.title"',
        '"code.title"',
    ):
        assert gone not in strings, gone
    assert "资料库" not in strings
    # 顶部横幅文案不再出现在任何字典项
    assert "代码工作台" not in strings

def test_new_file_opens_as_local_text_preview():
    app = _read(SRC / "App.tsx")
    hook = _read(SRC / "hooks" / "useWorkspaceTabs.ts")
    preview = _read(SRC / "components" / "ArtifactPreview.tsx")
    css = _read(SRC / "styles" / "layers" / "07-themes.css")
    assert "openArtifactTab(name, path)" in app
    assert "fsPath={wsActiveTab.fsPath}" in app
    assert "fsPath?: string" in hook
    assert "api.readFile(fsPath)" in preview
    assert "preview-localtext" in preview and ".preview-localtext" in css
