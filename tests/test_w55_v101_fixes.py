"""W55: v1.0.1 release fixes regression guards.

1. release.sh always builds the frontend before freezing the sidecar and
   verifies the bundled client carries TARGET_VERSION (0.9.50/1.0.0 shipped
   a stale 0.9.50 frontend inside the 1.0.0 app).
2. Palette / search inputs suppress the square field outline inside their
   rounded focus-within shells.
3. Dark theme uses the ivory wordmark variant so the brand stays legible.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"
PUBLIC = ROOT / "client" / "public"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_release_builds_frontend_before_freezing_sidecar():
    sh = _read(ROOT / "scripts" / "release.sh")
    build_step = sh.index('step "Frontend production build"')
    sidecar_step = sh.index('step "Build frozen backend sidecar"')
    assert build_step < sidecar_step
    assert 'grep -q "\\"$TARGET_VERSION\\"" "$bundled_bundle"' in sh


def test_search_inputs_suppress_square_field_outline():
    css = _read(SRC / "styles" / "10-paper.css")
    for sel in (".search input", ".palette__search input", ".capability-hub__search input", ".task-center__search input"):
        assert f"html[data-theme][data-theme] {sel}" in css
    assert "outline: 2px solid transparent;" in css
    assert "outline: none" not in css


def test_dark_theme_uses_ivory_wordmark_variant():
    dark_png = PUBLIC / "logo-lockup-mark-dark.png"
    assert dark_png.is_file() and dark_png.stat().st_size > 10_000
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert 'src="/logo-lockup-mark-dark.png"' in sidebar
    assert "sidebar__brand-mark--dark" in sidebar
    css = _read(SRC / "styles" / "10-paper.css")
    assert 'html:not([data-theme="light"]) .sidebar__brand-lockup .sidebar__brand-mark--dark { display: block; }' in css
