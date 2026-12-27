"""W95 / 1.15.0 工作区内置浏览器标签（对标 Trae / 豆包工作）。

覆盖：Rust 原生 webview upsert + 持久化 profile + `browser-loaded` 载荷字段 +
命令注册；App 对 `browser` 标签使用专用 `BrowserTab`（旧 InspectorBrowser 仅保留为
legacy）；24 层最后加载且无 `!important`；共享 URL 归一化 / 域名策略 / 标签
`updateTab`；非桌面端空态文案与无假 iframe。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"
RUST = ROOT / "client" / "src-tauri" / "src" / "lib.rs"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_rust_webview_upsert_profile_and_events():
    rust = _read(RUST)
    # 专用 label：与旧右侧面板的 `browser` webview 隔离
    assert 'const WS_BROWSER_LABEL: &str = "ws-browser";' in rust
    # upsert：同名子 webview 已存在（例如上次挂载残留）时复用并定位 / 导航，
    # 不再因 “label already exists” 静默失败留下空白面板
    assert "fn browser_open(" in rust
    assert "if let Some(existing) = app.get_webview(WS_BROWSER_LABEL)" in rust
    assert "existing.set_position(tauri::LogicalPosition::new(x, y))" in rust
    assert "existing.set_size(tauri::LogicalSize::new(w, h))" in rust
    assert "existing.navigate(parsed)" in rust
    assert "window\n        .add_child(" in rust
    # 持久化 profile：cookies / 登录态跨标签关闭重开保留
    assert ".data_directory(browser_profile_dir(&app))" in rust
    assert "app_data_dir()" in rust
    assert '.join("browser-profile")' in rust
    # browser-loaded 事件载荷 { url, title, phase }，phase 为 started / finished
    assert "struct BrowserLoadedPayload" in rust
    for field in ("url: String", "title: String", "phase: &'static str"):
        assert field in rust, field
    assert '"browser-loaded"' in rust
    assert '"started"' in rust and '"finished"' in rust
    assert "on_page_load" in rust
    assert "PageLoadEvent::Started" in rust and "PageLoadEvent::Finished" in rust
    # 该版本 Webview 没有 title() 读取接口：用 document.title 脚本 + 标题变更回调
    assert 'eval_with_callback("document.title"' in rust
    assert "on_document_title_changed" in rust
    # 导航 / 边界 / 幂等关闭
    assert "fn browser_nav(" in rust
    assert '"history.back()"' in rust and '"history.forward()"' in rust and "location.reload()" in rust
    assert "fn browser_set_bounds(" in rust
    assert "fn browser_navigate(" in rust
    assert "fn browser_close(app: tauri::AppHandle) -> Result<(), String>" in rust
    # 新旧命令全部注册在 invoke_handler
    handler = rust.split("invoke_handler", 1)[1]
    for cmd in (
        "browser_open",
        "browser_set_bounds",
        "browser_navigate",
        "browser_nav",
        "browser_close",
        "open_external_url",
    ):
        assert cmd in handler, cmd


def test_app_mounts_dedicated_browser_tab_for_browser_kind():
    app = _read(SRC / "App.tsx")
    assert 'import BrowserTab from "./components/BrowserTab";' in app
    # 工作区网页标签不再复用旧 InspectorBrowser
    assert "InspectorBrowser" not in app
    assert "ws-tabbody--browser" in app
    assert "<BrowserTab" in app
    assert "hasBrowserTab" in app
    assert "updateTab: updateWorkspaceTab" in app
    assert "onTabMeta=" in app
    assert 'wsActiveTab.kind !== "browser"' in app

    tab = _read(SRC / "components" / "BrowserTab.tsx")
    # 原生命令接线
    for cmd in ("browser_open", "browser_set_bounds", "browser_navigate", "browser_close", "browser_nav", "open_external_url"):
        assert cmd in tab, cmd
    assert '"browser-loaded"' in tab
    # 工具条可访问名与地址胶囊
    for label in ('aria-label="后退"', 'aria-label="前进"', 'aria-label="刷新"', 'aria-label="地址栏"', 'aria-label="在系统浏览器打开"'):
        assert label in tab, label
    assert "ws-browser__progress" in tab
    assert "ResizeObserver" in tab
    # 非桌面端：不渲染假 iframe，只给安静居中空态 + 在系统浏览器打开
    assert "<iframe" not in tab
    assert "内置浏览器仅在桌面应用中可用" in tab
    assert "在系统浏览器打开" in tab
    assert "window.open(" in tab
    # 旧组件保留为 legacy，不删除
    assert (SRC / "components" / "InspectorBrowser.tsx").is_file()
    assert (SRC / "components" / "StatusPanel.tsx").is_file()


def test_shared_browser_helpers_and_update_tab():
    api = _read(SRC / "api.ts")
    for token in ("export function normalizeUrl(", "export function checkDomain(", "export function loadPrefs("):
        assert token in api, token
    hook = _read(SRC / "hooks" / "useWorkspaceTabs.ts")
    assert "const updateTab = useCallback(" in hook
    assert "updateTab," in hook
    tab = _read(SRC / "components" / "BrowserTab.tsx")
    # 纯函数可单测：URL 归一化/策略来自 api.ts，历史推进/回退由 BrowserTab 导出
    assert "normalizeUrl," in tab and "checkDomain," in tab and "loadPrefs," in tab
    assert "export function pushHistory(" in tab
    assert "export function stepHistory(" in tab
    assert "tabStates = new Map" in tab


def test_browser_layer_is_last_and_important_free():
    entry = _read(SRC / "styles.css")
    imports = [line for line in entry.splitlines() if line.startswith("@import ")]
    assert imports[-1] == '@import "./styles/25-capability.css";'
    assert imports[-2] == '@import "./styles/24-browser.css";'
    assert imports[-3] == '@import "./styles/23-collapsed.css";'
    css = _read(SRC / "styles" / "24-browser.css")
    assert "!important" not in css
    # 令牌驱动（沿用 21 层 --pv-*），明暗主题自动映射
    assert "var(--pv-card)" in css and "var(--pv-line)" in css and "var(--pv-ink)" in css
    assert "html[data-theme][data-theme] .ws-tabbody--browser {" in css
    body = css.split("html[data-theme][data-theme] .ws-tabbody--browser {", 1)[1].split("}", 1)[0]
    assert "padding: 0" in body and "flex-direction: column" in body
    chrome = css.split("html[data-theme][data-theme] .ws-browser__chrome {", 1)[1].split("}", 1)[0]
    assert "height: 44px" in chrome
    pill = css.split("html[data-theme][data-theme] .ws-browser__pill {", 1)[1].split("}", 1)[0]
    assert "flex: 1 1 auto" in pill and "border-radius: 999px" in pill
    canvas = css.split("html[data-theme][data-theme] .ws-browser__canvas {", 1)[1].split("}", 1)[0]
    assert "flex: 1 1 auto" in canvas and "min-height: 0" in canvas
    assert "ws-browser-progress" in css and "ws-browser-spin" in css
