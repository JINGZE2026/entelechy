"""W81 / Phase 1: Pure White Precision 设计底座（tokens、随包字体、primitives、居中 Logo）。"""
from __future__ import annotations

import struct
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"
PUBLIC = ROOT / "client" / "public"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _png_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()[:24]
    assert data[:8] == b"\x89PNG\r\n\x1a\n", path
    width, height = struct.unpack(">II", data[16:24])
    return width, height


def test_precision_layer_is_imported_last_and_defines_tokens():
    css = _read(SRC / "styles" / "11-precision.css")
    entry = _read(SRC / "styles.css")
    imp_paper = entry.index('@import "./styles/10-paper.css";')
    imp_precision = entry.index('@import "./styles/11-precision.css";')
    assert imp_precision > imp_paper

    light = css.split('html[data-theme="dark"]', 1)[0]
    assert "--bg: #ffffff;" in light
    assert "--surface-2: #f7f8fa;" in light
    assert "--border: #e9ebef;" in light
    assert "--text: #111827;" in light
    assert "--accent: #2563eb;" in light
    assert "--primary-btn: #111827;" in light
    assert "--primary-btn-muted: #a8a29a;" in light

    dark = css.split('html[data-theme="dark"]', 1)[1]
    assert "--bg: #0f1115;" in dark
    assert "--surface-2: #1b1f26;" in dark
    assert "--accent: #7aa2ff;" in dark
    assert "--primary-btn: #f3f4f6;" in dark
    assert "--primary-btn-muted: #4b5563;" in dark
    # Warm-paper palette must not survive in the authoritative layer.
    for legacy in ("#17140f", "#e3d2ae", "#1e1a14", "#fb#f7"):
        assert legacy not in css


def test_fonts_are_bundled_and_preloaded():
    css = _read(SRC / "styles" / "11-precision.css")
    assert 'font-family: "Inter";' in css
    assert 'font-family: "JetBrains Mono";' in css
    assert 'url("/fonts/inter-latin-wght-normal.woff2")' in css
    assert 'url("/fonts/jetbrains-mono-latin-wght-normal.woff2")' in css
    assert '"Inter"' in css.split("--font-sans:", 1)[1][:160]
    assert '"JetBrains Mono"' in css.split("--font-mono:", 1)[1][:160]

    for name in ("inter-latin-wght-normal.woff2", "jetbrains-mono-latin-wght-normal.woff2"):
        font = PUBLIC / "fonts" / name
        assert font.is_file(), name
        assert font.stat().st_size > 10_000, name
        assert font.read_bytes()[:4] == b"wOF2", name

    html = _read(ROOT / "client" / "index.html")
    assert 'href="/fonts/inter-latin-wght-normal.woff2"' in html
    assert 'href="/fonts/jetbrains-mono-latin-wght-normal.woff2"' in html
    assert 'rel="preload"' in html


def test_primitive_layer_maps_existing_component_classes():
    css = _read(SRC / "styles" / "11-precision.css")
    for sel in (
        "html[data-theme] .btn",
        "html[data-theme] .btn.primary",
        "html[data-theme] .btn.danger",
        "html[data-theme] .iconbtn",
        "html[data-theme] .chip",
        "html[data-theme] .seg",
        "html[data-theme] .kbd",
        "html[data-theme] .menu",
        "html[data-theme][data-theme] .composer__inner",
        "html[data-theme] .approval-inline",
    ):
        assert sel in css, sel
    for radius in ("--radius-sm: 8px;", "--radius-md: 10px;", "--radius-lg: 12px;",
                   "--radius-xl: 16px;", "--radius-2xl: 20px;"):
        assert radius in css


def test_precision_layer_removes_warm_paper_chrome():
    css = _read(SRC / "styles" / "11-precision.css")
    # Brand gold stays a token for the logo only; no component rule consumes it.
    assert "var(--gold)" not in css
    assert "html[data-theme][data-theme] .hero .hero__title" in css
    assert "font-family: var(--font-sans);" in css
    assert "html[data-theme][data-theme] .hero__title em { color: var(--text-3); }" in css
    assert "border-left: 3px solid var(--accent);" in css
    assert ".approval-inline--approved { border-color: var(--border); border-left-color: var(--success);" in css


def test_centered_logo_lockups_ship_with_the_app():
    light = PUBLIC / "logo-lockup-mark.png"
    dark = PUBLIC / "logo-lockup-mark-dark.png"
    assert light.is_file() and dark.is_file()
    assert light.stat().st_size > 10_000 and dark.stat().st_size > 10_000
    assert _png_size(light) == (1285, 330)
    assert _png_size(dark) == (1285, 330)
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert 'src="/logo-lockup-mark.png"' in sidebar
    assert 'src="/logo-lockup-mark-dark.png"' in sidebar
