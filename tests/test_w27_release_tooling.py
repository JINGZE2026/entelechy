"""W27 Phase 5A: repository hygiene + version bump / release pipeline tooling."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SCRIPT_DIR = ROOT / "scripts"
BUMP = SCRIPT_DIR / "bump_version.py"
RELEASE = SCRIPT_DIR / "release.sh"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


def _run_bump(*args: str) -> subprocess.CompletedProcess[str]:
    return subprocess.run(
        [sys.executable, str(BUMP), *args],
        capture_output=True,
        text=True,
        check=False,
    )


def _make_repo(tmp_path: Path) -> Path:
    """Create a minimal repo fixture covering every version sync point."""
    files = {
        "entelechy/__init__.py": '__version__ = "1.2.3"\n',
        "pyproject.toml": '[project]\nname = "entelechy"\nversion = "1.2.3"\n',
        "client/package.json": '{\n  "name": "entelechy-client",\n  "version": "1.2.3",\n  "private": true\n}\n',
        "client/package-lock.json": (
            '{\n'
            '  "name": "entelechy-client",\n'
            '  "version": "1.2.3",\n'
            '  "lockfileVersion": 3,\n'
            '  "packages": {\n'
            '    "": {\n'
            '      "name": "entelechy-client",\n'
            '      "version": "1.2.3",\n'
            '      "dependencies": {\n'
            '        "optionator": "^0.9.3"\n'
            '      }\n'
            '    },\n'
            '    "node_modules/optionator": {\n'
            '      "version": "1.2.3"\n'
            '    }\n'
            '  }\n'
            '}\n'
        ),
        "client/src-tauri/Cargo.toml": '[package]\nname = "entelechy-desktop"\nversion = "1.2.3"\n',
        "client/src-tauri/Cargo.lock": (
            '[[package]]\n'
            'name = "core-foundation-sys"\n'
            'version = "1.2.3"\n'
            '\n'
            '[[package]]\n'
            'name = "entelechy-desktop"\n'
            'version = "1.2.3"\n'
        ),
        "client/src-tauri/tauri.conf.json": '{\n  "productName": "Entelechy",\n  "version": "1.2.3",\n  "bundle": {}\n}\n',
        "client/extensions/vscode-entelechy/package.json": '{\n  "name": "entelechy-vscode",\n  "version": "1.2.3",\n  "engines": {}\n}\n',
        "client/extensions/vscode-entelechy/package-lock.json": (
            '{\n'
            '  "name": "entelechy-vscode",\n'
            '  "version": "1.2.3",\n'
            '  "lockfileVersion": 3,\n'
            '  "packages": {\n'
            '    "": {\n'
            '      "name": "entelechy-vscode",\n'
            '      "version": "1.2.3"\n'
            '    },\n'
            '    "node_modules/typescript": {\n'
            '      "version": "1.2.3"\n'
            '    }\n'
            '  }\n'
            '}\n'
        ),
        "client/extensions/vscode-entelechy/README.md": "# ext\nnpm run package  # 生成 entelechy-vscode-1.2.3.vsix\n",
        "tests/test_m0_w01_contracts.py": (
            'def test_version():\n'
            '    expected = "1.2.3"\n'
            '    assert re.search(r\'^version\\s*=\\s*"1\\.2\\.3"\', pyproject, re.M)\n'
            '    assert expected == "1.2.3"\n'
        ),
        "tests/test_w13c_vscode_extension.py": (
            'def test_ext():\n'
            '    assert pkg["version"] == "1.2.3"\n'
            '    vsix = EXT / "entelechy-vscode-1.2.3.vsix"\n'
        ),
    }
    for rel, content in files.items():
        path = tmp_path / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(content, encoding="utf-8")
    return tmp_path


class TestRepoHygiene:
    def test_gitignore_covers_runtime_and_build_artifacts(self):
        gitignore = _read(ROOT / ".gitignore")
        for pattern in (
            ".DS_Store",
            "*.db",
            ".venv/",
            "uploads/",
            "archive/",
            "client/node_modules/",
            "client/dist/",
            "client/.build/",
            "client/src-tauri/target/",
            "*.vsix",
        ):
            assert pattern in gitignore, pattern

    def test_root_clutter_archived_and_guides_moved(self):
        assert not (ROOT / "BUG_REPORT_CRITICAL.md").exists()
        assert not (ROOT / "_check_syntax.py").exists()
        assert not (ROOT / "submission_package").exists()
        # archive/ is a local submission archive (gitignored); clean CI clones
        # do not carry it, so only assert its layout when present.
        if (ROOT / "archive").is_dir():
            assert (ROOT / "archive" / "docs" / "BUG_REPORT_CRITICAL.md").is_file()
            assert (ROOT / "archive" / "scripts" / "_check_syntax.py").is_file()
            assert (ROOT / "archive" / "submission" / "submission_package").is_dir()
        assert (ROOT / "docs" / "guides" / "RUN_GUIDE.md").is_file()
        assert (ROOT / "docs" / "guides" / "Windows打包教程.md").is_file()
        for kept in ("README.md", "CHANGELOG.md", "AGENT_SPEC.md", "AGENTS.md", "DEPLOYMENT.md", "LICENSE"):
            assert (ROOT / kept).is_file(), kept

    def test_ci_checks_version_parity_without_missing_requirements_dev(self):
        ci = _read(ROOT / ".github" / "workflows" / "ci.yml")
        assert "requirements-dev.txt" not in ci
        assert "python scripts/bump_version.py --check" in ci


class TestBumpVersionTool:
    def test_scripts_exist_and_release_shell_is_valid(self):
        assert BUMP.is_file() and RELEASE.is_file()
        assert os.access(RELEASE, os.X_OK), "release.sh must be executable"
        assert os.access(BUMP, os.X_OK), "bump_version.py must be executable"
        syntax = subprocess.run(["bash", "-n", str(RELEASE)], capture_output=True, text=True, check=False)
        assert syntax.returncode == 0, syntax.stderr

    def test_release_script_pipeline_markers(self):
        script = _read(RELEASE)
        for marker in (
            "scripts/bump_version.py",
            "pytest -q",
            "npm run typecheck",
            "npm test",
            "npm run lint",
            "build_backend.sh",
            "tauri build -- --bundles app",
            "vsce package",
            "client/e2e/final_packaged_smoke.py",
            "PlistBuddy",
            "ditto",
            "launchctl bootstrap",
            "--install-extension",
            "RELEASE_OK",
        ):
            assert marker in script, marker
        assert "--dry-run" in script and "--skip-install" in script

    def test_release_help_runs_without_side_effects(self):
        result = subprocess.run(["bash", str(RELEASE), "--help"], capture_output=True, text=True, check=False)
        assert result.returncode == 0, result.stderr
        assert "Usage: scripts/release.sh" in result.stdout

    def test_packaged_smoke_script_lives_in_repo(self):
        smoke = ROOT / "client" / "e2e" / "final_packaged_smoke.py"
        assert smoke.is_file()
        src = _read(smoke)
        assert "ENTELECHY_APP_BIN" in src
        assert "FINAL_PACKAGED_SMOKE_PASS" in src

    def test_repo_version_parity_passes(self):
        result = _run_bump("--check")
        assert result.returncode == 0, result.stderr
        assert "version parity OK" in result.stdout

    def test_bump_updates_all_sync_points_and_preserves_decoys(self, tmp_path):
        root = _make_repo(tmp_path)
        result = _run_bump("1.2.4", "--root", str(root))
        assert result.returncode == 0, result.stderr
        assert "1.2.3 -> 1.2.4" in result.stdout

        assert '__version__ = "1.2.4"' in _read(root / "entelechy/__init__.py")
        assert 'version = "1.2.4"' in _read(root / "pyproject.toml")
        assert '"version": "1.2.4"' in _read(root / "client/package.json")
        assert '"version": "1.2.4"' in _read(root / "client/src-tauri/tauri.conf.json")
        assert 'version = "1.2.4"' in _read(root / "client/src-tauri/Cargo.toml")
        assert _read(root / "client/extensions/vscode-entelechy/README.md").count("entelechy-vscode-1.2.4.vsix") == 1

        lock = _read(root / "client/package-lock.json")
        assert lock.count('"version": "1.2.4"') == 2
        assert '"node_modules/optionator": {\n      "version": "1.2.3"' in lock
        assert '"optionator": "^0.9.3"' in lock

        cargo_lock = _read(root / "client/src-tauri/Cargo.lock")
        assert 'name = "core-foundation-sys"\nversion = "1.2.3"' in cargo_lock
        assert 'name = "entelechy-desktop"\nversion = "1.2.4"' in cargo_lock

        m0 = _read(root / "tests/test_m0_w01_contracts.py")
        assert 'expected = "1.2.4"' in m0
        assert '1\\.2\\.4' in m0 and "1.2.3" not in m0 and "1\\.2\\.3" not in m0
        w13c = _read(root / "tests/test_w13c_vscode_extension.py")
        assert "1.2.3" not in w13c and "entelechy-vscode-1.2.4.vsix" in w13c

        check = _run_bump("--check", "--root", str(root))
        assert check.returncode == 0, check.stderr
        current = _run_bump("--current", "--root", str(root))
        assert current.stdout.strip() == "1.2.4"

        again = _run_bump("1.2.4", "--root", str(root))
        assert again.returncode == 0
        assert "already at 1.2.4" in again.stdout

    def test_dry_run_and_drift_detection(self, tmp_path):
        root = _make_repo(tmp_path)
        dry = _run_bump("1.2.9", "--root", str(root), "--dry-run")
        assert dry.returncode == 0, dry.stderr
        assert "would update" in dry.stdout
        assert '__version__ = "1.2.3"' in _read(root / "entelechy/__init__.py")

        pkg = root / "client/package.json"
        pkg.write_text(pkg.read_text(encoding="utf-8").replace("1.2.3", "1.2.4"), encoding="utf-8")
        drift = _run_bump("--check", "--root", str(root))
        assert drift.returncode != 0
        assert "version drift" in drift.stderr or "version drift" in drift.stdout
        assert "client/package.json" in (drift.stderr + drift.stdout)

        bad = _run_bump("1.2", "--root", str(root))
        assert bad.returncode != 0
