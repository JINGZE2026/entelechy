"""W31 Phase 5D-2: Python dependency lock + App workbench state extraction."""
from __future__ import annotations

import re
import subprocess
import tomllib
from pathlib import Path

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
        assert "entelechy_workbench_tab_v1" not in app
        assert "useWorkbench({" in app
        assert "sessionId: activeId" in app
        assert "onOpenChat: goChat" in app
        assert "onOpenWorkbench: openInspector" in app
        assert "openBrowserInWorkbench" in app and "quoteToChat" in app
        assert "onOpenBrowser={openBrowserInWorkbench}" in app
        assert "onQuoteToChat={quoteToChat}" in app

    def test_hook_owns_tabs_browser_request_and_quote(self):
        hook = _read(SRC / "hooks" / "useWorkbench.ts")
        assert "export type WorkbenchTab" in hook
        for token in (
            "entelechy_workbench_tab_v1",
            "entelechy_drawer_open_v2",
            "browserRequest",
            "chatDraft",
            "openBrowserInWorkbench",
            "quoteToChat",
            "VALID_TABS",
        ):
            assert token in hook, token

    def test_hook_has_component_level_tests(self):
        test = SRC / "hooks" / "useWorkbench.test.ts"
        assert test.is_file()
        src = _read(test)
        assert "renderHook" in src
        assert "onOpenChat" in src and "onOpenWorkbench" in src
        assert src.count("it(") >= 5
