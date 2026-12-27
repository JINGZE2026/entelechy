"""W31 Phase 5D-2: Python dependency lock + App workbench state extraction."""
from __future__ import annotations

import re
import subprocess
from pathlib import Path

import pytest

tomllib = pytest.importorskip("tomllib", reason="tomllib requires Python 3.11+")

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _norm(name: str) -> str:
    return name.strip().lower().replace("_", "-")


def _direct_requirements() -> list[str]:
    data = tomllib.loads(_read(ROOT / "pyproject.toml"))
    project = data["project"]
    raw = list(project.get("dependencies", []))
    raw += list(project.get("optional-dependencies", {}).get("dev", []))
    names: list[str] = []
    for spec in raw:
        match = re.match(r"^\s*([A-Za-z0-9_.-]+)", spec)
        if match:
            names.append(_norm(match.group(1)))
    return names


class TestDependencyLock:
    def test_lockfile_pins_every_direct_dependency(self):
        lock_text = _read(ROOT / "requirements.lock")
        assert "scripts/lock_deps.sh" in lock_text
        pinned: dict[str, str] = {}
        for line in lock_text.splitlines():
            if line.startswith("#") or not line.strip():
                continue
            name, sep, version = line.partition("==")
            assert sep and version.strip(), f"unpinned line: {line}"
            pinned[_norm(name)] = version.strip()
        assert len(pinned) >= 100, "lockfile should include transitive dependencies"
        missing = [name for name in _direct_requirements() if name not in pinned]
        assert missing == [], f"direct dependencies missing from requirements.lock: {missing}"

    def test_lockfile_has_no_local_or_editable_entries(self):
        lock_text = _read(ROOT / "requirements.lock")
        for bad in ("-e ", "file://", " @ ", "/Users/"):
            assert bad not in lock_text, bad

    def test_lock_script_is_executable_valid_and_in_sync(self):
        script = ROOT / "scripts" / "lock_deps.sh"
        assert script.is_file()
        assert script.stat().st_mode & 0o111, "lock_deps.sh must be executable"
        if not (ROOT / ".venv" / "bin" / "python").exists():
            pytest.skip("requirements.lock is checked against the local dev .venv; absent in clean CI clones")
        syntax = subprocess.run(["bash", "-n", str(script)], capture_output=True, text=True, check=False)
        assert syntax.returncode == 0, syntax.stderr
        check = subprocess.run(
            ["bash", str(script), "--check"],
            capture_output=True,
            text=True,
            check=False,
            cwd=str(ROOT),
            timeout=120,
        )
        assert check.returncode == 0, check.stderr


class TestAppWorkbenchSplit:
    def test_app_delegates_workbench_state_to_hook(self):
        app = _read(SRC / "App.tsx")
        assert 'import { useWorkbench } from "./hooks/useWorkbench";' in app
        assert 'import { useWorkspaceTabs } from "./hooks/useWorkspaceTabs";' in app
        assert "entelechy_workbench_tab_v1" not in app
        assert "useWorkbench({" in app
        assert "onOpenChat: goChat" in app
        assert "useWorkspaceTabs({" in app
        assert "openBrowserInWorkbench" in app and "quoteToChat" in app
        assert "onOpenBrowser={openBrowserInWorkbench}" in app
        assert "onQuoteToChat={quoteToChat}" in app

    def test_hook_owns_browser_request_and_quote(self):
        hook = _read(SRC / "hooks" / "useWorkbench.ts")
        for token in (
            "browserRequest",
            "chatDraft",
            "openBrowserInWorkbench",
            "quoteToChat",
        ):
            assert token in hook, token
        # 1.15.0：右侧抽屉状态（页签/展开）已移除，标签页状态交给 useWorkspaceTabs
        assert "entelechy_drawer_open_v2" not in hook
        assert (SRC / "hooks" / "useWorkspaceTabs.ts").is_file()

    def test_hook_has_component_level_tests(self):
        test = SRC / "hooks" / "useWorkbench.test.ts"
        assert test.is_file()
        src = _read(test)
        assert "renderHook" in src
        assert "onOpenChat" in src and "quoteToChat" in src
        assert src.count("it(") >= 3
        tabs_test = SRC / "hooks" / "useWorkspaceTabs.test.ts"
        assert tabs_test.is_file()
        assert "renderHook" in _read(tabs_test)
