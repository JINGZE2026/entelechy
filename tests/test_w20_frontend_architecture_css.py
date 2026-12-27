"""W20 frontend hooks extraction, contextual error logging, CSS token dedupe, CI and font strategy."""
from __future__ import annotations

import re
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CLIENT = ROOT / "client"
SRC = CLIENT / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _src_files() -> list[Path]:
    return [p for p in SRC.rglob("*") if p.suffix in {".ts", ".tsx"}]


class TestHooksExtraction:
    def test_theme_update_and_stream_logic_live_in_hooks(self):
        assert (SRC / "hooks" / "useTheme.ts").is_file()
        assert (SRC / "hooks" / "useUpdateCheck.ts").is_file()
        assert (SRC / "hooks" / "useStreamBatch.ts").is_file()
        app = _read(SRC / "App.tsx")
        assert 'from "./hooks/useTheme"' in app
        assert 'from "./hooks/useUpdateCheck"' in app
        assert 'from "./hooks/useStreamBatch"' in app
        assert "useTheme()" in app and "useUpdateCheck(toast)" in app
        assert "useStreamBatch(handleStreamEvent)" in app
        # Orchestration state moved out of App.tsx.
        assert "function readStoredTheme()" not in app
        assert "const [theme, setTheme]" not in app
        assert "const [checkingUpdate, setCheckingUpdate]" not in app
        assert "window.setTimeout(() => controller.abort(), 8000)" not in app
        assert "streamQueueRef" not in app

        theme = _read(SRC / "hooks" / "useTheme.ts")
        assert "function readStoredTheme()" in theme
        assert 'document.documentElement.setAttribute("data-theme", theme)' in theme
        assert 'localStorage.setItem("entelechy_theme_v2", theme)' in theme
        assert "toggleTheme" in theme

        update = _read(SRC / "hooks" / "useUpdateCheck.ts")
        assert "useState<string>(__APP_VERSION__)" in update
        assert "get_app_version" in update
        assert "controller.abort(), 8000" in update
        assert "检查更新超时" in update
        assert "if (checkingUpdate) return;" in update

        batch = _read(SRC / "hooks" / "useStreamBatch.ts")
        assert "}, 33);" in batch
        assert "window.clearTimeout(flushRef.current)" in batch
        assert "queueRef.current = []" in batch


class TestContextualLogging:
    def test_no_silent_comment_only_catches(self):
        pattern = re.compile(r"catch\s*\{\s*/\*[^*]*?(?:ignore|offline|忽略)[^*]*?\*/", re.S)
        offenders = []
        for path in _src_files():
            if path.name.endswith(".test.ts") or path.name.endswith(".test.tsx"):
                continue
            if pattern.search(_read(path)):
                offenders.append(path.name)
        assert not offenders, f"silent catches remain: {offenders}"

    def test_logger_used_in_app_api_and_gateway(self):
        log = _read(SRC / "lib" / "log.ts")
        assert "export function logIgnored(scope: string, error: unknown)" in log
        assert "console.debug" in log
        for name in ("App.tsx", "api.ts", "components/GatewayPanel.tsx"):
            text = _read(SRC / name)
            assert "logIgnored(" in text
            assert "lib/log" in text
        assert (SRC / "lib" / "log.test.ts").is_file()


class TestCssTokenDedupe:
    SELECTORS = {":root", '[data-theme="light"]', 'html:not([data-theme="light"])'}

    def test_each_token_variable_declared_once_per_selector(self):
        styles_dir = SRC / "styles"
        seen: dict[str, list[str]] = {}
        for path in sorted(styles_dir.glob("*.css")):
            text = _read(path)
            masked = re.sub(r"/\*.*?\*/", lambda m: " " * len(m.group(0)), text, flags=re.S)
            for m in re.finditer(r"([^{}@]+)\{([^{}]*)\}", masked):
                prefix = masked[: m.start()]
                if prefix.count("{") - prefix.count("}") != 0:
                    continue
                sel = " ".join(m.group(1).split())
                if sel not in self.SELECTORS:
                    continue
                decls = [d.strip() for d in m.group(2).strip().split(";") if d.strip()]
                if not decls or not all(d.startswith("--") for d in decls):
                    continue
                for var in re.findall(r"(--[\w-]+)\s*:", m.group(2)):
                    seen.setdefault(f"{sel}|{var}", []).append(path.name)
        duplicates = {k: v for k, v in seen.items() if len(v) > 1}
        assert not duplicates, f"duplicate theme token declarations: {duplicates}"

    def test_token_dedupe_structure(self):
        # Token-only earlier blocks that were fully overridden are gone.
        views = _read(SRC / "styles" / "layers" / "05-views.css")
        assert views.count("--surface-glass:") == 1
        assert views.count("--gold-hairline:") == 1
        # Media-scoped layout tokens remain intact.
        assert "--sidebar-w" in views and "--rail-w" in views


class TestCiAndFonts:
    def test_ci_runs_frontend_tests_and_lint(self):
        ci = _read(ROOT / ".github" / "workflows" / "ci.yml")
        assert "npm run typecheck" in ci
        assert "npm test" in ci
        assert "npm run lint" in ci
        assert "npm ci" in ci

    def test_cross_platform_cjk_font_fallback(self):
        tokens = _read(SRC / "styles" / "layers" / "01-tokens.css")
        assert '"Noto Sans CJK SC"' in tokens
        assert '"Source Han Sans SC"' in tokens
        assert '"Noto Sans Mono CJK SC"' in tokens
        assert '--font-sans' in tokens and '--font-mono' in tokens
