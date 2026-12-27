"""P2-9: 评测回归门禁 —— 记分卡完整性校验 + 版本间回归对比。

用法：
    .venv/bin/python benchmarks/eval_gate.py --check
    .venv/bin/python benchmarks/eval_gate.py --baseline v1.2.0.json --candidate v1.3.0.json
    .venv/bin/python benchmarks/eval_gate.py --check --json

规则（确定性，不依赖模型自述）：
- 每张记分卡必须结构完整：meta.label、0<=overall_score<=1、tasks 非空、任务 id 唯一、
  任务分数在 [0,1]（允许 null 表示未评分）。
- 默认比较「版本序最后两张」：overall 降幅超过 --max-overall-drop（默认 0.05）失败；
  任一任务分数降幅超过 --max-task-drop（默认 0.2）失败；候选缺失基线任务失败。
- 只有一张记分卡时仅做完整性校验（可用 --min-overall 追加绝对分门槛）。
"""
from __future__ import annotations

import argparse
import json
import re
import sys
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SCORECARDS_DIR = REPO_ROOT / "benchmarks" / "scorecards"


class ScorecardError(ValueError):
    """Raised when a scorecard file is missing or structurally invalid."""


def _parse_version_key(text: str) -> tuple[int, ...]:
    nums = [int(n) for n in re.findall(r"\d+", str(text or ""))]
    return tuple(nums) if nums else (0,)


def load_scorecard(path: str | Path) -> dict[str, Any]:
    file_path = Path(path)
    if not file_path.is_file():
        raise ScorecardError(f"scorecard not found: {file_path}")
    try:
        raw = json.loads(file_path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        raise ScorecardError(f"invalid scorecard JSON {file_path}: {exc}") from exc
    if not isinstance(raw, dict):
        raise ScorecardError(f"scorecard must be an object: {file_path}")
    meta = raw.get("meta") if isinstance(raw.get("meta"), dict) else {}
    label = str(meta.get("label") or file_path.stem)
    version = str(meta.get("version") or label)
    overall = meta.get("overall_score")
    tasks_raw = raw.get("tasks")
    if not isinstance(tasks_raw, list) or not tasks_raw:
        raise ScorecardError(f"scorecard {label} has no tasks")
    tasks: dict[str, dict[str, Any]] = {}
    for index, item in enumerate(tasks_raw):
        if not isinstance(item, dict):
            raise ScorecardError(f"scorecard {label} task #{index} is not an object")
        task_id = str(item.get("id") or "").strip()
        if not task_id:
            raise ScorecardError(f"scorecard {label} task #{index} missing id")
        if task_id in tasks:
            raise ScorecardError(f"scorecard {label} has duplicate task id: {task_id}")
        score = item.get("score")
        if score is not None:
            try:
                score = float(score)
            except (TypeError, ValueError) as exc:
                raise ScorecardError(f"scorecard {label} task {task_id} has invalid score") from exc
            if not 0.0 <= score <= 1.0:
                raise ScorecardError(f"scorecard {label} task {task_id} score out of range: {score}")
        tasks[task_id] = {
            "score": score,
            "status": str(item.get("status") or ""),
            "domain": item.get("domain"),
        }
    if overall is not None:
        try:
            overall = float(overall)
        except (TypeError, ValueError) as exc:
            raise ScorecardError(f"scorecard {label} has invalid overall_score") from exc
        if not 0.0 <= overall <= 1.0:
            raise ScorecardError(f"scorecard {label} overall_score out of range: {overall}")
    return {
        "path": str(file_path),
        "label": label,
        "version": version,
        "overall_score": overall,
        "tasks": tasks,
        "meta": meta,
    }


def load_scorecards_dir(directory: str | Path | None = None) -> list[dict[str, Any]]:
    root = Path(directory or DEFAULT_SCORECARDS_DIR)
    if not root.is_dir():
        raise ScorecardError(f"scorecards directory not found: {root}")
    cards = [load_scorecard(p) for p in sorted(root.glob("*.json"))]
    if not cards:
        raise ScorecardError(f"no scorecards in {root}")
    cards.sort(key=lambda c: (_parse_version_key(c["version"]), c["label"]))
    return cards


def compare_scorecards(
    baseline: dict[str, Any],
    candidate: dict[str, Any],
    *,
    max_overall_drop: float = 0.05,
    max_task_drop: float = 0.2,
) -> dict[str, Any]:
    """Compare two normalized scorecards and report regressions."""
    regressions: list[dict[str, Any]] = []
    warnings: list[str] = []
    base_overall = baseline.get("overall_score")
    cand_overall = candidate.get("overall_score")
    overall_delta: float | None = None
    if base_overall is not None and cand_overall is not None:
        overall_delta = round(float(cand_overall) - float(base_overall), 4)
        if -overall_delta > max_overall_drop + 1e-9:
            regressions.append({
                "kind": "overall_drop",
                "baseline": base_overall,
                "candidate": cand_overall,
                "delta": overall_delta,
                "threshold": -max_overall_drop,
            })
    else:
        warnings.append("overall_score missing on baseline or candidate")
    task_deltas: dict[str, dict[str, Any]] = {}
    base_tasks = baseline.get("tasks") or {}
    cand_tasks = candidate.get("tasks") or {}
    for task_id, base_task in base_tasks.items():
        if task_id not in cand_tasks:
            regressions.append({"kind": "missing_task", "task": task_id})
            continue
        base_score = base_task.get("score")
        cand_score = cand_tasks[task_id].get("score")
        if base_score is None or cand_score is None:
            continue
        delta = round(float(cand_score) - float(base_score), 4)
        task_deltas[task_id] = {
            "baseline": base_score,
            "candidate": cand_score,
            "delta": delta,
        }
        if -delta > max_task_drop + 1e-9:
            regressions.append({
                "kind": "task_drop",
                "task": task_id,
                "baseline": base_score,
                "candidate": cand_score,
                "delta": delta,
                "threshold": -max_task_drop,
            })
    return {
        "passed": not regressions,
        "baseline": baseline.get("label"),
        "candidate": candidate.get("label"),
        "overall_delta": overall_delta,
        "task_deltas": task_deltas,
        "regressions": regressions,
        "warnings": warnings,
    }


def evaluate_gate(
    directory: str | Path | None = None,
    *,
    baseline_path: str | Path | None = None,
    candidate_path: str | Path | None = None,
    min_overall: float | None = None,
    max_overall_drop: float = 0.05,
    max_task_drop: float = 0.2,
    check_quality_suites: bool = False,
) -> dict[str, Any]:
    """Run the full gate and return a JSON-serializable report."""
    if baseline_path and candidate_path:
        baseline = load_scorecard(baseline_path)
        candidate = load_scorecard(candidate_path)
        cards = [baseline, candidate]
    else:
        cards = load_scorecards_dir(directory)
        candidate = cards[-1]
        baseline = cards[-2] if len(cards) >= 2 else None
    checks: list[str] = []
    failures: list[str] = []
    comparison: dict[str, Any] | None = None
    if baseline is not None:
        comparison = compare_scorecards(
            baseline, candidate,
            max_overall_drop=max_overall_drop, max_task_drop=max_task_drop,
        )
        if comparison["passed"]:
            checks.append(f"regression: {baseline['label']} -> {candidate['label']} OK")
        else:
            for item in comparison["regressions"]:
                failures.append(f"regression: {item}")
    else:
        checks.append("integrity: single scorecard OK (no baseline to compare)")
    if min_overall is not None:
        actual = candidate.get("overall_score")
        if actual is None or float(actual) + 1e-9 < float(min_overall):
            failures.append(f"min_overall: {actual} < {min_overall}")
        else:
            checks.append(f"min_overall: {actual} >= {min_overall} OK")
    quality_report: dict[str, Any] | None = None
    if check_quality_suites:
        try:
            from benchmarks.quality_suites import validate_quality_suites
        except ImportError:  # direct script execution: benchmarks/ is on sys.path
            from quality_suites import validate_quality_suites

        quality_report = validate_quality_suites()
        if quality_report["passed"]:
            checks.append(
                f"quality_suites: {quality_report['suites']} suites / "
                f"{quality_report['tasks']} tasks / domains={','.join(quality_report['domains'])} OK"
            )
        else:
            failures.extend(f"quality_suites: {item}" for item in quality_report["failures"])
    return {
        "passed": not failures,
        "checks": checks,
        "failures": failures,
        "count": len(cards),
        "candidate": candidate["label"],
        "baseline": baseline["label"] if baseline is not None else None,
        "comparison": comparison,
        "quality_suites": quality_report,
        "scorecards": [
            {"label": c["label"], "version": c["version"], "overall_score": c["overall_score"]}
            for c in cards
        ],
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Entelechy benchmark scorecard regression gate")
    parser.add_argument("--check", action="store_true", help="run gate (default)")
    parser.add_argument("--dir", default=None, help="scorecards directory")
    parser.add_argument("--baseline", default=None, help="explicit baseline scorecard path")
    parser.add_argument("--candidate", default=None, help="explicit candidate scorecard path")
    parser.add_argument("--min-overall", type=float, default=None)
    parser.add_argument("--max-overall-drop", type=float, default=0.05)
    parser.add_argument("--max-task-drop", type=float, default=0.2)
    parser.add_argument(
        "--check-quality-suites",
        action="store_true",
        help="also validate the golden quality suites (document/data/coding/research/ppt)",
    )
    parser.add_argument("--json", action="store_true", help="print JSON report only")
    args = parser.parse_args(argv)
    try:
        report = evaluate_gate(
            args.dir,
            baseline_path=args.baseline,
            candidate_path=args.candidate,
            min_overall=args.min_overall,
            max_overall_drop=args.max_overall_drop,
            max_task_drop=args.max_task_drop,
            check_quality_suites=args.check_quality_suites,
        )
    except ScorecardError as exc:
        if args.json:
            print(json.dumps({"passed": False, "failures": [str(exc)]}, ensure_ascii=False))
        else:
            print(f"EVAL_GATE_FAIL: {exc}")
        return 1
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    else:
        for check in report["checks"]:
            print(f"PASS {check}")
        for failure in report["failures"]:
            print(f"FAIL {failure}")
        print(f"EVAL_GATE_{'PASS' if report['passed'] else 'FAIL'} "
              f"baseline={report['baseline']} candidate={report['candidate']} "
              f"count={report['count']}")
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    sys.exit(main())
