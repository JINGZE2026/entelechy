"""W19 frontend P1/P2 remainder: SSE parser, keyboard controls, narrow drawer, long-list perf."""
from __future__ import annotations

from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIENT = ROOT / "client"
SRC = CLIENT / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestSseParser:
    def test_api_uses_incremental_parser(self):
        sse = _read(SRC / "lib" / "sse.ts")
        assert "export class SseParser" in sse
        assert "this.dataLines.join" in sse
        api = _read(SRC / "api.ts")
        assert 'from "./lib/sse"' in api
        assert "new SseParser()" in api
        assert 'indexOf("\\n\\n")' not in api
        assert (SRC / "lib" / "sse.test.ts").is_file()


class TestKeyboardAndControls:
    def test_sidebar_rows_are_buttons(self):
        sidebar = _read(SRC / "components" / "Sidebar.tsx")
        assert 'className="session__open"' in sidebar
        assert 'className="proj__select"' in sidebar
        assert 'aria-expanded={!isCollapsed}' in sidebar
        assert 'aria-label={tf("sidebar.session.deleteAria"' in sidebar
        strings = _read(SRC / "i18n" / "strings.ts")
        assert '"sidebar.session.deleteAria": "删除会话 {title}"' in strings

    def test_capability_cards_handle_keyboard(self):
        skills = _read(SRC / "components" / "SkillsPanel.tsx")
        # v1.8.0: cards are real <button> hits (no role="button" wrappers around
        # nested action buttons), so Enter/Space work natively and axe's
        # nested-interactive violation is gone.
        assert 'className="capability-card__hit"' in skills
        assert 'role="button"' not in skills
        assert 'tabIndex={0}' not in skills

    def test_dead_windowbar_nav_removed_and_markdown_alt(self):
        app = _read(SRC / "App.tsx")
        assert 'title="后退"' not in app and 'title="前进"' not in app
        md = _read(SRC / "lib" / "markdown.tsx")
        assert 'alt={alt || "图片"}' in md


class TestResponsiveAndPerf:
    def test_narrow_sidebar_drawer(self):
        app = _read(SRC / "App.tsx")
        assert 'window.matchMedia("(max-width: 860px)")' in app
        assert "closeSidebarOnNarrow" in app
        assert 'className="sidebar-scrim"' in app
        css = _read(SRC / "styles" / "08-a11y.css")
        assert ".sidebar-scrim" in css
        assert ".workspace:not(.sidebar-collapsed) > .sidebar" in css
        assert "position: fixed" in css

    def test_long_conversation_content_visibility(self):
        css = _read(SRC / "styles" / "08-a11y.css")
        assert "content-visibility: auto" in css
        assert "contain-intrinsic-size" in css
        assert ".messages__inner > .msg" in css
