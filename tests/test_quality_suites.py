"""P3: golden quality suites integrity + deterministic domain scoring."""
from __future__ import annotations

import json
import shutil
from pathlib import Path

import pytest

from benchmarks.capability_bench import FIXTURE_DIR as CAP_FIXTURE_DIR
from benchmarks.capability_bench import score_task
from benchmarks.eval_gate import evaluate_gate
from benchmarks.quality_suites import (
    REQUIRED_DOMAINS,
    validate_quality_suites,
    validate_suite_file,
)

ROOT = Path(__file__).resolve().parents[1]
QUALITY_FIXTURES = ROOT / "benchmarks" / "fixtures" / "quality_v1"


def test_quality_suites_cover_required_domains_and_fixtures():
    report = validate_quality_suites()
    assert report["passed"] is True, report["failures"]
    assert report["suites"] >= 4
    assert report["tasks"] >= 8
    assert set(REQUIRED_DOMAINS) <= set(report["domains"])
    gate = evaluate_gate(check_quality_suites=True)
    assert gate["passed"] is True
    assert gate["quality_suites"]["passed"] is True


def test_validator_rejects_duplicate_ids_unknown_checks_and_missing_fixtures(tmp_path):
    bad = tmp_path / "bad_suite.json"
    bad.write_text(json.dumps({
        "suite": "bad",
        "domain": "coding",
        "fixtures_dir": str(QUALITY_FIXTURES),
        "tasks": [
            {"id": "x", "domain": "coding", "task": "这是一个足够长的任务描述用于校验", "fixtures": ["missing_dir"], "checks": {"nope": 1}},
            {"id": "x", "domain": "data", "task": "short", "checks": {}},
        ],
    }, ensure_ascii=False), encoding="utf-8")
    info, problems = validate_suite_file(bad)
    assert info is not None
    text = "\n".join(problems)
    assert "duplicate task id" in text
    assert "unknown check key" in text
    assert "fixture not found" in text
    assert "domain" in text


def test_document_and_research_deterministic_scoring(tmp_path, monkeypatch):
    from docx import Document

    monkeypatch.setattr("benchmarks.capability_bench.FIXTURE_DIR", QUALITY_FIXTURES)

    # document
    doc = Document()
    for heading in ("项目背景", "项目目标", "实施计划", "里程碑", "风险与应对", "预算", "附录"):
        doc.add_heading(heading, level=1)
        doc.add_paragraph("这是文档正文，包含预算 120 万元与 6 名工程师。" * 15)
    for i in range(2):
        table = doc.add_table(rows=2, cols=2)
        table.cell(0, 0).text = f"表格{i + 1}"
        table.cell(1, 0).text = "120"
    doc.save(tmp_path / "plan.docx")
    checks = score_task(
        {
            "id": "doc_project_plan", "domain": "document",
            "checks": {
                "deliverable_ext": [".docx"],
                "docx_sections": ["项目背景", "项目目标", "实施计划", "里程碑", "风险与应对", "预算", "附录"],
                "min_chars": 1200, "min_tables": 2, "must_mention": ["120", "6"],
            },
        },
        tmp_path, set(),
    )
    assert all(c["passed"] for c in checks), checks

    # research
    sections = "\n\n".join(
        f"## {name}\n\n{('内容与证据分析。[1][2][3][4][5] ' * 30)}"
        for name in ("技术演进", "代表性方法", "评测基准", "开放问题")
    )
    links = "\n".join(f"[{i}] https://example.com/ref{i}" for i in range(1, 6))
    (tmp_path / "report.md").write_text(sections + "\n\n## 参考文献\n" + links, encoding="utf-8")
    checks = score_task(
        {
            "id": "research_rag_landscape", "domain": "research",
            "checks": {
                "deliverable_ext": [".md"], "min_chars": 1200,
                "min_citation_markers": 5, "min_sections": 4, "min_reference_links": 5,
            },
        },
        tmp_path, set(),
    )
    assert all(c["passed"] for c in checks), checks


def test_data_and_coding_deterministic_scoring(tmp_path, monkeypatch):
    monkeypatch.setattr("benchmarks.capability_bench.FIXTURE_DIR", QUALITY_FIXTURES)

    # data: report + png + ground-truth total
    shutil.copy2(QUALITY_FIXTURES / "sales.csv", tmp_path / "sales.csv")
    (tmp_path / "report.md").write_text(
        "分析报告：2025-07 华南 出现异常，华东 稳定增长。" * 20
        + "\n总营收 12,928,714.54 元。",
        encoding="utf-8",
    )
    (tmp_path / "chart.png").write_bytes(b"\x89PNG\r\n\x1a\n" + b"0" * 32)
    checks = score_task(
        {
            "id": "data_sales_report", "domain": "data",
            "checks": {
                "deliverable_ext": [".md"], "require_png": True,
                "ground_truth": "sales_ground_truth.json",
                "must_mention": ["2025-07", "华南", "华东"],
                "total_revenue_tolerance": 0.02, "min_chars": 100,
            },
        },
        tmp_path, {"sales.csv"},
    )
    assert all(c["passed"] for c in checks), checks

    # coding: fix fixture bug + add stats module; real pytest/probe subprocesses
    ws = tmp_path / "coding_ws"
    ws.mkdir()
    shutil.copytree(QUALITY_FIXTURES / "coding_calc", ws / "coding_calc")
    calc = ws / "coding_calc" / "calc.py"
    calc.write_text("def add(a, b):\n    return a + b\n", encoding="utf-8")
    checks = score_task(
        {
            "id": "coding_fix_add_bug", "domain": "coding",
            "checks": {
                "required_files": ["coding_calc/calc.py"],
                "must_contain": ["return a + b"],
                "test_command": "python -m pytest -q coding_calc",
            },
        },
        ws, {"coding_calc"},
    )
    assert all(c["passed"] for c in checks), checks

    stats = ws / "coding_calc" / "stats.py"
    stats.write_text(
        "def mean(values):\n    return sum(values) / len(values)\n\n"
        "def median(values):\n    s = sorted(values)\n    n = len(s)\n"
        "    mid = n // 2\n    return s[mid] if n % 2 else (s[mid - 1] + s[mid]) / 2\n",
        encoding="utf-8",
    )
    checks = score_task(
        {
            "id": "coding_add_stats_module", "domain": "coding",
            "checks": {
                "required_files": ["coding_calc/stats.py"],
                "must_contain": ["def mean", "def median"],
                "test_command": "python -m pytest -q coding_calc",
                "probe_command": "python -c \"import sys; sys.path.insert(0, 'coding_calc'); import stats; assert abs(stats.mean([1,2,3,4])-2.5)<1e-9; assert stats.median([3,1,2])==2; assert stats.median([1,2,3,4])==2.5\"",
            },
        },
        ws, {"coding_calc"},
    )
    assert all(c["passed"] for c in checks), checks
