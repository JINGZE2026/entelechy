"""W16 frontend P0 hardening: ErrorBoundary, API timeout/retry, a11y, CSP."""
from __future__ import annotations

import json
import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIENT = ROOT / "client"
SRC = CLIENT / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _all_css() -> str:
    parts = [_read(SRC / "styles.css")]
    styles_dir = SRC / "styles"
    if styles_dir.is_dir():
        for path in sorted(styles_dir.glob("*.css")):
            parts.append(_read(path))
    return "\n".join(parts)


def _contrast(fg: str, bg: str) -> float:
    def lum(hex_color: str) -> float:
        h = hex_color.lstrip("#")
        r, g, b = [int(h[i:i + 2], 16) / 255 for i in (0, 2, 4)]
        f = lambda c: c / 12.92 if c <= 0.03928 else ((c + 0.055) / 1.055) ** 2.4
        return 0.2126 * f(r) + 0.7152 * f(g) + 0.0722 * f(b)

    la, lb = lum(fg), lum(bg)
    hi, lo = max(la, lb), min(la, lb)
    return (hi + 0.05) / (lo + 0.05)


def _iter_button_tags(source: str):
    """Yield opening <button ...> tag text, respecting JSX braces and quotes."""
    i = 0
    n = len(source)
    while True:
        idx = source.find("<button", i)
        if idx == -1:
            return
        after = idx + len("<button")
        if after >= n or source[after] not in " \t\r\n>":
            i = after
            continue
        j = after
        depth = 0
        quote = None
        while j < n:
            ch = source[j]
            if quote:
                if ch == "\\":
                    j += 2
                    continue
                if ch == quote:
                    quote = None
            else:
                if ch in "\"'`":
                    quote = ch
                elif ch == "{":
                    depth += 1
                elif ch == "}":
                    depth -= 1
                elif ch == ">" and depth == 0:
                    break
            j += 1
        yield source[idx:j + 1]
        i = j + 1


class TestCsp:
    def test_tauri_conf_declares_least_privilege_csp(self):
        conf = json.loads(_read(CLIENT / "src-tauri" / "tauri.conf.json"))
        csp = conf["app"]["security"]["csp"]
        for directive in [
            "default-src 'self'",
            "script-src 'self'",
            "object-src 'none'",
            "base-uri 'self'",
            "style-src 'self' 'unsafe-inline'",
            "ipc:",
            "http://ipc.localhost",
            "http://127.0.0.1:*",
            "http://localhost:*",
            "https://api.github.com",
        ]:
            assert directive in csp, directive
        assert "unsafe-eval" not in csp
        assert "script-src 'self' 'unsafe-inline'" not in csp


class TestErrorBoundary:
    def test_boundary_component_and_wrapper(self):
        comp = _read(SRC / "components" / "ErrorBoundary.tsx")
        main = _read(SRC / "main.tsx")
        assert "getDerivedStateFromError" in comp
        assert "componentDidCatch" in comp
        strings = _read(SRC / "i18n" / "strings.ts")
        assert 't("error.reload")' in comp and 't("error.retry")' in comp
        assert "重新加载" in strings and "重试渲染" in strings
        assert "ErrorBoundary" in main and "<ErrorBoundary>" in main
        assert "<App />" in main.split("<ErrorBoundary>", 1)[1]


class TestApiResilience:
    def test_get_timeout_retry_and_post_no_retry(self):
        api = _read(SRC / "api.ts")
        assert "class ApiError" in api
        assert "GET_TIMEOUT_MS = 15_000" in api
        assert "POST_TIMEOUT_MS = 30_000" in api
        assert "STREAM_CONNECT_TIMEOUT_MS = 30_000" in api
        assert "GET_RETRIES = 2" in api
        assert "attempt <= GET_RETRIES" in api
        assert "isTransientStatus" in api
        post_block = api.split("async function postJSON", 1)[1].split("export const getHealth", 1)[0]
        assert "GET_RETRIES" not in post_block
        assert "delay(" not in post_block


class TestA11yContrast:
    def test_effective_text_tokens_meet_wcag_aa(self):
        css = _all_css()
        # Last token definitions in the cascade (light block then dark block).
        light_3 = css.rfind("--text-3: #5f6775;")
        light_4 = css.rfind("--text-4: #5e6674;")
        dark_3 = css.rfind("--text-3: #b0b7c4;")
        dark_4 = css.rfind("--text-4: #a9b1c0;")
        assert min(light_3, light_4, dark_3, dark_4) > 0
        for fg in ("#5f6775", "#5e6674"):
            for bg in ("#ffffff", "#f7f8fb", "#eff2f7", "#e4e9f2"):
                assert _contrast(fg, bg) >= 4.5, (fg, bg)
        for fg in ("#b0b7c4", "#a9b1c0"):
            for bg in ("#111318", "#16181e", "#1c1f27", "#2a2f3a"):
                assert _contrast(fg, bg) >= 4.5, (fg, bg)


class TestKeyboardAndDialogs:
    def test_every_button_declares_type(self):
        offenders = []
        files = list(SRC.rglob("*.tsx"))
        for path in files:
            for tag in _iter_button_tags(_read(path)):
                if not re.search(r"\btype\s*=", tag):
                    offenders.append((str(path.relative_to(ROOT)), tag[:80]))
        assert offenders == []

    def test_card_headers_and_tabs_are_native_controls(self):
        for name in ("ToolCallCard", "CodeToolCard", "BrowserToolCard", "MediaToolCard", "DocumentToolCard"):
            src = _read(SRC / "components" / f"{name}.tsx")
            assert 'className="tool__head" aria-expanded={open}' in src, name
        chat = _read(SRC / "components" / "ChatPanel.tsx")
        activity = _read(SRC / "components" / "ActivityStream.tsx")
        assert "<ActivityStream" in chat
        assert 'className="act-group__head"' in activity and "aria-expanded={open}" in activity
        assert 'className="act-row__main"' in activity and "aria-expanded={open}" in activity
        bg = _read(SRC / "components" / "BackgroundTaskCard.tsx")
        assert 'className="bg-task__toggle"' in bg and "aria-expanded={expanded}" in bg
        status = _read(SRC / "components" / "StatusPanel.tsx")
        assert 'role="tablist"' in status and 'role="tab"' in status and "aria-selected" in status
        palette = _read(SRC / "components" / "CommandPalette.tsx")
        assert 'role="option"' in palette and "<button" in palette

    def test_dialogs_have_modal_semantics_and_focus_trap(self):
        focus = _read(SRC / "lib" / "focus.ts")
        assert "export function useFocusTrap" in focus
        assert "previous.focus" in focus
        for rel in [
            "components/SettingsPanel.tsx",
            "components/CommandPalette.tsx",
            "components/ArtifactPreview.tsx",
            "components/EvolutionPanel.tsx",
            "components/AutomationsPanel.tsx",
        ]:
            src = _read(SRC / rel)
            assert 'role="dialog"' in src and 'aria-modal="true"' in src, rel
            assert "useFocusTrap(" in src, rel

    def test_toast_is_live_region_and_focus_ring_rule_exists(self):
        toast = _read(SRC / "components" / "Toast.tsx")
        assert 'role="status"' in toast and 'aria-live="polite"' in toast
        css = _all_css()
        assert ":focus-visible" in css
        assert "outline: 2px solid var(--accent) !important;" in css
