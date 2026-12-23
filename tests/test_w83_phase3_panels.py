"""W83 / Phase 3: 次级面板统一（能力/定时/记忆/代码/网关/设置/任务中心/轨迹）。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_panels_layer_is_imported_last_and_legacy_layers_stay_as_fallback():
    entry = _read(SRC / "styles.css")
    imp_screens = entry.index('@import "./styles/12-screens.css";')
    imp_panels = entry.index('@import "./styles/13-panels.css";')
    assert imp_panels > imp_screens
    css = _read(SRC / "styles" / "13-panels.css")
    assert "Phase 3" in css
    # Reduced motion is handled by the global guard in 05-views.css; this layer adds no !important.
    assert "!important" not in css
    for legacy in ("06-panels.css", "09-workbench.css", "10-paper.css"):
        assert (SRC / "styles" / legacy).is_file()


def test_shared_panel_chrome_and_controls_are_unified():
    css = _read(SRC / "styles" / "13-panels.css")
    assert "html[data-theme][data-theme] .view-host > .panel > .panel-head {" in css
    head = css.split("html[data-theme][data-theme] .view-host > .panel > .panel-head {", 1)[1].split("}", 1)[0]
    assert "min-height: 56px; height: 56px;" in head
    assert "background: var(--bg); border-bottom: 1px solid var(--border);" in head
    assert "font-size: 14px; font-weight: 600;" in css
    assert "html[data-theme][data-theme] .view-host .btn.primary," in css
    assert "background: var(--primary-btn); color: var(--primary-btn-text); border: 1px solid transparent;" in css
    assert "html[data-theme][data-theme] .view-host .btn.danger," in css
    assert "background: transparent; color: var(--error); border: 1px solid var(--border); box-shadow: none;" in css
    # 输入控件统一细线 + 钴蓝聚焦环
    assert "border-color: var(--accent); box-shadow: 0 0 0 3px var(--accent-ring);" in css


def test_capability_hub_uses_underline_tabs_and_neutral_cards():
    css = _read(SRC / "styles" / "13-panels.css")
    assert "html[data-theme][data-theme] .capability-hub__tabs {" in css
    assert "html[data-theme][data-theme] .capability-hub__tabs button.active::after {" in css
    assert "content: \"\"; position: absolute; left: 0; right: 0; bottom: -1px; height: 2px;" in css
    assert "html[data-theme][data-theme] .capability-card {" in css
    assert "transform: none; border-color: var(--border-strong); background: var(--bg); box-shadow: var(--shadow-sm);" in css
    assert "html[data-theme][data-theme] .capability-card__icon--blue," in css
    assert "background: var(--surface-2); color: var(--text-2);" in css
    assert "html[data-theme][data-theme] .hub-head-btn--primary { color: var(--primary-btn-text); background: var(--primary-btn);" in css
    assert "html[data-theme][data-theme] .capability-detail," in css
    assert "border-radius: var(--radius-xl);" in css


def test_automations_prevent_flex_squash_and_keep_disabled_cards_readable():
    css = _read(SRC / "styles" / "13-panels.css")
    # 滚动列容器里的统计条/卡片不能被压缩（3 条任务时 stats 被压成 2px 的回归）。
    assert "html[data-theme] .auto-panel .auto-body > * { flex: 0 0 auto; }" in css
    assert "html[data-theme][data-theme] .auto-card.off { opacity: 1; background: var(--surface-2); }" in css
    assert "html[data-theme][data-theme] .auto-modal-head h2 { font-size: 15px; font-weight: 600;" in css
    auto = _read(SRC / "components" / "AutomationsPanel.tsx")
    assert 'aria-label={t("auto.form.repeat")} value={sched}' in auto
    assert 'aria-label={t("auto.form.time")} value={timeVal}' in auto
    assert 'aria-label={t("auto.form.onceAt")} value={atIso}' in auto


def test_evolution_uses_neutral_stats_underline_tabs_and_text_actions():
    css = _read(SRC / "styles" / "13-panels.css")
    assert "html[data-theme][data-theme] .evo-stat.accent { border-color: var(--border); background: var(--bg); }" in css
    assert "html[data-theme][data-theme] .evo-tabs {" in css
    assert "html[data-theme][data-theme] .evo-tabs button.active::after {" in css
    assert "html[data-theme][data-theme] .evo-loop {" in css
    assert "display: inline-flex; align-self: flex-start;" in css
    # 记忆卡的操作是文字按钮（编辑/归档/删除），不能套 26px 图标按钮尺寸。
    action = css.split("html[data-theme][data-theme] .memory-card__action {", 1)[1].split("}", 1)[0]
    assert "width: auto;" in action and "white-space: nowrap;" in action
    assert "html[data-theme][data-theme] .memory-card__score { color: var(--text-3);" in css


def test_code_and_gateway_contrast_fixes():
    css = _read(SRC / "styles" / "13-panels.css")
    assert "html[data-theme][data-theme] .code-panel .wb-meta { opacity: 1; color: var(--text-3); }" in css
    output = css.split("html[data-theme][data-theme] .code-panel .code-output {", 1)[1].split("}", 1)[0]
    assert "background: #0f1115;" in output and "color: #e5e7eb;" in output
    assert "html[data-theme][data-theme] .gw-msg-item.replied { opacity: 1; background: var(--surface-2); }" in css
    out_bubble = css.split("html[data-theme][data-theme] .gw-chat-bubble.out {", 1)[1].split("}", 1)[0]
    assert "background: var(--accent); color: var(--primary-btn-text);" in out_bubble
    assert "html[data-theme][data-theme] .gw-panel .gw-head-pill {" in css
    assert "html[data-theme][data-theme] .gw-hero.hero-wecom .gw-hero-ic," in css


def test_settings_panel_and_task_center_trace_polish():
    css = _read(SRC / "styles" / "13-panels.css")
    assert "html[data-theme][data-theme] .settings-panel:not(.evo-panel) {" in css
    assert "width: min(640px, calc(100vw - 48px)); border-radius: var(--radius-xl);" in css
    assert "html[data-theme][data-theme] .settings-panel:not(.evo-panel) .settings-tabs button.active::after {" in css
    assert "html[data-theme][data-theme] .task-center h1 { margin: 4px 0 2px; font-size: 20px; font-weight: 600;" in css
    assert "html[data-theme][data-theme] .trace-panel h1 { margin: 4px 0 2px; font-size: 20px; font-weight: 600;" in css
    assert "html[data-theme][data-theme] .trace-panel__primary {" in css
    assert "background: var(--primary-btn); color: var(--primary-btn-text); font-size: 12.5px; font-weight: 550;" in css
    assert "html[data-theme][data-theme] .task-center__stats button.is-active {" in css
    assert "border-color: var(--accent-border); background: var(--surface-2);" in css

    settings = _read(SRC / "components" / "SettingsPanel.tsx")
    assert 'aria-label="Provider"' in settings
    assert 'aria-label={t("settings.model.label")}' in settings
