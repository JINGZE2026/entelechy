"""Fixed office task catalog and deterministic M2 golden evaluation (W12).

The suite is intentionally small (12 fixed tasks) and clearly labelled as a
deterministic pipeline fixture — it is not a real-model benchmark.  Golden
evaluations exercise G04 (mixed attachments), G05 (cited generation + export)
and G06 (template partial edit without regression) and store verification
results separately from any explicit user acceptance.
"""
from __future__ import annotations

import hashlib
import shutil
import tempfile
import time
from pathlib import Path
from typing import Any

from entelechy.artifacts.edit import edit_artifact, export_artifact
from entelechy.artifacts.generate import generate_artifact
from entelechy.artifacts.model import resolve_generated_name, sha256_file
from entelechy.artifacts.store import ArtifactStore
from entelechy.artifacts.verifier import extract_artifact_content, verify_artifact_file
from entelechy.core.attachments import build_attachment_context, ingest_file

GOLDEN_DISCLAIMER = (
    "固定资料包上的确定性管线评测（G04/G05/G06），用于回归验证；不代表真实模型能力成绩"
)

CITATIONS = [
    "[1] 固定资料包-财务明细.xlsx",
    "[2] 固定资料包-市场简报.pdf",
]
KEY_NUMBERS = ["1280", "12%", "230", "600", "420"]
SOURCE_FACTS = "固定资料包 Q3 财务：营收 1280 万元，同比增长 12%，利润 230 万元，华东 600 万元，华北 420 万元。"

OFFICE_EVAL_TASKS: list[dict[str, Any]] = [
    {
        "id": "G04-A", "scenario": "G04", "title": "混合附件解析与来源追溯",
        "prompt": "解析固定资料包中的 PDF/DOCX/XLSX/PNG，提取关键数字并保留来源引用。",
        "materials": ["brief.pdf", "notes.docx", "finance.xlsx", "chart.png"],
        "expected": {"numbers": KEY_NUMBERS, "sources": ["page:1", "paragraph:1", "sheet:Finance", "image:1#metadata"]},
        "failure_categories": ["attachment_parse_failed", "attachment_source_missing", "attachment_content_missing"],
    },
    {
        "id": "G04-B", "scenario": "G04", "title": "扫描/损坏附件显式降级",
        "prompt": "损坏 PDF 与缺失 file_id 必须显式降级，不崩溃且不假设内容。",
        "materials": ["corrupt.pdf", "missing-file-id"],
        "expected": {"degraded_explicit": True},
        "failure_categories": ["attachment_parse_failed", "degrade_not_visible"],
    },
    {
        "id": "G04-C", "scenario": "G04", "title": "非视觉模型图片降级",
        "prompt": "切换到非视觉模型时图片以元数据/OCR 文本注入并标注 vision_degraded。",
        "materials": ["chart.png"],
        "expected": {"text": ["PCI-7331", "vision_degraded"]},
        "failure_categories": ["attachment_content_missing", "degrade_not_visible"],
    },
    {
        "id": "G04-D", "scenario": "G04", "title": "大附件上下文预算与按需检索",
        "prompt": "超预算资料应裁剪并记录省略分块，关键词可被检索命中。",
        "materials": ["long.docx"],
        "expected": {"omitted_chunks_gt": 0},
        "failure_categories": ["budget_not_enforced", "retrieval_miss"],
    },
    {
        "id": "G05-A", "scenario": "G05", "title": "研究资料到带引用 PPT",
        "prompt": "基于固定资料包生成带引用与关键数字的经营复盘 PPT。",
        "materials": ["brief.pdf", "finance.xlsx"],
        "expected": {"artifact_kind": "pptx", "citations": CITATIONS, "numbers": KEY_NUMBERS},
        "failure_categories": ["unreadable_file", "structure_mismatch", "missing_citation", "missing_number"],
    },
    {
        "id": "G05-B", "scenario": "G05", "title": "研究资料到带引用 DOCX",
        "prompt": "基于固定资料包生成带参考资料与数据表的季度研究报告 DOCX。",
        "materials": ["brief.pdf", "notes.docx", "finance.xlsx"],
        "expected": {"artifact_kind": "docx", "citations": CITATIONS, "numbers": KEY_NUMBERS},
        "failure_categories": ["unreadable_file", "structure_mismatch", "missing_section", "missing_citation", "missing_number"],
    },
    {
        "id": "G05-C", "scenario": "G05", "title": "导出文件可打开且与当前版本一致",
        "prompt": "将当前版本导出到本地文件并校验哈希一致。",
        "materials": ["brief.pdf", "finance.xlsx"],
        "expected": {"export_hash_match": True},
        "failure_categories": ["export_missing", "export_mismatch"],
    },
    {
        "id": "G05-D", "scenario": "G05", "title": "页数/章节约束与引用解析检查",
        "prompt": "校验页数、必需章节、未解析引用标记与关键数字。",
        "materials": ["brief.pdf", "finance.xlsx"],
        "expected": {"unresolved_citations": 0},
        "failure_categories": ["structure_mismatch", "unresolved_citation"],
    },
    {
        "id": "G06-A", "scenario": "G06", "title": "PPT 模板局部修改不破坏其他页",
        "prompt": "仅修改第 2 页的单个文本，其他幻灯片与形状保持不变并生成新版本。",
        "materials": ["brief.pdf", "finance.xlsx"],
        "expected": {"version_bump": True, "others_unchanged": True},
        "failure_categories": ["edit_version_missing", "edit_regression"],
    },
    {
        "id": "G06-B", "scenario": "G06", "title": "DOCX 模板局部修改保留表格与其他段落",
        "prompt": "仅替换目标段落文本，保留其余段落、表格与新版本 lineage。",
        "materials": ["notes.docx", "finance.xlsx"],
        "expected": {"version_bump": True, "tables_unchanged": True},
        "failure_categories": ["edit_version_missing", "edit_regression"],
    },
    {
        "id": "G06-C", "scenario": "G06", "title": "复杂编辑交接外部应用",
        "prompt": "局部修改不足以满足复杂编辑时，给出外部应用交接命令（dry-run）。",
        "materials": ["notes.docx"],
        "expected": {"handoff_available": True},
        "failure_categories": ["handoff_unavailable"],
    },
    {
        "id": "G06-D", "scenario": "G06", "title": "验证成功与用户接受严格隔离",
        "prompt": "验证通过记录 verified_success，用户未显式接受前 user_accepted 必须为空。",
        "materials": ["notes.docx"],
        "expected": {"isolation": True},
        "failure_categories": ["verification_not_recorded", "acceptance_conflation"],
    },
]


def get_office_eval_tasks() -> list[dict[str, Any]]:
    return [dict(task) for task in OFFICE_EVAL_TASKS]


def make_material_pack(directory: Path) -> dict[str, Path]:
    """Create the deterministic fixed material pack used by office evaluations."""
    directory.mkdir(parents=True, exist_ok=True)
    paths: dict[str, Path] = {}

    # PDF: two pages with keywords/numbers and source provenance.
    pdf_path = directory / "brief.pdf"
    try:
        import pymupdf

        doc = pymupdf.open()
        p1 = doc.new_page()
        p1.insert_text((72, 72), "市场简报：行业增速 12%，华东区域营收 600 万元。")
        p2 = doc.new_page()
        p2.insert_text((72, 72), "风险提示：回款周期拉长，需关注现金流。")
        doc.save(str(pdf_path))
        doc.close()
    except Exception:
        pdf_path.write_bytes(b"%PDF-1.4\n% fixed material placeholder\n")
    paths["brief.pdf"] = pdf_path

    # DOCX with paragraph + table
    docx_path = directory / "notes.docx"
    from docx import Document

    d = Document()
    d.add_paragraph("项目纪要：本季度利润 230 万元，同比增长 12%，回款周期拉长。")
    t = d.add_table(rows=2, cols=2)
    t.rows[0].cells[0].text = "事项"
    t.rows[0].cells[1].text = "负责人"
    t.rows[1].cells[0].text = "回款跟进"
    t.rows[1].cells[1].text = "财务组"
    d.save(str(docx_path))
    paths["notes.docx"] = docx_path

    # XLSX
    xlsx_path = directory / "finance.xlsx"
    import openpyxl

    wb = openpyxl.Workbook()
    ws = wb.active
    ws.title = "Finance"
    for row in [["指标", "数值"], ["营收", 1280], ["利润", 230], ["华东", 600], ["华北", 420]]:
        ws.append(row)
    wb.save(str(xlsx_path))
    paths["finance.xlsx"] = xlsx_path

    # PNG with embedded text metadata
    png_path = directory / "chart.png"
    from PIL import Image, PngImagePlugin

    img = Image.new("RGB", (32, 32), (30, 120, 190))
    info = PngImagePlugin.PngInfo()
    info.add_text("Description", "渠道截图 PCI-7331：华北区域 420 万元")
    img.save(str(png_path), pnginfo=info)
    paths["chart.png"] = png_path

    # Corrupt PDF for explicit degrade checks
    corrupt_path = directory / "corrupt.pdf"
    corrupt_path.write_bytes(b"%PDF-1.4 broken attachment payload")
    paths["corrupt.pdf"] = corrupt_path
    return paths


def _task_pass(task_id: str, scenario: str, checks: list[dict[str, Any]], failure_categories: list[str], **extra: Any) -> dict[str, Any]:
    failures = [c for c in checks if c.get("status") == "fail"]
    ok = not failures
    if ok:
        failure_categories = []
    return {
        "id": task_id,
        "scenario": scenario,
        "verdict": "pass" if ok else "fail",
        "verified_success": ok,
        "checks": checks,
        "failure_categories": failure_categories,
        **extra,
    }


def run_golden_evaluation(
    *,
    store: ArtifactStore | None = None,
    workdir: str | Path | None = None,
) -> dict[str, Any]:
    """Run deterministic G04/G05/G06 golden evaluations; never sets user_accepted."""
    started = time.time()
    store = store or ArtifactStore()
    root = Path(workdir) if workdir else Path(tempfile.mkdtemp(prefix="entelechy-office-eval-"))
    root.mkdir(parents=True, exist_ok=True)
    materials = make_material_pack(root / "materials")
    results: dict[str, Any] = {}

    # ---------------- G04: mixed attachments ----------------
    uploads = root / "uploads"
    uploads.mkdir(parents=True, exist_ok=True)
    ids = {}
    for idx, filename in enumerate(["brief.pdf", "notes.docx", "finance.xlsx", "chart.png"], start=1):
        fid = f"mat{idx:03d}"
        shutil.copy2(materials[filename], uploads / f"{fid}_{filename}")
        ids[filename] = fid
    g04_checks: list[dict[str, Any]] = []
    try:
        ctx = build_attachment_context(
            list(ids.values()), query="营收 利润 增长 华东 华北 PCI-7331",
            uploads_dir=uploads, budget_chars=12000, model="gpt-4o-mini", provider="openai",
        )
        failed = [m for m in ctx.manifests if m.status != "parsed"]
        g04_checks.append({
            "id": "parse_all", "status": "pass" if not failed else "fail",
            "detail": f"解析 {len(ctx.manifests) - len(failed)}/{len(ctx.manifests)}",
        })
        for keyword in ["1280", "12%", "230", "600", "420", "PCI-7331"]:
            present = keyword in ctx.text
            g04_checks.append({
                "id": f"content_{keyword}", "status": "pass" if present else "fail",
                "detail": f"{keyword} {'已' if present else '未'}进入模型上下文",
            })
        for ref in ["page:1", "paragraph:1", "sheet:Finance", "image:1#metadata"]:
            present = ref in ctx.text
            g04_checks.append({
                "id": f"source_{ref}", "status": "pass" if present else "fail",
                "detail": f"来源 {ref} {'可追溯' if present else '缺失'}",
            })
        untrusted_ok = '<attachments untrusted="true"' in ctx.text and "不可信" in ctx.text
        vision_ok = len(ctx.vision_blocks) == 1
        g04_checks.append({"id": "untrusted_marker", "status": "pass" if untrusted_ok else "fail", "detail": "untrusted 标记"})
        g04_checks.append({"id": "vision_block", "status": "pass" if vision_ok else "fail", "detail": f"vision blocks={len(ctx.vision_blocks)}"})
    except Exception as exc:
        g04_checks.append({"id": "pipeline", "status": "fail", "detail": f"{type(exc).__name__}: {exc}"})
    # Explicit degrade for corrupt file.
    corrupt_manifest = ingest_file(materials["corrupt.pdf"])
    degrade_ok = corrupt_manifest.status == "failed" and bool(corrupt_manifest.failure_reason)
    g04_checks.append({
        "id": "degrade_failed", "status": "pass" if degrade_ok else "fail",
        "detail": f"status={corrupt_manifest.status}",
    })
    results["G04"] = _task_pass(
        "G04", "G04", g04_checks,
        ["attachment_parse_failed", "attachment_source_missing", "attachment_content_missing", "degrade_not_visible"],
        artifacts=[],
    )

    # ---------------- G05: cited generation + export + verify ----------------
    g05_checks: list[dict[str, Any]] = []
    g05_artifacts: list[dict[str, Any]] = []
    g05_failures: list[str] = []
    try:
        export_dir = root / "exports"
        export_dir.mkdir(parents=True, exist_ok=True)
        # PPTX
        pptx_spec = {
            "title": "季度经营复盘",
            "subtitle": "固定资料包",
            "author": "经营分析组",
            "slides": [
                {"title": "核心结论", "bullets": ["营收 1280 万元，同比增长 12% [1]", "利润 230 万元 [1]"]},
                {
                    "title": "区域表现", "layout": "table",
                    "table": {"headers": ["区域", "收入"], "rows": [["华东", "600"], ["华北", "420"]]},
                    "citations": [CITATIONS[0]],
                },
                {"title": "风险与建议", "bullets": ["回款周期拉长 [2]", "聚焦高毛利产品 [2]"]},
            ],
            "citations": CITATIONS,
        }
        pptx_artifact = generate_artifact(
            "pptx", pptx_spec, template="briefing", store=store, source_run_id="golden_g05"
        )
        pptx_verify = verify_artifact_file(
            pptx_artifact["name"],
            constraints={
                "expected_slides": 5,
                "required_titles": ["核心结论", "区域表现", "风险与建议", "参考资料"],
            },
            expected_citations=CITATIONS,
            expected_numbers=KEY_NUMBERS,
            source_text=SOURCE_FACTS,
            strict_numbers=True,
        )
        store.record_verification(pptx_artifact["artifact_id"], pptx_verify)
        export_res = export_artifact(
            pptx_artifact["artifact_id"], target_dir=str(export_dir), filename="golden_review.pptx", store=store
        )
        export_verify = verify_artifact_file(
            pptx_artifact["name"], exported_path=export_res["path"]
        )
        g05_checks.extend([
            {"id": "pptx_verify", "status": "pass" if pptx_verify["verified_success"] else "fail", "detail": pptx_verify["verdict"], "result": pptx_verify},
            {"id": "pptx_export", "status": "pass" if export_verify["verified_success"] else "fail", "detail": export_verify["verdict"]},
        ])
        if not pptx_verify["verified_success"]:
            g05_failures.extend(pptx_verify["failure_categories"])
        if not export_verify["verified_success"]:
            g05_failures.extend(export_verify["failure_categories"])
        g05_artifacts.append(pptx_artifact["artifact_id"])

        # DOCX
        docx_spec = {
            "title": "季度经营研究报告",
            "author": "研究组",
            "sections": [
                {
                    "heading": "核心结论",
                    "paragraphs": ["营收 1280 万元，同比增长 12% [1]，利润 230 万元 [1]。"],
                    "bullets": ["回款周期拉长 [2]"],
                },
                {
                    "heading": "区域数据",
                    "table": {"headers": ["区域", "收入"], "rows": [["华东", "600"], ["华北", "420"]]},
                },
            ],
            "citations": CITATIONS,
        }
        docx_artifact = generate_artifact(
            "docx", docx_spec, template="report", store=store, source_run_id="golden_g05"
        )
        docx_verify = verify_artifact_file(
            docx_artifact["name"],
            constraints={
                "required_sections": ["核心结论", "区域数据", "参考资料"],
                "min_tables": 1,
                "min_paragraphs": 6,
            },
            expected_citations=CITATIONS,
            expected_numbers=KEY_NUMBERS,
            source_text=SOURCE_FACTS,
            strict_numbers=True,
        )
        store.record_verification(docx_artifact["artifact_id"], docx_verify)
        g05_checks.append({
            "id": "docx_verify", "status": "pass" if docx_verify["verified_success"] else "fail",
            "detail": docx_verify["verdict"], "result": docx_verify,
        })
        if not docx_verify["verified_success"]:
            g05_failures.extend(docx_verify["failure_categories"])
        g05_artifacts.append(docx_artifact["artifact_id"])
    except Exception as exc:
        g05_checks.append({"id": "pipeline", "status": "fail", "detail": f"{type(exc).__name__}: {exc}"})
    results["G05"] = _task_pass(
        "G05", "G05", g05_checks,
        sorted(set(g05_failures + ["unreadable_file", "structure_mismatch", "missing_section", "missing_citation", "missing_number", "export_mismatch"])),
        artifacts=g05_artifacts,
    )

    # ---------------- G06: template partial edit + regression ----------------
    g06_checks: list[dict[str, Any]] = []
    g06_artifacts: list[dict[str, Any]] = []
    g06_failures: list[str] = []
    try:
        # PPTX edit
        deck_spec = {
            "title": "模板局部修改验证",
            "slides": [
                {"title": "进展", "bullets": ["原始指标增长 15% [1]", "其他要点保持不变"]},
                {"title": "其他页", "bullets": ["本页内容不应被修改 [1]"]},
            ],
            "citations": CITATIONS,
        }
        deck = generate_artifact(
            "pptx", deck_spec, template="briefing", store=store, source_run_id="golden_g06"
        )
        old_deck_path = resolve_generated_name(deck["name"])
        old_deck_hash = sha256_file(old_deck_path)
        old_slides = extract_artifact_content(old_deck_path).get("slides", [])
        edited_deck = edit_artifact(
            deck["artifact_id"],
            {"operation": "replace_slide_text", "slide_index": 2, "find": "15%", "replace": "18%"},
            store=store,
        )
        new_deck_path = resolve_generated_name(edited_deck["name"])
        new_content = extract_artifact_content(new_deck_path)
        new_slides = new_content.get("slides", [])
        version_ok = edited_deck["latest_version"] == 2 and sha256_file(old_deck_path) == old_deck_hash
        others_ok = len(old_slides) == len(new_slides) and all(
            new_slides[i]["texts"] == old_slides[i]["texts"]
            for i in range(len(old_slides)) if i != 1
        )
        target_ok = "18%" in new_content.get("text", "") and "15%" not in new_slides[1]["texts"][0]
        deck_verify = verify_artifact_file(
            edited_deck["name"],
            constraints={"expected_slides": len(old_slides), "required_titles": ["进展", "其他页", "参考资料"]},
            expected_citations=CITATIONS,
            expected_numbers=["18%"],
        )
        store.record_verification(edited_deck["artifact_id"], deck_verify)
        g06_checks.append({"id": "pptx_version", "status": "pass" if version_ok else "fail", "detail": f"v{edited_deck['latest_version']}"})
        g06_checks.append({"id": "pptx_no_regression", "status": "pass" if others_ok and target_ok else "fail", "detail": f"slides={len(new_slides)}"})
        g06_checks.append({"id": "pptx_verify", "status": "pass" if deck_verify["verified_success"] else "fail", "detail": deck_verify["verdict"]})
        if not (version_ok and others_ok and target_ok):
            g06_failures.append("edit_regression")
        if not deck_verify["verified_success"]:
            g06_failures.extend(deck_verify["failure_categories"])
        g06_artifacts.append(edited_deck["artifact_id"])

        # DOCX edit
        memo_spec = {
            "title": "备忘录模板",
            "sections": [
                {"heading": "背景", "paragraphs": ["原始段落内容需要被替换。"]},
                {"heading": "数据", "table": {"headers": ["指标", "数值"], "rows": [["营收", "1280"]]}},
                {"heading": "结论", "paragraphs": ["保持不变的第二段。"]},
            ],
        }
        memo = generate_artifact(
            "docx", memo_spec, template="memo", store=store, source_run_id="golden_g06"
        )
        old_memo_path = resolve_generated_name(memo["name"])
        old_memo_hash = sha256_file(old_memo_path)
        old_memo_content = extract_artifact_content(old_memo_path)
        edited_memo = edit_artifact(
            memo["artifact_id"],
            {"operation": "replace_paragraph", "find": "原始段落内容", "text": "修改后的目标段落。"},
            store=store,
        )
        new_memo_content = extract_artifact_content(resolve_generated_name(edited_memo["name"]))
        old_paras = old_memo_content.get("paragraphs", [])
        new_paras = new_memo_content.get("paragraphs", [])
        changed = [i for i, (a, b) in enumerate(zip(old_paras, new_paras)) if a != b]
        memo_ok = (
            edited_memo["latest_version"] == 2
            and sha256_file(old_memo_path) == old_memo_hash
            and len(changed) == 1
            and "修改后的目标段落" in new_paras[changed[0]]
            and new_memo_content.get("tables") == old_memo_content.get("tables")
        )
        memo_verify = verify_artifact_file(
            edited_memo["name"],
            constraints={"required_sections": ["背景", "数据", "结论"], "min_tables": 1, "min_paragraphs": 5},
            expected_numbers=["1280"],
        )
        store.record_verification(edited_memo["artifact_id"], memo_verify)
        g06_checks.append({"id": "docx_edit_ok", "status": "pass" if memo_ok else "fail", "detail": f"changed={changed}"})
        g06_checks.append({"id": "docx_verify", "status": "pass" if memo_verify["verified_success"] else "fail", "detail": memo_verify["verdict"]})
        if not memo_ok:
            g06_failures.append("edit_regression")
        if not memo_verify["verified_success"]:
            g06_failures.extend(memo_verify["failure_categories"])
        # Explicit isolation: verification recorded, user acceptance untouched.
        detail = store.get_artifact(edited_memo["artifact_id"])
        isolation_ok = bool(detail.get("verified_success")) and detail.get("user_accepted") is None
        g06_checks.append({"id": "acceptance_isolation", "status": "pass" if isolation_ok else "fail", "detail": f"verified={detail.get('verified_success')} accepted={detail.get('user_accepted')}"})
        if not isolation_ok:
            g06_failures.append("acceptance_conflation")
        g06_artifacts.append(edited_memo["artifact_id"])
    except Exception as exc:
        g06_checks.append({"id": "pipeline", "status": "fail", "detail": f"{type(exc).__name__}: {exc}"})
    results["G06"] = _task_pass(
        "G06", "G06", g06_checks,
        sorted(set(g06_failures + ["edit_version_missing", "edit_regression", "acceptance_conflation"])),
        artifacts=g06_artifacts,
    )

    passed = sum(1 for r in results.values() if r["verified_success"])
    failed = len(results) - passed
    return {
        "suite": {"task_count": len(OFFICE_EVAL_TASKS), "tasks": get_office_eval_tasks()},
        "golden": results,
        "summary": {
            "total": len(results),
            "passed": passed,
            "failed": failed,
            "verified_success": failed == 0,
            "user_accepted": None,
            "duration_ms": round((time.time() - started) * 1000, 2),
        },
        "verified_success": failed == 0,
        "user_accepted": None,
        "failure_categories": sorted({c for r in results.values() for c in r["failure_categories"]}),
        "disclaimer": GOLDEN_DISCLAIMER,
    }
