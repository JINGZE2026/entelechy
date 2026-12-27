"""W91 / Phase 5 预览图对齐（三屏）：首页隐藏顶栏 · 侧栏账户行/更多 · 审批文案 · 21 层收口。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_preview_align_layer_is_last_and_important_free():
    entry = _read(SRC / "styles.css")
    imports = [line for line in entry.splitlines() if line.startswith("@import ")]
    # 25 层（能力中心）最后加载；24 内置浏览器 / 23 收起侧栏 / 22 细节 / 21 预览层依次在前，仍是完整收口。
    assert imports[-5] == '@import "./styles/21-preview-align.css";'
    assert imports[-4] == '@import "./styles/22-doubao-align.css";'
    assert imports[-3] == '@import "./styles/23-collapsed.css";'
    assert imports[-2] == '@import "./styles/24-browser.css";'
    assert imports[-1] == '@import "./styles/25-capability.css";'
    assert entry.index('@import "./styles/21-preview-align.css";') > entry.index('@import "./styles/20-welcome.css";')
    css = _read(SRC / "styles" / "21-preview-align.css")
    assert "!important" not in css
    assert "html[data-theme][data-theme] .chat--home .chat__head { display: none; }" in css
    # 预览关键收口：侧栏 252、任务线框 680、平面审批带与墨色胶囊
    assert "width: 252px" in css
    assert "max-width: 680px" in css
    assert ".approval-inline__actions .chip.chip--primary" in css
    assert "border-bottom: 1px dashed var(--pv-line-2);" in css
    # macOS 红绿灯避让：侧栏/图标栏顶部留白，收起态隐藏与红绿灯重叠的浮动 windowbar 按钮
    doubao = _read(SRC / "styles" / "22-doubao-align.css")
    assert "html[data-theme][data-theme] .sidebar { padding-top: 48px; }" in doubao
    assert "html[data-theme][data-theme] .rail { padding-top: 48px; }" in doubao
    assert "html[data-theme][data-theme] .windowbar { display: none; }" in doubao


def test_sidebar_matches_preview_structure():
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    # 品牌行：搜索（点开才显示输入框）+ 收起侧栏；主题与设置移出品牌行
    brand = sidebar.split('className="sidebar__brand-actions"', 1)[1].split("</div>", 1)[0]
    assert "sidebar__brand-btn" in brand and 'className="sidebar__collapse"' in brand
    assert "onToggleTheme" not in brand and 'tr("sidebar.settings")' not in brand
    assert "{searchOpen && (" in sidebar
    # 1.23.0 一级导航：新建任务 / 定时任务 / 能力中心；更多里收着记忆中心与消息网关（工作台与轨迹检查已移除）
    for token in (
        'tr("sidebar.newTask")',
        'Icon name="pen"',
        'onView("automations")',
        'tr("sidebar.nav2.capabilities")',
        'Icon name="grid"',
        'tr("sidebar.more.toggle")',
    ):
        assert token in sidebar, token
    # 1.15.0：资料库 / 文件浏览 / 代码工作台入口已移除
    for gone in (
        'tr("sidebar.nav.library")',
        'tr("sidebar.nav.files")',
        'tr("sidebar.nav.code")',
        'tr("sidebar.nav.tasks")',
        'tr("sidebar.more.trace")',
        'onView("tasks")',
        'onView("trace")',
    ):
        assert gone not in sidebar, gone
    # 主行右侧不再挂 ⌘N 徽标（用户要求删除）
    assert "<kbd>⌘N</kbd>" not in sidebar
    more = sidebar.split('role="group" aria-label={tr("sidebar.more.toggle")}', 1)[1].split("</div>", 1)[0]
    assert 'tr("sidebar.nav.evolution")' in more and 'tr("sidebar.nav2.library")' in more
    assert 'tr("sidebar.nav.gateway")' in more and 'tr("sidebar.more.trace")' not in more
    assert "记忆中心" in _read(SRC / "i18n" / "strings.ts")
    # 底部账户行：登录 / 注册 + 本地模式 + 设置齿轮
    footer = sidebar.split('className="sidebar__foot"', 1)[1]
    assert 'className="sidebar__account"' in footer
    assert 'tr("sidebar.account.signIn")' in footer and 'tr("sidebar.account.local")' in footer
    assert 'className="sidebar__account-settings"' in footer
    assert 'onClick={onSettings}' in footer
    # 会话行：待确认显示盾牌；最近不带计数
    assert 'className="session__shield"' in sidebar
    assert '<span>{tr("sidebar.history.recent")}</span>' in sidebar


def test_chat_header_and_composer_match_preview():
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    # 展开态顶栏左侧不再放收起侧栏 / 新任务按钮；收起态仅渲染唯一的「展开侧栏」入口
    assert "onNewTask?: () => void;" not in chat
    assert "onToggleSidebar?: () => void;" in chat
    assert "{sidebarCollapsed && onToggleSidebar && (" in chat
    assert 'className="chat__head-left"' in chat
    head = chat.split('className="chat__head"', 1)[1].split('className="messages"', 1)[0]
    assert 't("rail.expand")' in head
    assert 'className="chat__head-center"' in head
    assert 'title={`${projectLabel(project)} / ${sessionTitleText}`}' in head
    assert 't("chat.aiDisclaimer")' in head
    assert 'role="menuitemradio"' in head and 't("chat.mode.task")' in head and 't("chat.mode.chat")' in head
    # 旧的可见 任务/聊天 分段控件已从顶栏移除
    assert 'className="seg"' not in head
    # Composer：工具行左边 + 项目/权限/更多，右边 麦克风/模型/发送
    toolbar = chat.split('className="composer__toolbar"', 1)[1]
    row = chat.split('className="composer__row"', 1)[1].split("</div>", 1)[0]
    assert "<textarea" in row and "composer__attach" not in row and "composer__send" not in row
    assert toolbar.index('className="composer__attach"') < toolbar.index("composer__toolbar-spacer")
    right = toolbar.split('className="composer__toolbar-spacer"', 1)[1]
    assert right.index("composer__mic") < right.index("composer__chip--model") < right.index('className="composer__send"')
    # App 不再给顶栏传重复按钮
    app = _read(SRC / "App.tsx")
    assert "onNewTask={() => { newSession(); }}" not in app


def test_workspace_tabbar_uses_preview_actions_and_icons():
    bar = _read(SRC / "components" / "WorkspaceTabBar.tsx")
    assert 'Icon name="listLines"' in bar
    # 展开态右侧方形收起按钮；收起态改为左侧第一位唯一的 panelLeft 展开按钮（见 w93）
    assert 'Icon name="expand"' in bar
    assert 't("rail.collapse")' in bar
    assert 't("rail.expand")' in bar
    app = _read(SRC / "App.tsx")
    assert "sidebarOpen={sidebarOpen}" in app
    assert 'useWorkspaceTabs({ title: originTitle, icon: "pen" })' in app
    icons = _read(SRC / "lib" / "icons.tsx")
    for name in ("pen:", "book:", "expand:", "listLines:"):
        assert name in icons, name


def test_i18n_copy_for_preview_exists_in_both_locales():
    strings = _read(SRC / "i18n" / "strings.ts")
    for line in (
        '"sidebar.newTask": "新建任务"',
        '"sidebar.nav.tasks": "工作台"',
        '"sidebar.nav2.capabilities": "能力中心"',
        '"sidebar.history.recent": "最近"',
        '"sidebar.account.signIn": "登录 / 注册"',
        '"sidebar.account.local": "本地模式 · 隐私优先"',
        '"chat.aiDisclaimer": "AI 生成可能有误 请核实"',
        '"act.approval.details": "查看大纲与参数"',
        '"sidebar.newTask": "New task"',
        '"sidebar.nav.tasks": "Workbench"',
        '"sidebar.nav2.capabilities": "Capabilities"',
        '"sidebar.history.recent": "Recent"',
        '"sidebar.account.signIn": "Sign in / Sign up"',
        '"sidebar.account.local": "Local mode · Private by default"',
        '"chat.aiDisclaimer": "AI may make mistakes — please verify"',
        '"act.approval.details": "View outline & parameters"',
    ):
        assert line in strings, line
