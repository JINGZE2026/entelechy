"""P0 positioning: hero workflow cards and demo script are wired to real benchmark tasks."""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

from benchmarks.quality_eval import load_quality_tasks

ROOT = Path(__file__).resolve().parents[1]


def test_three_hero_workflows_map_to_existing_tasks():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "scripts" / "demo_hero_workflows.py"), "--json"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    cards = json.loads(proc.stdout)
    assert set(cards) == {"sales", "code", "research"}
    known = {t["id"] for _, t in load_quality_tasks()}
    for card in cards.values():
        assert card["tasks"] and set(card["tasks"]) <= known
        assert card["acceptance"] and card["steps"]


def test_demo_execute_invokes_quality_eval(monkeypatch, capsys):
    calls = []

    def fake_call(cmd, cwd=None):
        calls.append(cmd)
        return 0

    import scripts.demo_hero_workflows as demo

    monkeypatch.setattr(demo.subprocess, "call", fake_call)
    assert demo.main(["--workflow", "sales", "--execute", "--label", "demo-test"]) == 0
    assert "--tasks" in calls[0]
    assert "data_sales_report" in calls[0][calls[0].index("--tasks") + 1]
