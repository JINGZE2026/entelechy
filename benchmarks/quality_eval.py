"""Cross-domain quality benchmark driver (30-task golden suites).

Loads the 5 frozen quality suites (document/data/coding/research/ppt), runs
tasks with the same deterministic harness as ``capability_bench.py``, writes a
scorecard with dev/holdout splits, failure categories, latency and cost, and
renders a Markdown report.

Usage:
    python benchmarks/quality_eval.py --dry-run
    python benchmarks/quality_eval.py --label 1.30.0
    python benchmarks/quality_eval.py --label smoke --tasks coding_fix_add_bug,data_sales_report
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Awaitable, Callable

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from benchmarks import capability_bench  # noqa: E402
from benchmarks.quality_suites import (  # noqa: E402
    OPTIONAL_SUITE_FILES,
    REQUIRED_DOMAINS,
    SUITE_FILES,
    validate_quality_suites,
)
from benchmarks.scorecard_report import render_markdown, summarize_scorecard  # noqa: E402
from entelechy import __version__  # noqa: E402
from entelechy.config import AgentConfig  # noqa: E402

BENCH_DIR = REPO_ROOT / "benchmarks"


def _fixture_root(raw: dict[str, Any]) -> Path:
    rel = str(raw.get("fixtures_dir") or "benchmarks/fixtures/capability_v1")
    path = Path(rel)
    return path if path.is_absolute() else (REPO_ROOT / path)


def load_quality_tasks(*, wanted: set[str] | None = None, splits: set[str] | None = None) -> list[tuple[Path, dict[str, Any]]]:
    """Return (fixture_root, task) pairs for all quality suite tasks."""
    items: list[tuple[Path, dict[str, Any]]] = []
    for name in SUITE_FILES + OPTIONAL_SUITE_FILES:
        path = BENCH_DIR / name
        if not path.is_file():
            continue
        raw = json.loads(path.read_text(encoding="utf-8"))
        fixture_root = _fixture_root(raw)
        for task in raw.get("tasks") or []:
            if not isinstance(task, dict):
                continue
            if wanted and task.get("id") not in wanted:
                continue
            split = str(task.get("split") or "dev")
            if splits and split not in splits:
                continue
            item = dict(task)
            item.setdefault("split", split)
            item.setdefault("domain", raw.get("domain") or path.name.replace("_quality_suite.json", ""))
            items.append((fixture_root, item))
    return items


async def run_quality_eval(
    tasks: list[tuple[Path, dict[str, Any]]],
    *,
    label: str,
    keep_workspaces: bool = False,
    runner: Callable[[dict[str, Any], str, bool], Awaitable[dict[str, Any]]] | None = None,
    concurrency: int = 1,
) -> dict[str, Any]:
    custom_runner = runner
    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
        ).strip()
    except Exception:  # noqa: BLE001
        commit = "unknown"
    cfg = AgentConfig.load_default()
    meta: dict[str, Any] = {
        "label": label,
        "suite": "quality-v1-30",
        "version": __version__,
        "git_commit": commit,
        "model": cfg.llm.model,
        "provider": cfg.llm.provider,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    sem = asyncio.Semaphore(max(1, int(concurrency or 1)))
    records_by_index: dict[int, dict[str, Any]] = {}

    async def _run_one(index: int, fixture_root: Path, task: dict[str, Any]) -> None:
        async with sem:
            print(f"[quality] ▶ {task['id']} ({task['domain']}/{task.get('split', 'dev')})", flush=True)
            try:
                if custom_runner is not None:
                    rec = await custom_runner(task, label, keep_workspaces)
                else:
                    rec = await capability_bench.run_task(
                        task, label, keep_workspaces, fixture_dir=fixture_root,
                    )
            except Exception as exc:  # noqa: BLE001
                rec = {
                    "id": task["id"], "domain": task["domain"],
                    "split": task.get("split", "dev"), "status": "error",
                    "error": f"{type(exc).__name__}: {exc}", "elapsed_s": 0.0,
                    "iterations": 0, "tool_calls": 0, "approval_interventions": 0,
                    "total_tokens": 0, "cost_usd": 0.0, "checks": [],
                    "checks_passed": 0, "checks_total": 0, "score": 0.0,
                    "deliverables": [], "workspace_files": [], "answer_excerpt": "",
                }
            rec.setdefault("split", task.get("split", "dev"))
            records_by_index[index] = rec
            print(
                f"[quality] ✔ {task['id']}: status={rec.get('status')} score={rec.get('score')} "
                f"elapsed={rec.get('elapsed_s')}s",
                flush=True,
            )

    await asyncio.gather(*(
        _run_one(index, fixture_root, task)
        for index, (fixture_root, task) in enumerate(tasks)
    ))
    records = [records_by_index[index] for index in range(len(tasks))]
    meta["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    meta["task_count"] = len(records)
    meta["overall_score"] = round(sum(float(r.get("score") or 0.0) for r in records) / len(records), 3) if records else 0.0
    card = {"meta": meta, "tasks": records}
    summary = summarize_scorecard(card)
    meta["pass_rate"] = summary["overall"]["pass_rate"]
    meta["holdout_pass_rate"] = (summary["splits"].get("holdout") or {}).get("pass_rate")
    meta["failure_categories"] = summary["overall"]["failure_categories"]
    return card


async def main_async(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Run cross-domain quality suites")
    parser.add_argument("--label", default="")
    parser.add_argument("--tasks", default="", help="comma separated task ids")
    parser.add_argument("--splits", default="", help="comma separated splits (dev,holdout)")
    parser.add_argument("--out", default=str(BENCH_DIR / "results"))
    parser.add_argument("--keep-workspaces", action="store_true")
    parser.add_argument("--concurrency", type=int, default=1, help="parallel task count (default 1)")
    parser.add_argument("--dry-run", action="store_true", help="validate/select tasks without calling models")
    args = parser.parse_args(argv)

    report = validate_quality_suites()
    if not report["passed"]:
        for item in report["failures"]:
            print(f"QUALITY_EVAL_FAIL: {item}", file=sys.stderr)
        return 1
    wanted = {t.strip() for t in args.tasks.split(",") if t.strip()} or None
    splits = {s.strip() for s in args.splits.split(",") if s.strip()} or None
    tasks = load_quality_tasks(wanted=wanted, splits=splits)
    if not tasks:
        print("QUALITY_EVAL_FAIL: no tasks selected", file=sys.stderr)
        return 1
    if args.dry_run:
        holds = sum(1 for _, t in tasks if t.get("split") == "holdout")
        print(
            f"QUALITY_EVAL_DRY_RUN tasks={len(tasks)} holdout={holds} "
            f"domains={','.join(sorted({t['domain'] for _, t in tasks}))}"
        )
        return 0
    label = args.label or __version__
    card = await run_quality_eval(
        tasks, label=label, keep_workspaces=args.keep_workspaces, concurrency=args.concurrency,
    )
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    stamp = time.strftime("%Y%m%d_%H%M%S")
    json_path = out_dir / f"quality_{label}_{stamp}.json"
    md_path = out_dir / f"quality_{label}_{stamp}.md"
    json_path.write_text(json.dumps(card, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    md_path.write_text(render_markdown(summarize_scorecard(card)), encoding="utf-8")
    meta = card["meta"]
    print(
        f"[quality] overall={meta['overall_score']} pass_rate={meta['pass_rate']} "
        f"holdout={meta['holdout_pass_rate']} scorecard={json_path} report={md_path}",
        flush=True,
    )
    return 0


def main(argv: list[str] | None = None) -> int:
    return asyncio.run(main_async(argv))


if __name__ == "__main__":
    raise SystemExit(main())
