"""E5: cross-platform security matrix probe."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_security_matrix_blocks_literals_and_reports_sandbox():
    from scripts.security_matrix import build_report

    report = build_report(run_tests=False)
    assert report["ssrf_blocked"] is True
    assert all(not item["allowed"] and item["code"] for item in report["ssrf_literals"])
    assert {"backend", "integrity", "available"} <= set(report["sandbox"])
    assert report["platform"]["system"]
    assert report["tests"]["ran"] is False


def test_security_matrix_cli_json():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "security_matrix.py"), "--no-tests", "--json"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert proc.returncode in (0, 1), proc.stderr
    data = json.loads(proc.stdout)
    assert data["ssrf_blocked"] is True
    assert "sandbox" in data and "platform" in data
