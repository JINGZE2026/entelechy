"""W92 / 1.15.0 对标真实豆包工作：细节对齐守卫。

覆盖：标签工作区隐藏聊天头 · 圆形回到最新按钮 · 默认不渲染调试指标 · 22 层最后加载且无
!important · 执行计划/质量自检默认折叠 · 用户气泡右对齐 · 耗时行可展开 · 标签栏描边 ·
墨色圆形麦克风 · 消息区隐藏滚动条 · 侧栏点击不残留焦点高亮。
"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_doubao_align_layer_is_last_and_important_free():
    entry = _read(SRC / "styles.css")
    imports = [line for line in entry.splitlines() if line.startswith("@import ")]
    # 25 层（能力中心）最后加载；24 内置浏览器紧随其后，23 收起侧栏、22 细节层在 21 层之后。
    assert imports[-4] == '@import "./styles/22-doubao-align.css";'
    assert imports[-3] == '@import "./styles/23-collapsed.css";'
    assert imports[-2] == '@import "./styles/24-browser.css";'
    assert imports[-1] == '@import "./styles/25-capability.css";'
    assert entry.index('@import "./styles/22-doubao-align.css";') > entry.index(
        '@import "./styles/21-preview-align.css";'
    )
    css = _read(SRC / "styles" / "22-doubao-align.css")
    assert "!important" not in css


def test_tab_workspace_hides_chat_header():
    css = _read(SRC / "styles" / "22-doubao-align.css")
    assert "html[data-theme][data-theme] .main.has-wstabs .chat__head { display: none; }" in css
    app = _read(SRC / "App.tsx")
    assert 'className={`main${wsOpen ? " has-wstabs" : ""}`}' in app


def test_scroll_button_is_round_icon_only_with_aria_label():
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    btn = chat.split('className="scrollbtn"', 1)[1].split("</button>", 1)[0]
    assert 'aria-label="回到最新"' in btn
    assert 'title="回到最新"' in btn
    assert '<Icon name="arrowDown"' in btn
    # 文本标签只留在 title / aria-label，不再作为可见文字渲染。
    assert "> 回到最新" not in btn and "回到最新</" not in btn
    css = _read(SRC / "styles" / "22-doubao-align.css")
    block = css.split("html[data-theme][data-theme] .scrollbtn {", 1)[1].split("}", 1)[0]
    assert "width: 36px" in block and "height: 36px" in block and "border-radius: 50%" in block
    assert "right: 26px" in block and "bottom: 16px" in block


def test_run_metrics_bar_is_no_longer_rendered_by_default():
    app = _read(SRC / "App.tsx")
    assert "<RunMetricsBar" not in app
    # 组件文件保留（w56/w80 仍读取其源码作为只读守卫）。
    bar = _read(SRC / "components" / "RunMetricsBar.tsx")
    assert 't("metrics.toggle")' in bar
    assert "useState(false)" in bar


def test_plan_and_quality_cards_default_collapsed():
    plan = _read(SRC / "components" / "PlanCard.tsx")
    quality = _read(SRC / "components" / "QualityCard.tsx")
    assert "useState(false)" in plan
    assert "useState(false)" in quality
    assert "useState(true)" not in quality
    for src in (plan, quality):
        assert "aria-expanded={open}" in src
    css = _read(SRC / "styles" / "22-doubao-align.css")
    # 折叠态为单行安静行：标题与 meta 同行、去卡片边框。
    assert "html[data-theme][data-theme] .plan-card,\nhtml[data-theme][data-theme] .quality-card {" in css
    assert "flex-direction: row; align-items: baseline;" in css


def test_user_bubble_right_aligned_and_quiet():
    css = _read(SRC / "styles" / "22-doubao-align.css")
    user = css.split("html[data-theme][data-theme] .msg--user {", 1)[1].split("}", 1)[0]
    assert "justify-content: flex-end" in user
    bubble = css.split("html[data-theme][data-theme] .msg--user .bubble {", 1)[1].split("}", 1)[0]
    assert "border-radius: 14px" in bubble
    assert "background: var(--pv-bubble)" in bubble
    assert "font-size: 15px" in bubble
    # 21 层仍保留 .msg--user .bubble 基础定义（w82 断言 12 层的同名规则不受影响）。
    assert "html[data-theme][data-theme] .msg--user .bubble {" in _read(
        SRC / "styles" / "12-screens.css"
    )


def test_elapsed_row_is_an_expandable_button_with_i18n_detail():
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    block = chat.split('className="msg__elapsed"', 1)[1].split("</div>", 1)[0]
    assert 'className="msg__elapsed-btn"' in block
    assert "aria-expanded={elapsedOpen}" in block
    assert 'tf("chat.elapsed"' in block
    assert 'name={elapsedOpen ? "chevronDown" : "chevronRight"}' in block
    assert 'tf("chat.elapsedDetail"' in block
    assert "turn.steps.filter((s) => s.kind === \"action\").length" in chat
    assert "turn.phaseHistory?.length" in chat
    strings = _read(SRC / "i18n" / "strings.ts")
    assert '"chat.elapsedDetail": "工具调用 {tools} 次 · 阶段 {phases} 个"' in strings
    assert '"chat.elapsedDetail": "Tool calls {tools} · Phases {phases}"' in strings


def test_tabbar_active_border_mic_scrollbar_and_sidebar_focus():
    css = _read(SRC / "styles" / "22-doubao-align.css")
    active = css.split("html[data-theme][data-theme] .ws-tab.is-active {", 1)[1].split("}", 1)[0]
    assert "border: 1px solid var(--border)" in active
    assert "background: var(--pv-card)" in active
    # 非激活标签默认不显示关闭 ×，仅悬停/聚焦/激活时可见。
    assert "html[data-theme][data-theme] .ws-tab__close { opacity: 0; pointer-events: none; }" in css
    assert "html[data-theme][data-theme] .ws-tab.is-active .ws-tab__close" in css
    assert "html[data-theme][data-theme] .ws-tab:hover .ws-tab__close" in css
    mic = css.split("html[data-theme][data-theme] .composer__mic {", 1)[1].split("}", 1)[0]
    assert "width: 34px" in mic and "border-radius: 50%" in mic
    assert "background: var(--pv-mic-bg)" in mic
    assert "color: var(--pv-mic-text)" in mic
    # 明暗主题下麦克风都是深色实心圆 + 浅色图标。
    assert '--pv-mic-bg: #111827;' in css and '--pv-mic-text: #ffffff;' in css
    assert '--pv-mic-bg: #2c323d;' in css and '--pv-mic-text: #f3f4f6;' in css
    assert "html[data-theme][data-theme] .messages::-webkit-scrollbar { width: 0; height: 0; display: none; }" in css
    assert "scrollbar-width: none;" in css
    assert "html[data-theme][data-theme] .sidebar__nav-btn:focus:not(:focus-visible)" in css
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert 'className={`sidebar__nav-btn${view === "gateway" ? " is-active" : ""}`}' in sidebar
