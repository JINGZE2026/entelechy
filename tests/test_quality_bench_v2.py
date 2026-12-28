"""E1/E4: 30-task quality suites, split metrics, failure taxonomy and reports."""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from benchmarks.capability_bench import score_task
from benchmarks.quality_eval import load_quality_tasks, main as quality_main, run_quality_eval
from benchmarks.quality_suites import validate_quality_suites
from benchmarks.scorecard_report import classify_failure, summarize_scorecard

ROOT = Path(__file__).resolve().parents[1]
QUALITY_FIXTURES = ROOT / "benchmarks" / "fixtures" / "quality_v1"


def test_quality_suites_expanded_to_30_with_holdout_split():
    report = validate_quality_suites()
    assert report["passed"] is True, report["failures"]
    assert report["suites"] == 5
    assert report["tasks"] == 30
    assert report["holdout_tasks"] == 10
    tasks = load_quality_tasks()
    assert len(tasks) == 30
    splits = {t["id"]: t["split"] for _, t in tasks}
    assert splits["doc_risk_register"] == "holdout"
    assert splits["data_inventory_report"] == "holdout"
    assert splits["coding_stats_extended"] == "holdout"
    assert splits["research_comparison"] == "holdout"
    assert splits["ppt_q4_team_plan"] == "holdout"
    assert splits["data_sales_report"] == "dev"


def test_quality_eval_dry_run_cli():
    proc = subprocess.run(
        [sys.executable, str(ROOT / "benchmarks" / "quality_eval.py"), "--dry-run"],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "tasks=30 holdout=10" in proc.stdout


def test_new_data_ground_truth_key_and_nested_research_fixture(tmp_path, monkeypatch):
    monkeypatch.setattr("benchmarks.capability_bench.FIXTURE_DIR", QUALITY_FIXTURES)
    (tmp_path / "inventory_report.md").write_text(
        "库存分析：总库存价值 11,740 元，SKU-B 与 SKU-D 低于补货阈值，建议尽快补货。" * 12,
        encoding="utf-8",
    )
    (tmp_path / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 16)
    checks = score_task(
        {
            "id": "data_inventory_report", "domain": "data",
            "checks": {
                "deliverable_ext": [".md"], "require_png": True,
                "ground_truth": "inventory_ground_truth.json",
                "ground_truth_key": "total_inventory_value",
                "total_revenue_tolerance": 0.02,
                "must_mention": ["SKU-B", "SKU-D", "补货"], "min_chars": 350,
            },
        },
        tmp_path, {"inventory.csv"},
    )
    assert all(c["passed"] for c in checks), checks

    # nested fixture directory is copied with parents in run_task
    from benchmarks.capability_bench import run_task
    import asyncio

    async def fake_factory_never_called():
        raise AssertionError("not used")

    # Verify copy logic path indirectly by scoring a nested-source report
    ws = tmp_path / "research_ws"
    (ws / "research_sources").mkdir(parents=True)
    shutil.copy2(QUALITY_FIXTURES / "research_sources" / "rag_notes.md", ws / "research_sources" / "rag_notes.md")
    sections = "\n\n".join(
        f"## {name}\n\n{'RAG 系统分析 [1][2][3][4] 内容。' * 40}"
        for name in ("技术演进", "代表性系统", "评测方法", "开放问题")
    )
    links = "\n".join(f"[{i}] https://example.com/{i}" for i in range(1, 4))
    (ws / "report.md").write_text(sections + "\n\n## 参考\n" + links, encoding="utf-8")
    checks = score_task(
        {
            "id": "research_rag_sources", "domain": "research",
            "checks": {
                "deliverable_ext": [".md"], "min_chars": 900,
                "min_citation_markers": 4, "min_sections": 4, "min_reference_links": 3,
            },
        },
        ws, {"research_sources/rag_notes.md"},
    )
    assert all(c["passed"] for c in checks), checks


def test_new_coding_probes_run(tmp_path, monkeypatch):
    monkeypatch.setattr("benchmarks.capability_bench.FIXTURE_DIR", QUALITY_FIXTURES)
    for task_id, files, probe in [
        (
            "coding_fix_and_add_ops",
            {
                "coding_calc/calc.py": (
                    "def add(a, b):\n    return a + b\n\n"
                    "def subtract(a, b):\n    return a - b\n\n"
                    "def multiply(a, b):\n    return a * b\n"
                )
            },
            "python -c \"import sys; sys.path.insert(0, 'coding_calc'); from calc import add, subtract, multiply; assert add(2,3)==5; assert subtract(5,2)==3; assert multiply(3,4)==12\"",
        ),
        (
            "coding_safe_divide",
            {
                "coding_calc/calc.py": (
                    "def add(a, b):\n    return a + b\n\n"
                    "def safe_divide(a, b):\n    if b == 0:\n        raise ValueError('zero')\n    return a / b\n"
                )
            },
            "python -c \"import sys; sys.path.insert(0, 'coding_calc'); import pytest; from calc import safe_divide; assert safe_divide(6,3)==2; pytest.raises(ValueError, safe_divide, 1, 0)\"",
        ),
    ]:
        ws = tmp_path / task_id
        ws.mkdir()
        shutil.copytree(QUALITY_FIXTURES / "coding_calc", ws / "coding_calc")
        for rel, content in files.items():
            (ws / rel).write_text(content, encoding="utf-8")
        task = next(t for _, t in load_quality_tasks(wanted={task_id}))
        checks = score_task(task, ws, {"coding_calc"})
        failed = [c for c in checks if not c["passed"]]
        assert not failed, failed


@pytest.mark.asyncio
async def test_quality_eval_runner_aggregates_splits():
    tasks = load_quality_tasks(wanted={"doc_project_plan", "data_inventory_report"})[:2]

    async def fake_runner(task, label, keep):
        return {
            "id": task["id"],
            "domain": task["domain"],
            "status": "succeeded" if task["split"] == "dev" else "timeout",
            "error": None if task["split"] == "dev" else "task exceeded 10s",
            "elapsed_s": 12.5 if task["split"] == "dev" else 30.0,
            "cost_usd": 0.01,
            "total_tokens": 1000,
            "approval_interventions": 1,
            "checks": [], "checks_passed": 1, "checks_total": 1,
            "score": 1.0 if task["split"] == "dev" else 0.5,
        }

    card = await run_quality_eval(tasks, label="unit", runner=fake_runner)
    meta = card["meta"]
    assert meta["task_count"] == 2
    assert meta["pass_rate"] == 0.5
    assert meta["holdout_pass_rate"] == 0.0
    assert meta["failure_categories"] == {"timeout": 1}
    assert {t["split"] for t in card["tasks"]} == {"dev", "holdout"}


def test_failure_taxonomy_and_scorecard_report(capsys, tmp_path):
    assert classify_failure({"status": "succeeded", "score": 1.0}) == "passed"
    assert classify_failure({"status": "succeeded", "score": 0.5}) == "quality_gap"
    assert classify_failure({"status": "timeout", "error": "task exceeded 2400s"}) == "timeout"
    assert classify_failure({"status": "budget_exceeded", "error": "budget_exceeded: max_iterations reached"}) == "budget_limit"
    assert classify_failure({"status": "failed", "error": "approval denied by user"}) == "policy_approval"
    assert classify_failure({"status": "failed", "error": "HTTP 429 rate limit"}) == "model_gateway"
    assert classify_failure({"status": "failed", "error": "tool shell failed"}) == "tool_execution"

    card = {
        "meta": {"label": "unit", "suite": "quality-v1-30", "version": "1.29.0", "git_commit": "abc"},
        "tasks": [
            {"id": "a", "domain": "data", "split": "dev", "status": "succeeded", "score": 1.0,
             "elapsed_s": 10, "cost_usd": 0.02, "total_tokens": 2000, "approval_interventions": 2},
            {"id": "b", "domain": "data", "split": "holdout", "status": "timeout",
             "error": "task exceeded 10s", "score": 0.0, "elapsed_s": 30, "cost_usd": 0.0,
             "total_tokens": 500, "approval_interventions": 0},
            {"id": "c", "domain": "coding", "split": "holdout", "status": "succeeded",
             "score": 0.5, "elapsed_s": 20, "cost_usd": 0.01, "total_tokens": 1000, "approval_interventions": 1},
            {"id": "d", "domain": "coding", "split": "dev", "status": "budget_exceeded",
             "error": "budget_exceeded: max_iterations reached (30/30)", "score": 0.8,
             "elapsed_s": 40, "cost_usd": 0.0, "total_tokens": 800, "approval_interventions": 3},
        ],
    }
    summary = summarize_scorecard(card)
    overall = summary["overall"]
    assert overall["tasks"] == 4 and overall["passed"] == 1
    assert overall["pass_rate"] == 0.25
    assert overall["failure_categories"] == {"timeout": 1, "quality_gap": 1, "budget_limit": 1}
    assert overall["p50_elapsed_s"] == 25.0
    assert summary["splits"]["holdout"]["tasks"] == 2
    assert summary["domains"]["data"]["passed"] == 1

    path = tmp_path / "card.json"
    path.write_text(json.dumps(card, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run(
        [sys.executable, str(ROOT / "benchmarks" / "scorecard_report.py"), "--input", str(path)],
        cwd=ROOT, capture_output=True, text=True,
    )
    assert proc.returncode == 0, proc.stderr
    assert "# Benchmark Scorecard — unit" in proc.stdout
    assert "Failure categories" in proc.stdout
    assert "By split" in proc.stdout


def test_numeric_mentions_and_unit_scaling():
    from benchmarks.capability_bench import _mention_hit, _numbers, score_task

    assert _mention_hit("本季度营收 4860 万元", "4,860")
    assert _mention_hit("续费率 91.2%", "91.2")
    assert not _mention_hit("无相关数据", "4,860")
    nums = _numbers("总营收约 1,292.87 万元，合计 12,928,714.54 元")
    assert any(abs(v - 12_928_714.54) <= 12_928_714.54 * 0.02 for v in nums)

    import tempfile
    from pathlib import Path as _Path
    with tempfile.TemporaryDirectory() as td:
        ws = _Path(td)
        (ws / "report.md").write_text("本季度总营收约 1,292.87 万元，趋势稳定。" * 30, encoding="utf-8")
        (ws / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 8)
        checks = score_task(
            {"id": "t", "domain": "data", "checks": {
                "deliverable_ext": [".md"], "require_png": True,
                "ground_truth": "sales_ground_truth.json",
                "must_mention": ["2025-07"], "total_revenue_tolerance": 0.02,
            }},
            ws, set(), fixture_dir=QUALITY_FIXTURES,
        )
        passed = {c["check"]: c["passed"] for c in checks}
        assert passed["total_revenue"] is True


def test_pptx_compare_layout_accepts_dict_shape():
    import asyncio
    from entelechy.tools.document_gen import make_pptx

    result = asyncio.run(make_pptx(
        title="对比测试",
        slides=[{
            "title": "方案对比", "layout": "compare",
            "col_a": "方案A", "col_b": "方案B",
            "compare": {"rows": [{"feature": "成本", "a": "低", "b": "高"},
                                  {"feature": "速度", "a": "快", "b": "慢"}]},
        }],
    ))
    assert result.get("success") is True, result
    assert result.get("slide_count") == 2


def test_file_tool_errors_are_actionable(tmp_path):
    import asyncio
    from entelechy.tools.file_tools import analyze_spreadsheet, read_file

    ws = tmp_path / "ws"
    ws.mkdir()
    (ws / "a.txt").write_text("hi", encoding="utf-8")
    ctx = {"workspace": str(ws)}

    dir_res = asyncio.run(read_file(str(ws), context=ctx))
    assert dir_res["success"] is False and "目录" in dir_res["error"]
    outside = tmp_path / "outside.csv"
    outside.write_text("a,b\n1,2\n", encoding="utf-8")
    out_res = asyncio.run(analyze_spreadsheet(str(outside), context=ctx))
    assert out_res["success"] is False and "工作区相对路径" in out_res["error"]
