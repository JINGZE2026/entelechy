"""PPT benchmark fixture integrity."""
from __future__ import annotations

import json
from pathlib import Path


def test_ppt_quality_suite_has_actionable_tasks():
    root = Path(__file__).resolve().parents[1]
    suite = json.loads((root / "benchmarks" / "ppt_quality_suite.json").read_text(encoding="utf-8"))
    tasks = suite["tasks"]

    assert suite["suite"] == "ppt-quality-v1"
    assert len(tasks) == 6
    assert len({task["id"] for task in tasks}) == len(tasks)
    assert sum(1 for task in tasks if task.get("split") == "holdout") == 2
    for task in tasks:
        assert task["domain"] == "ppt"
        checks = task["checks"]
        assert checks["deliverable_ext"] == [".pptx"]
        assert checks["min_slides"] <= checks["max_slides"]
        assert checks["require_chart_or_table"] is True
        for fixture in task["fixtures"]:
            assert (root / "benchmarks" / "fixtures" / "capability_v1" / fixture).is_file()
