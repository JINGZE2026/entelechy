"""W84 / Phase 4: 收口层（浮层/动效/全局细节）与旧暖色规则退役。"""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_polish_layer_is_imported_last_and_keeps_important_budget():
    entry = _read(SRC / "styles.css")
    imp_panels = entry.index('@import "./styles/13-panels.css";')
    imp_polish = entry.index('@import "./styles/14-polish.css";')
    assert imp_polish > imp_panels
    css = _read(SRC / "styles" / "14-polish.css")
    assert "Phase 4" in css
    assert "!important" not in css
    # 说明注释明确旧层定位
    assert "01–10 为历史层" in entry


def test_palette_selected_state_is_neutral_and_readable():
    css = _read(SRC / "styles" / "14-polish.css")
    assert "html[data-theme][data-theme] .palette__item.sel { background: var(--surface-2); border-color: var(--border); }" in css
    sel_desc = css.split("html[data-theme][data-theme] .palette__item .pi-desc,", 1)[1].split("}", 1)[0]
    assert "color: var(--text-2);" in sel_desc
    # 弹层与浮层动效统一 popIn / overlayFade
    assert "@keyframes popIn" in css
    assert "@keyframes overlayFade" in css
    assert "animation: popIn 160ms var(--ease) both;" in css


def test_confirm_dialog_and_toast_are_unified():
    css = _read(SRC / "styles" / "14-polish.css")
    assert "html[data-theme][data-theme] .confirm-dialog {" in css
    assert "width: min(400px, calc(100vw - 40px)); padding: 20px;" in css
    assert "border: 1px solid var(--border); border-radius: var(--radius-xl);" in css
    assert "html[data-theme][data-theme] .confirm-dialog__foot .btn.danger {" in css
    assert "background: color-mix(in srgb, var(--error) 9%, transparent);" in css
    assert "html[data-theme][data-theme] .toast {" in css
    assert "border: 1px solid var(--border); border-radius: var(--radius-lg);" in css


def test_splash_scrollbar_selection_and_live_dot_polished():
    css = _read(SRC / "styles" / "14-polish.css")
    assert "html[data-theme][data-theme] .splash-title { font-size: 22px; font-weight: 600;" in css
    assert "html[data-theme][data-theme] ::-webkit-scrollbar { width: 10px; height: 10px; }" in css
    assert "html[data-theme][data-theme] ::selection { background: var(--accent-soft-2); color: var(--text); }" in css
    assert "html[data-theme][data-theme] .msg__live-dot { background: var(--accent); box-shadow: none;" in css


def test_warm_paper_dead_rules_retired_from_legacy_layers():
    paper = _read(SRC / "styles" / "10-paper.css")
    assert "rgba(201, 165, 92, 0.24)" not in paper
    assert "#a67c3d" not in paper
    # 新的强调色写入 legacy 规则，保证深色主题同样取到钴蓝/亮蓝
    assert "background: var(--accent);\n  animation: ledPulse 1.8s ease-in-out infinite;" in paper

    views = _read(SRC / "styles" / "05-views.css")
    assert "#f4f1ea" not in views
    assert "#faf7f0" not in views
    assert "环境光晕已由 Pure White Precision 关闭" in views
