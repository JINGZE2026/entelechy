"""Integrity validator for golden quality suites (P3).

Every required domain (document / data / coding / research) must ship a frozen
suite with actionable deterministic checks and existing fixtures. The optional
PPT suite is validated too when present. Runtime execution of a suite uses
``benchmarks/capability_bench.py --suite <file>``.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path
from typing import Any

ROOT = Path(__file__).resolve().parent.parent
BENCH_DIR = ROOT / "benchmarks"

REQUIRED_DOMAINS = ("document", "data", "coding", "research")
SUITE_FILES = (
    "document_quality_suite.json",
    "data_quality_suite.json",
    "coding_quality_suite.json",
    "research_quality_suite.json",
)
OPTIONAL_SUITE_FILES = ("ppt_quality_suite.json",)

ALLOWED_CHECK_KEYS = {
    # deliverables / structure
    "deliverable_ext", "deliverable_name", "docx_sections", "min_chars",
    "min_tables", "min_sections", "min_slides", "max_slides",
    # content / truth
    "must_mention", "must_contain", "must_contain_sections", "feature_keywords", "ground_truth",
    "ground_truth_key", "total_revenue_tolerance", "require_chart_or_table", "require_table",
    "require_png", "require_citations", "require_data_source",
    "min_citation_markers", "min_reference_links", "min_references",
    # coding checks
    "required_files", "test_command", "probe_command",
}


def _fixture_root(suite_path: Path, raw: dict[str, Any]) -> Path:
    rel = str(raw.get("fixtures_dir") or "benchmarks/fixtures/capability_v1")
    candidate = Path(rel)
    if not candidate.is_absolute():
        candidate = ROOT / candidate
    return candidate


def validate_suite_file(path: Path) -> tuple[dict[str, Any] | None, list[str]]:
    problems: list[str] = []
    if not path.is_file():
        return None, [f"missing suite file: {path.name}"]
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:  # noqa: BLE001
        return None, [f"invalid JSON in {path.name}: {exc}"]
    if not isinstance(raw, dict):
        return None, [f"{path.name}: top-level must be an object"]
    suite = str(raw.get("suite") or "").strip()
    if not suite:
        problems.append(f"{path.name}: missing suite id")
    domain = str(raw.get("domain") or "").strip().lower()
    if not domain:
        domain = path.name.replace("_quality_suite.json", "").lower()
    tasks = raw.get("tasks")
    if not isinstance(tasks, list) or not tasks:
        problems.append(f"{path.name}: tasks must be a non-empty list")
        tasks = []
    fixture_root = _fixture_root(path, raw)
    if not fixture_root.is_dir():
        problems.append(f"{path.name}: fixtures_dir missing: {fixture_root}")
    seen_ids: set[str] = set()
    for index, task in enumerate(tasks):
        label = f"{path.name} task#{index}"
        if not isinstance(task, dict):
            problems.append(f"{label}: must be an object")
            continue
        task_id = str(task.get("id") or "").strip()
        if not task_id:
            problems.append(f"{label}: missing id")
        elif task_id in seen_ids:
            problems.append(f"{label}: duplicate task id: {task_id}")
        else:
            seen_ids.add(task_id)
        task_domain = str(task.get("domain") or domain).strip().lower()
        if task_domain != domain:
            problems.append(f"{label} ({task_id}): domain {task_domain!r} != suite domain {domain!r}")
        if len(str(task.get("task") or "").strip()) < 20:
            problems.append(f"{label} ({task_id}): task prompt missing/too short")
        split = task.get("split")
        if split is not None and split not in ("dev", "holdout"):
            problems.append(f"{label} ({task_id}): invalid split {split!r}")
        checks = task.get("checks")
        if not isinstance(checks, dict) or not checks:
            problems.append(f"{label} ({task_id}): checks must be a non-empty object")
            checks = {}
        for key, value in checks.items():
            if key not in ALLOWED_CHECK_KEYS:
                problems.append(f"{label} ({task_id}): unknown check key {key!r}")
            if value is None:
                problems.append(f"{label} ({task_id}): check {key!r} is null")
        for fixture in task.get("fixtures") or []:
            if not isinstance(fixture, str) or not fixture.strip():
                problems.append(f"{label} ({task_id}): invalid fixture entry")
                continue
            target = fixture_root / fixture
            if not target.exists():
                problems.append(f"{label} ({task_id}): fixture not found: {fixture}")
    return {
        "file": path.name,
        "suite": suite,
        "domain": domain,
        "tasks": [str(t.get("id")) for t in tasks if isinstance(t, dict)],
    }, problems


def validate_quality_suites(bench_dir: Path | None = None) -> dict[str, Any]:
    base = Path(bench_dir or BENCH_DIR)
    suites: list[dict[str, Any]] = []
    problems: list[str] = []
    global_ids: set[str] = set()
    for name in SUITE_FILES:
        info, errs = validate_suite_file(base / name)
        problems.extend(errs)
        if info:
            suites.append(info)
            for tid in info["tasks"]:
                if tid and tid in global_ids:
                    problems.append(f"duplicate task id across suites: {tid}")
                global_ids.add(tid)
    for name in OPTIONAL_SUITE_FILES:
        path = base / name
        if not path.is_file():
            continue
        info, errs = validate_suite_file(path)
        problems.extend(errs)
        if info:
            suites.append(info)
    domains = {s["domain"] for s in suites}
    for required in REQUIRED_DOMAINS:
        if required not in domains:
            problems.append(f"missing required domain suite: {required}")
    task_count = sum(len(s["tasks"]) for s in suites)
    holdout_count = 0
    for name in SUITE_FILES + OPTIONAL_SUITE_FILES:
        path = base / name
        if not path.is_file():
            continue
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception:  # noqa: BLE001
            continue
        holdout_count += sum(
            1 for task in raw.get("tasks") or []
            if isinstance(task, dict) and task.get("split") == "holdout"
        )
    return {
        "passed": not problems,
        "suites": len(suites),
        "tasks": task_count,
        "holdout_tasks": holdout_count,
        "domains": sorted(domains),
        "failures": problems,
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Validate golden quality suites")
    parser.add_argument("--check", action="store_true", help="validate (default)")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args(argv)
    report = validate_quality_suites()
    if args.json:
        print(json.dumps(report, ensure_ascii=False, indent=2))
    elif report["passed"]:
        print(
            f"QUALITY_SUITES_OK suites={report['suites']} tasks={report['tasks']} "
            f"holdout={report['holdout_tasks']} domains={','.join(report['domains'])}"
        )
    else:
        for item in report["failures"]:
            print(f"QUALITY_SUITES_FAIL: {item}", file=sys.stderr)
    return 0 if report["passed"] else 1


if __name__ == "__main__":
    raise SystemExit(main())
