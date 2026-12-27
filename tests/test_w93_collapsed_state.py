"""W93 / 1.15.0 收起侧栏态（对标真实豆包工作）：无图标栏 · 顶栏避让红绿灯 · 唯一展开入口。

覆盖：23 层最后加载且无 !important · 收起态隐藏 rail 且主区域全宽 · 收起态顶栏左侧
92px 避让 macOS 红绿灯 · 首页左上展开 + 右上三个快捷操作 · 任务页聊天头左侧展开
按钮仅收起态渲染 · 标签栏收起态仅左侧一个展开按钮（无重复）· 展开态规则不受影响。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_collapsed_layer_is_last_and_important_free():
    entry = _read(SRC / "styles.css")
    imports = [line for line in entry.splitlines() if line.startswith("@import ")]
    assert imports[-1] == '@import "./styles/25-capability.css";'
    assert imports[-2] == '@import "./styles/24-browser.css";'
    assert imports[-3] == '@import "./styles/23-collapsed.css";'
    assert imports[-4] == '@import "./styles/22-doubao-align.css";'
    assert entry.index('@import "./styles/24-browser.css";') > entry.index(
        '@import "./styles/23-collapsed.css";'
    )
    assert entry.index('@import "./styles/23-collapsed.css";') > entry.index(
        '@import "./styles/22-doubao-align.css";'
    )
    css = _read(SRC / "styles" / "23-collapsed.css")
    assert "!important" not in css


def test_rail_hidden_when_collapsed_and_main_full_width():
    css = _read(SRC / "styles" / "23-collapsed.css")
    assert "html[data-theme][data-theme] .workspace.sidebar-collapsed > .rail { display: none; }" in css
    assert "html[data-theme][data-theme] .workspace.sidebar-collapsed > .main {" in css
    block = css.split("html[data-theme][data-theme] .workspace.sidebar-collapsed > .main {", 1)[1].split("}", 1)[0]
    assert "flex: 1 1 auto" in block and "width: 100%" in block
    # 所有收起态覆盖都限定在 .sidebar-collapsed 下，展开态不受影响。
    scoped = [
        line
        for line in css.splitlines()
        if line.startswith("html[data-theme][data-theme] .workspace.sidebar-collapsed")
        or line.startswith("html[data-theme][data-theme] .main {")
    ]
    assert scoped


def test_collapsed_top_bars_clear_mac_traffic_lights():
    css = _read(SRC / "styles" / "23-collapsed.css")
    assert "html[data-theme][data-theme] .workspace.sidebar-collapsed .chat__head { padding-left: 92px; }" in css
    assert "html[data-theme][data-theme] .workspace.sidebar-collapsed .ws-tabbar { padding-left: 92px; }" in css
    # 其它能力面板的顶部条同样避让红绿灯。
    assert ".workspace.sidebar-collapsed .view-host > .panel > .panel-head" in css
    assert "max(92px," in css


def test_home_collapsed_controls_exist_with_expand_and_quick_actions():
    app = _read(SRC / "App.tsx")
    bar = app.split('className="home-collapsed-bar"', 1)[1].split("{wsOpen && (", 1)[0]
    assert "{!sidebarOpen && isChat && !wsOpen && turns.length === 0 && (" in app
    # 左上：展开侧栏（唯一 aria/title 文案）
    toggle = bar.split('className="home-collapsed-btn home-collapsed-toggle"', 1)[1].split("</button>", 1)[0]
    assert 'onClick={toggleSidebar}' in toggle
    assert 'tr("rail.expand")' in toggle
    assert 'Icon name="panelLeft"' in toggle
    # 右上：命令面板 / 主题 / 设置 三个快捷操作
    quick = bar.split('className="home-collapsed-quick"', 1)[1]
    assert "setPaletteOpen(true)" in quick and 'Icon name="command"' in quick
    assert 'Icon name={theme === "dark" ? "sun" : "moon"}' in quick and "onClick={toggleTheme}" in quick
    assert "setShowSettings(true)" in quick and 'Icon name="settings"' in quick
    strings = _read(SRC / "i18n" / "strings.ts")
    assert '"rail.expand": "展开侧栏"' in strings
    # 位置：left 92px / top ~10px，且 .main 为相对定位。
    css = _read(SRC / "styles" / "23-collapsed.css")
    home = css.split("html[data-theme][data-theme] .home-collapsed-bar {", 1)[1].split("}", 1)[0]
    assert "position: absolute" in home and "left: 92px" in home and "top: 10px" in home
    assert "html[data-theme][data-theme] .main { position: relative; }" in css
    # 旧浮动 windowbar 入口已从 App 移除，不残留隐藏的重复「展开侧栏」按钮。
    assert 'className="windowbar"' not in app


def test_header_left_expand_toggle_rendered_only_when_collapsed():
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    assert "sidebarCollapsed?: boolean;" in chat
    assert "onToggleSidebar?: () => void;" in chat
    assert "{sidebarCollapsed && onToggleSidebar && (" in chat
    left = chat.split('className="chat__head-left"', 1)[1].split("</div>", 1)[0]
    assert 'className="chat__head-btn chat__head-toggle"' in left
    assert 'onClick={onToggleSidebar}' in left
    assert 't("rail.expand")' in left
    assert 'Icon name="panelLeft"' in left
    app = _read(SRC / "App.tsx")
    assert "sidebarCollapsed={!sidebarOpen}" in app
    assert "onToggleSidebar={toggleSidebar}" in app


def test_workspace_tabbar_has_single_expand_toggle_when_collapsed():
    bar = _read(SRC / "components" / "WorkspaceTabBar.tsx")
    # 收起态：左侧第一位一个 panelLeft 展开按钮。
    assert "{onToggleSidebar && !sidebarOpen && (" in bar
    left = bar.split("{onToggleSidebar && !sidebarOpen && (", 1)[1]
    left_btn = left.split("</button>", 1)[0]
    assert "ws-tabbar__toggle" in left_btn
    assert 'Icon name="panelLeft"' in left_btn
    assert 't("rail.expand")' in left_btn
    # 展开态：右侧方形收起按钮；收起态不再渲染右侧第二个按钮。
    assert "{onToggleSidebar && sidebarOpen && (" in bar
    right = bar.split("{onToggleSidebar && sidebarOpen && (", 1)[1].split("</button>", 1)[0]
    assert 'Icon name="expand"' in right
    assert 't("rail.collapse")' in right
    assert 't("rail.expand")' not in right

def test_collapsed_state_no_longer_carries_banner_rules():
    # 1.15.0：顶部横幅（待确认 / 离线）已移除，收起态不再需要横幅避让规则。
    css = _read(SRC / "styles" / "23-collapsed.css")
    assert "approval-banner" not in css
    assert "offline-banner" not in css
    assert ":has(" not in css
