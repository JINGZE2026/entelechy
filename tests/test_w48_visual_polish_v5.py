"""W48: visual quality v5 (0.9.36) regression guards.

Covers the shell de-duplication, workbench toggle placement, drag-region
height, prompt wrapping and API response normalisation that fixed four
capability-panel crashes under partial payloads.
"""
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def test_windowbar_never_overlaps_inspector():
    app = _read(SRC / "App.tsx")
    chat = _read(SRC / "components" / "ChatPanel.tsx")
    css = _read(SRC / "styles" / "09-workbench.css")
    assert "windowbar__right" not in app
    assert 'className="chat__workspacebar"' not in chat
    assert 'className={`chat__panel-toggle' in chat
    assert "inspectorToggleLabel" in chat
    assert 'tr("app.workspace.open")' in app
    assert "windowbar__drag-region { height: 12px" in css


def test_sidebar_collapse_lives_in_brandline():
    sidebar = _read(SRC / "components" / "Sidebar.tsx")
    assert 'className="sidebar__collapse"' in sidebar
    assert 'tr("app.sidebar.collapse")' in sidebar
    assert "onToggleSidebar" in sidebar
    assert "_onToggleSidebar" not in sidebar


def test_prompt_cards_wrap_and_tabs_use_six_column_grid():
    css = _read(SRC / "styles" / "09-workbench.css")
    assert "-webkit-line-clamp: 2" in css
    assert "grid-template-columns: repeat(6, minmax(0, 1fr))" in css
    assert "outline: 2px solid transparent;" in css


def test_capability_view_api_responses_are_normalised():
    api = _read(SRC / "api.ts")
    assert "normalizeGatewayStatus" in api
    assert 'Array.isArray(raw?.automations) ? raw.automations : []' in api
    assert 'Array.isArray(raw?.sessions) ? raw.sessions : []' in api
    assert 'Array.isArray(raw?.episodes) ? raw.episodes : []' in api
    assert 'Array.isArray(raw?.tree) ? raw.tree : []' in api
    gateway = _read(SRC / "components" / "GatewayPanel.tsx")
    assert "status?.channels?.ilink" in gateway
