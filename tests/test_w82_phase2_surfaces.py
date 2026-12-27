"""W82 / Phase 2: 高频界面重塑（侧栏、顶栏、首页、消息、执行流/审批、Composer、工作台）。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_screens_layer_is_imported_last():
    entry = _read(SRC / "styles.css")
    imp_precision = entry.index('@import "./styles/11-precision.css";')
    imp_screens = entry.index('@import "./styles/12-screens.css";')
    assert imp_screens > imp_precision
    css = _read(SRC / "styles" / "12-screens.css")
    assert "Phase 2" in css
    assert "@media (prefers-reduced-motion: reduce)" in css
    # Legacy layers stay in place; Phase 2 only layers on top.
    for legacy in ("01-tokens.css", "10-paper.css"):
        assert (SRC / "styles" / legacy).is_file()


def test_sidebar_has_compact_brand_actions_and_clean_footer():
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    brand = sidebar.split('className="sidebar__brand-actions"', 1)[1].split("</div>", 1)[0]
    assert 'className="sidebar__collapse"' in brand
    assert "sidebar__brand-btn" in brand
    # 预览：品牌行只保留搜索与收起侧栏，主题与设置移出品牌行
    assert "onToggleTheme" not in brand and 'tr("sidebar.settings")' not in brand
    assert "sidebar__foot-status" not in sidebar
    footer = sidebar.split('className="sidebar__foot"', 1)[1].split("</div>", 1)[0]
    assert 'className="sidebar__account"' in footer
    assert 'tr("sidebar.account.signIn")' in footer
    assert 'tr("sidebar.account.local")' in footer

    css = _read(SRC / "styles" / "12-screens.css")
    # New-task CTA is a quiet outlined card, not a dark slab.
    assert "html[data-theme][data-theme] .sidebar__nav-btn--primary," in css
    assert "background: var(--bg); color: var(--text); border: 1px solid var(--border);" in css
    assert "html[data-theme] .sidebar__brand-lockup { width: 108px; height: 28px; }" in css
    assert "html[data-theme] .sidebar__brand-btn,\nhtml[data-theme] .sidebar__collapse {" in css
    assert "html[data-theme] .side-empty {" in css
    assert "border: 0; border-radius: var(--radius-lg); background: var(--surface-2);" in css


def test_hero_restores_prompt_cards_in_two_columns():
    css = _read(SRC / "styles" / "12-screens.css")
    assert "html[data-theme][data-theme] .prompts {" in css
    assert "grid-template-columns: repeat(2, minmax(0, 1fr));" in css
    assert "max-width: 640px;" in css
    assert "html[data-theme][data-theme] .prompt__ic {" in css
    assert "html[data-theme][data-theme] .prompt__desc {\n  display: block;" in css
    assert "html[data-theme][data-theme] .prompt__ex { display: none; }" in css
    assert "html[data-theme][data-theme] .prompts { grid-template-columns: 1fr; }" in css


def test_messages_and_composer_use_measure_and_quiet_surfaces():
    css = _read(SRC / "styles" / "12-screens.css")
    assert "html[data-theme] .messages__inner { max-width: var(--measure);" in css
    assert "html[data-theme][data-theme] .msg--user .bubble {" in css
    bubble = css.split("html[data-theme][data-theme] .msg--user .bubble {", 1)[1].split("}", 1)[0]
    assert "background: var(--surface-2); color: var(--text);" in bubble
    assert "border: 0; box-shadow: none;" in bubble
    assert "html[data-theme] .msg--assistant .answer," in css
    assert "html[data-theme] .msg--assistant .md { font-size: 15px; line-height: 1.75;" in css
    assert "html[data-theme][data-theme] .composer__box { max-width: var(--measure); }" in css
    assert "width: 32px; height: 32px; margin-bottom: 0; border-radius: 50%;" in css
    assert "html[data-theme] .composer__model-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--success);" in css


def test_activity_and_approval_are_quiet_rows_with_soft_detail():
    css = _read(SRC / "styles" / "12-screens.css")
    assert "html[data-theme] .act-group__head {" in css
    assert "font-size: 13px; font-weight: 600; color: var(--text-2);" in css
    assert "html[data-theme] .act-rows { margin: 1px 0 6px 11px; padding-left: 11px; border-left: 1px solid var(--border); }" in css
    assert "html[data-theme] .act-row__main {" in css
    assert "font-size: 13.5px; line-height: 1.45; color: var(--text-2);" in css
    assert "html[data-theme] .act-detail {" in css
    assert "border: 1px solid var(--border); background: var(--surface-2);" in css
    assert "html[data-theme] .approval-inline { padding: 13px 14px; border-radius: var(--radius-lg); gap: 8px; }" in css
    assert "html[data-theme] .approval-inline__actions .chip:last-child {" in css
    assert "border-color: transparent; background: transparent; color: var(--text-2);" in css

    # Row toggle accessible name must contain the exact visible text (label + meta, no inserted space),
    # otherwise axe reports label-content-name-mismatch.
    stream = _read(SRC / "components" / "ActivityStream.tsx")
    row_btn = stream.split('className="act-row__main"', 1)[1].split("</button>", 1)[0]
    assert 'aria-label={tf("act.row.expandAria", { label: `${row.label}${row.meta || ""}` })}' in row_btn
    assert "aria-expanded={open}" in row_btn
    assert "{inner}" in row_btn


def test_workbench_tabs_become_underline_text_tabs_and_cards():
    css = _read(SRC / "styles" / "12-screens.css")
    assert "html[data-theme] .inspector__eyebrow { display: none; }" in css
    assert "html[data-theme] .tabs {" in css
    assert "background: transparent; border: 0; border-bottom: 1px solid var(--border); border-radius: 0;" in css
    assert "html[data-theme] .tab svg { display: none; }" in css
    assert "html[data-theme] .tab.active::after {" in css
    assert "height: 2px; border-radius: 2px; background: var(--accent);" in css
    assert "html[data-theme] .monitor-summary {" in css
    assert "border: 0; background: var(--surface-2); box-shadow: none;" in css
    assert "html[data-theme] .insp-section {" in css or "html[data-theme] .insp-fold {" in css
