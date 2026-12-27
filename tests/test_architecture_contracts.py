"""Architecture contracts: CSS bundle generation, debt ratchet, quality gate."""
from __future__ import annotations

import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def _run(script: str, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(
        [sys.executable, str(ROOT / "scripts" / script), *args],
        capture_output=True, text=True, timeout=60,
    )


def test_css_bundles_match_source_layers():
    proc = _run("bundle_styles.py", "--check")
    assert proc.returncode == 0, proc.stdout + proc.stderr
    assert "CSS_BUNDLE_OK" in proc.stdout
    assert "bundles=9 layers=25" in proc.stdout
    bundles = sorted((ROOT / "client" / "src" / "styles").glob("*.css"))
    assert len(bundles) <= 9


def test_architecture_and_test_quality_ratchets_pass():
    arch = _run("architecture_guard.py")
    assert arch.returncode == 0, arch.stdout + arch.stderr
    quality = _run("test_quality_audit.py", "--check")
    assert quality.returncode == 0, quality.stdout + quality.stderr
    assert "TEST_QUALITY_OK" in quality.stdout
