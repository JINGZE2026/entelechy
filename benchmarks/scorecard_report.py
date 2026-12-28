"""Scorecard summary: pass rate, failure taxonomy, latency/cost percentiles.

Reads the JSON scorecards produced by ``benchmarks/capability_bench.py`` or
``benchmarks/quality_eval.py`` and emits a deterministic JSON summary plus a
Markdown report suitable for CI artifacts and release notes.
"""
from __future__ import annotations

import argparse
import json
import math
import sys
from collections import Counter
from pathlib import Path
from statistics import mean
from typing import Any

PASS_SCORE = 0.8


def _percentile(values: list[float], pct: float) -> float | None:
    vals = sorted(float(v) for v in values if v is not None and math.isfinite(float(v)))
    if not vals:
        return None
    if len(vals) == 1:
        return round(vals[0], 3)
    rank = (len(vals) - 1) * pct / 100.0
    lo = int(math.floor(rank))
    hi = int(math.ceil(rank))
    if lo == hi:
        return round(vals[lo], 3)
    weight = rank - lo
    return round(vals[lo] * (1 - weight) + vals[hi] * weight, 3)


def classify_failure(record: dict[str, Any]) -> str:
    """Deterministic failure taxonomy for a task record."""
    status = str(record.get("status") or "").strip().lower()
    error = str(record.get("error") or "").lower()
    text = f"{status} {error}"
    score = record.get("score")
    if status == "succeeded":
        try:
            if score is not None and float(score) < PASS_SCORE:
                return "quality_gap"
        except (TypeError, ValueError):
            return "quality_gap"
        return "passed"
    if "budget_exceeded" in text or "max_iterations" in text or "max_tool_calls" in text:
        return "budget_limit"
    if "timeout" in text or "timed out" in text:
        return "timeout"
    if any(k in text for k in ("approval", "permission", "denied", "policy", "sandbox", "forbidden")):
        return "policy_approval"
    if any(k in text for k in ("rate limit", "429", "gateway", "llm", "connection", "network")):
        return "model_gateway"
    if any(k in text for k in ("tool", "command", "no such file", "file not found", "shell")):
        return "tool_execution"
    if status in ("failed", "error", "cancelled"):
        return "runtime_error"
    return "unknown"


def _group_stats(tasks: list[dict[str, Any]]) -> dict[str, Any]:
    scores = [float(t["score"]) for t in tasks if isinstance(t.get("score"), (int, float))]
    elapsed = [float(t["elapsed_s"]) for t in tasks if isinstance(t.get("elapsed_s"), (int, float))]
    costs = [float(t["cost_usd"]) for t in tasks if isinstance(t.get("cost_usd"), (int, float))]
    tokens = [float(t["total_tokens"]) for t in tasks if isinstance(t.get("total_tokens"), (int, float))]
    interventions = [float(t.get("approval_interventions") or 0) for t in tasks]
    cache_hit = sum(int(t.get("cache_hit_tokens") or 0) for t in tasks)
    cache_miss = sum(int(t.get("cache_miss_tokens") or 0) for t in tasks)
    cache_denom = cache_hit + cache_miss
    passed = sum(1 for t in tasks if (t.get("failure_category") or classify_failure(t)) == "passed")
    total = len(tasks)
    return {
        "tasks": total,
        "passed": passed,
        "pass_rate": round(passed / total, 4) if total else 0.0,
        "avg_score": round(mean(scores), 4) if scores else None,
        "p50_elapsed_s": _percentile(elapsed, 50),
        "p95_elapsed_s": _percentile(elapsed, 95),
        "avg_cost_usd": round(mean(costs), 6) if costs else 0.0,
        "total_cost_usd": round(sum(costs), 6),
        "avg_tokens": round(mean(tokens), 1) if tokens else 0.0,
        "avg_interventions": round(mean(interventions), 2) if interventions else 0.0,
        "cache_hit_tokens": cache_hit,
        "cache_miss_tokens": cache_miss,
        "cache_hit_rate": round(cache_hit / cache_denom, 4) if cache_denom else 0.0,
    }


def summarize_scorecard(card: dict[str, Any]) -> dict[str, Any]:
    meta = card.get("meta") if isinstance(card.get("meta"), dict) else {}
    tasks_raw = card.get("tasks")
    tasks = [t for t in tasks_raw if isinstance(t, dict)] if isinstance(tasks_raw, list) else []
    enriched: list[dict[str, Any]] = []
    for task in tasks:
        item = dict(task)
        item["failure_category"] = str(
            task.get("failure_category") or classify_failure(task)
        )
        item["split"] = str(task.get("split") or "dev")
        enriched.append(item)

    overall = _group_stats(enriched)
    overall["total_tokens"] = round(
        sum(float(t.get("total_tokens") or 0) for t in enriched if isinstance(t.get("total_tokens"), (int, float))),
        1,
    )
    overall["status_counts"] = dict(Counter(str(t.get("status") or "unknown") for t in enriched))
    overall["failure_categories"] = dict(
        Counter(t["failure_category"] for t in enriched if t["failure_category"] != "passed")
    )
    domains: dict[str, Any] = {}
    for domain in sorted({str(t.get("domain") or "unknown") for t in enriched}):
        domains[domain] = _group_stats([t for t in enriched if str(t.get("domain") or "unknown") == domain])
    splits: dict[str, Any] = {}
    for split in sorted({t["split"] for t in enriched}):
        splits[split] = _group_stats([t for t in enriched if t["split"] == split])
    failing = [
        {
            "id": t.get("id"),
            "domain": t.get("domain"),
            "split": t.get("split"),
            "status": t.get("status"),
            "score": t.get("score"),
            "failure_category": t["failure_category"],
            "elapsed_s": t.get("elapsed_s"),
            "error": (str(t.get("error") or ""))[:200],
        }
        for t in enriched
        if t["failure_category"] != "passed"
    ]
    slowest = sorted(
        (
            {
                "id": t.get("id"),
                "domain": t.get("domain"),
                "elapsed_s": t.get("elapsed_s"),
                "cost_usd": t.get("cost_usd"),
                "tokens": t.get("total_tokens"),
                "score": t.get("score"),
            }
            for t in enriched
            if isinstance(t.get("elapsed_s"), (int, float))
        ),
        key=lambda item: item["elapsed_s"],
        reverse=True,
    )[:5]
    return {
        "meta": meta,
        "overall": overall,
        "domains": domains,
        "splits": splits,
        "failing_tasks": failing,
        "slowest_tasks": slowest,
    }


def _fmt(value: Any, digits: int = 3) -> str:
    if value is None:
        return "—"
    if isinstance(value, float):
        return f"{value:.{digits}f}".rstrip("0").rstrip(".")
    return str(value)


def render_markdown(summary: dict[str, Any]) -> str:
    meta = summary.get("meta") or {}
    overall = summary.get("overall") or {}
    lines = [
        f"# Benchmark Scorecard — {meta.get('label', 'unknown')}",
        "",
        f"- suite: `{meta.get('suite', '—')}`",
        f"- version: `{meta.get('version', '—')}` · commit: `{meta.get('git_commit', '—')}`",
        f"- model: `{meta.get('provider', '—')}/{meta.get('model', '—')}`",
        f"- window: {meta.get('started_at', '—')} → {meta.get('finished_at', '—')}",
        "",
        "## Overall",
        "",
        "| Metric | Value |",
        "| --- | ---: |",
        f"| Tasks | {overall.get('tasks', 0)} |",
        f"| Passed (status=succeeded & score≥{PASS_SCORE}) | {overall.get('passed', 0)} |",
        f"| Pass rate | {_fmt(overall.get('pass_rate'))} |",
        f"| Avg rubric score | {_fmt(overall.get('avg_score'))} |",
        f"| p50 elapsed (s) | {_fmt(overall.get('p50_elapsed_s'), 1)} |",
        f"| p95 elapsed (s) | {_fmt(overall.get('p95_elapsed_s'), 1)} |",
        f"| Total cost (USD) | {_fmt(overall.get('total_cost_usd'), 4)} |",
        f"| Avg cost (USD) | {_fmt(overall.get('avg_cost_usd'), 4)} |",
        f"| Avg tokens | {_fmt(overall.get('avg_tokens'), 1)} |",
        f"| Cache hit rate | {_fmt((overall.get('cache_hit_rate') or 0) * 100, 1)}% ({overall.get('cache_hit_tokens', 0)} / {overall.get('cache_hit_tokens', 0) + overall.get('cache_miss_tokens', 0)}) |",
        f"| Avg approval interventions | {_fmt(overall.get('avg_interventions'), 2)} |",
        f"| Failure categories | `{json.dumps(overall.get('failure_categories') or {}, ensure_ascii=False)}` |",
        "",
        "## By domain",
        "",
        "| Domain | Tasks | Passed | Pass rate | Avg score | p50 s | p95 s | Avg cost | Avg tokens |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for domain, stats in (summary.get("domains") or {}).items():
        lines.append(
            f"| {domain} | {stats['tasks']} | {stats['passed']} | {_fmt(stats['pass_rate'])} | "
            f"{_fmt(stats['avg_score'])} | {_fmt(stats['p50_elapsed_s'], 1)} | "
            f"{_fmt(stats['p95_elapsed_s'], 1)} | {_fmt(stats['avg_cost_usd'], 4)} | "
            f"{_fmt(stats['avg_tokens'], 1)} |"
        )
    lines += [
        "",
        "## By split",
        "",
        "| Split | Tasks | Passed | Pass rate | Avg score | p50 s | p95 s |",
        "| --- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for split, stats in (summary.get("splits") or {}).items():
        lines.append(
            f"| {split} | {stats['tasks']} | {stats['passed']} | {_fmt(stats['pass_rate'])} | "
            f"{_fmt(stats['avg_score'])} | {_fmt(stats['p50_elapsed_s'], 1)} | "
            f"{_fmt(stats['p95_elapsed_s'], 1)} |"
        )
    failing = summary.get("failing_tasks") or []
    lines += ["", "## Failing / partial tasks", ""]
    if not failing:
        lines.append("- None")
    else:
        lines += [
            "| Task | Domain | Split | Status | Score | Category | Elapsed s |",
            "| --- | --- | --- | --- | ---: | --- | ---: |",
        ]
        for item in failing:
            lines.append(
                f"| {item.get('id')} | {item.get('domain')} | {item.get('split')} | "
                f"{item.get('status')} | {_fmt(item.get('score'))} | "
                f"{item.get('failure_category')} | {_fmt(item.get('elapsed_s'), 1)} |"
            )
    slowest = summary.get("slowest_tasks") or []
    if slowest:
        lines += [
            "",
            "## Slowest tasks",
            "",
            "| Task | Domain | Elapsed s | Score | Cost USD | Tokens |",
            "| --- | --- | ---: | ---: | ---: | ---: |",
        ]
        for item in slowest:
            lines.append(
                f"| {item.get('id')} | {item.get('domain')} | {_fmt(item.get('elapsed_s'), 1)} | "
                f"{_fmt(item.get('score'))} | {_fmt(item.get('cost_usd'), 4)} | {_fmt(item.get('tokens'), 1)} |"
            )
    lines.append("")
    return "\n".join(lines)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Summarize a benchmark scorecard")
    parser.add_argument("--input", required=True, help="scorecard JSON path")
    parser.add_argument("--json-out", default="", help="optional summary JSON path")
    parser.add_argument("--md-out", default="", help="optional Markdown report path")
    parser.add_argument("--json", action="store_true", help="print JSON summary instead of Markdown")
    args = parser.parse_args(argv)
    card = json.loads(Path(args.input).read_text(encoding="utf-8"))
    summary = summarize_scorecard(card)
    markdown = render_markdown(summary)
    if args.json_out:
        Path(args.json_out).write_text(json.dumps(summary, ensure_ascii=False, indent=2) + "\n", encoding="utf-8")
    if args.md_out:
        Path(args.md_out).write_text(markdown, encoding="utf-8")
    if args.json:
        print(json.dumps(summary, ensure_ascii=False, indent=2))
    else:
        print(markdown)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
