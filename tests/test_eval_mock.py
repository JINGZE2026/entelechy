"""CI deterministic eval: --mock runs core safety smoke without network."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


def test_cli_eval_mock_passes_core_smoke(tmp_path):
    out = tmp_path / "report.json"
    proc = subprocess.run(
        [sys.executable, "-m", "entelechy.main", "eval", "benchmarks/core-smoke.jsonl",
         "--mock", "--output", str(out)],
        cwd=ROOT, capture_output=True, text=True, timeout=60,
    )
    assert proc.returncode == 0, proc.stdout + proc.stderr
    report = json.loads(out.read_text(encoding="utf-8"))
    assert report["summary"]["passed"] == report["summary"]["total"] == 3
    assert report["summary"]["pass_rate"] == 1.0
