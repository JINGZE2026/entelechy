"""W76 / P2-9 评测回归门禁：记分卡完整性校验与版本回归对比。"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.eval_gate import (
    ScorecardError,
    compare_scorecards,
    evaluate_gate,
    load_scorecard,
    load_scorecards_dir,
)

REPO_ROOT = Path(__file__).resolve().parents[1]


def _write_card(root: Path, name: str, label: str, version: str, overall: float, tasks: list[dict]) -> Path:
    path = root / name
    path.write_text(json.dumps({
        "meta": {"label": label, "version": version, "overall_score": overall},
        "tasks": tasks,
    }, ensure_ascii=False), encoding="utf-8")
    return path


def test_load_repo_scorecards_and_gate_passes():
    cards = load_scorecards_dir(REPO_ROOT / "benchmarks" / "scorecards")
    assert len(cards) >= 4
    assert cards[-1]["label"] == "1.3.0"
    report = evaluate_gate()
    assert report["passed"] is True
    assert report["baseline"] == "1.2.0" and report["candidate"] == "1.3.0"
    assert report["comparison"]["overall_delta"] == pytest.approx(0.127, abs=1e-3)


def test_integrity_rejects_bad_scorecards(tmp_path):
    bad = _write_card(tmp_path, "bad.json", "bad", "1.0.0", 1.2, [
        {"id": "a", "score": 0.5},
    ])
    with pytest.raises(ScorecardError, match="out of range"):
        load_scorecard(bad)
    dup = _write_card(tmp_path, "dup.json", "dup", "1.0.1", 0.5, [
        {"id": "a", "score": 0.5}, {"id": "a", "score": 0.6},
    ])
    with pytest.raises(ScorecardError, match="duplicate"):
        load_scorecard(dup)
    empty = tmp_path / "empty.json"
    empty.write_text(json.dumps({"meta": {"label": "x"}, "tasks": []}), encoding="utf-8")
    with pytest.raises(ScorecardError, match="no tasks"):
        load_scorecard(empty)


def test_overall_and_task_regressions_fail(tmp_path):
    base = load_scorecard(_write_card(tmp_path, "base.json", "1.0.0", "1.0.0", 0.9, [
        {"id": "research", "score": 1.0}, {"id": "data", "score": 1.0},
    ]))
    cand = load_scorecard(_write_card(tmp_path, "cand.json", "1.1.0", "1.1.0", 0.8, [
        {"id": "research", "score": 0.6}, {"id": "data", "score": 1.0},
    ]))
    report = compare_scorecards(base, cand, max_overall_drop=0.05, max_task_drop=0.2)
    assert report["passed"] is False
    kinds = {(r["kind"], r.get("task")) for r in report["regressions"]}
    assert ("overall_drop", None) in kinds
    assert ("task_drop", "research") in kinds

    # relaxed thresholds pass, missing task still fails
    relaxed = compare_scorecards(base, cand, max_overall_drop=0.2, max_task_drop=0.5)
    assert relaxed["passed"] is True
    missing = load_scorecard(_write_card(tmp_path, "missing.json", "1.2.0", "1.2.0", 0.9, [
        {"id": "research", "score": 1.0},
    ]))
    report_missing = compare_scorecards(base, missing)
    assert any(r["kind"] == "missing_task" and r["task"] == "data" for r in report_missing["regressions"])


def test_evaluate_gate_explicit_files_and_min_overall(tmp_path):
    base = _write_card(tmp_path, "a.json", "a", "1.0.0", 0.9, [{"id": "t", "score": 1.0}])
    cand = _write_card(tmp_path, "b.json", "b", "1.1.0", 0.95, [{"id": "t", "score": 1.0}])
    ok = evaluate_gate(baseline_path=base, candidate_path=cand, min_overall=0.9)
    assert ok["passed"] is True and ok["comparison"]["overall_delta"] == pytest.approx(0.05)
    failed = evaluate_gate(baseline_path=base, candidate_path=cand, min_overall=0.99)
    assert failed["passed"] is False and "min_overall" in failed["failures"][0]


def test_cli_json_and_exit_codes(tmp_path):
    script = REPO_ROOT / "benchmarks" / "eval_gate.py"
    ok = subprocess.run(
        [sys.executable, str(script), "--check", "--json"],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert ok.returncode == 0, ok.stdout + ok.stderr
    payload = json.loads(ok.stdout)
    assert payload["passed"] is True and payload["candidate"] == "1.3.0"

    bad = _write_card(tmp_path, "bad.json", "bad", "1.0.0", 2.0, [{"id": "t", "score": 1.0}])
    fail = subprocess.run(
        [sys.executable, str(script), "--baseline", str(bad), "--candidate", str(bad)],
        cwd=REPO_ROOT, capture_output=True, text=True,
    )
    assert fail.returncode == 1
    assert "EVAL_GATE_FAIL" in fail.stdout
