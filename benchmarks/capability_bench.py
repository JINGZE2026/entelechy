"""Capability 五域基准驱动（native Runner，headless，确定性评分）。

对冻结套件 benchmarks/capability_suite_v1.json 的每个任务：
临时工作区 + 临时 RunStore db + 复制 fixtures，FULL_AUTO 自动放行并计数干预，
跑 NativeAgentRunner 到终态，然后按套件 checks 做确定性评分，输出 JSON 记分卡。

用法：
    .venv/bin/python benchmarks/capability_bench.py --label 1.0.3-baseline
    .venv/bin/python benchmarks/capability_bench.py --label 1.1.0 --tasks data_sales,app_todo

公平性约束：两个版本使用相同的 policy 覆盖（max_iterations=30 / max_tool_calls=60）、
相同套件与 fixtures、相同评分函数。评分只依赖真实产物文件，不依赖模型自述。
"""
from __future__ import annotations

import argparse
import asyncio
import json
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
from pathlib import Path
from typing import Any

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT))

from entelechy import __version__  # noqa: E402
from entelechy.config import AgentConfig  # noqa: E402
from entelechy.core.approval_service import ApprovalService  # noqa: E402
from entelechy.core.executor import Executor  # noqa: E402
from entelechy.core.permissions import PermissionManager, PermissionMode  # noqa: E402
from entelechy.core.run_store import RunStore  # noqa: E402
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner  # noqa: E402
from entelechy.core.runner_prompt import build_runner_system_prompt  # noqa: E402
from entelechy.models.llm_adapter import create_adapter  # noqa: E402
from entelechy.tools import register_builtin_tools  # noqa: E402
from entelechy.tools.registry import ToolRegistry  # noqa: E402

FIXTURE_DIR = REPO_ROOT / "benchmarks" / "fixtures" / "capability_v1"
TASK_TIMEOUT_S = 2400.0


# ---------------------------------------------------------------------------
# 评分 helpers（全部确定性，只看真实文件）
# ---------------------------------------------------------------------------

def _cjk_len(text: str) -> int:
    return len(re.sub(r"\s", "", text))


def _find_files(ws: Path, exts: list[str] | None = None, name: str | None = None) -> list[Path]:
    out = []
    for p in sorted(ws.rglob("*")):
        if not p.is_file():
            continue
        if name and p.name == name:
            out.append(p)
        elif exts and p.suffix.lower() in exts:
            out.append(p)
    return out


_NUMERIC_KW_RE = re.compile(r"^[\d,]+(?:\.\d+)?%?$")


def _mention_hit(text: str, keyword: str) -> bool:
    """Substring match; numeric keywords also ignore thousands commas/spaces."""
    if keyword in text:
        return True
    if _NUMERIC_KW_RE.match(str(keyword or "")):
        norm_kw = str(keyword).replace(",", "").replace(" ", "")
        norm_text = str(text).replace(",", "").replace(" ", "")
        return norm_kw in norm_text
    return False


def _numbers(text: str) -> list[float]:
    vals = []
    for m in re.finditer(r"(\d[\d,]*\.?\d*)\s*(亿|万)?", text):
        try:
            base = float(m.group(1).replace(",", ""))
            vals.append(base)
            unit = m.group(2)
            if unit == "万":
                vals.append(base * 10_000.0)
            elif unit == "亿":
                vals.append(base * 100_000_000.0)
        except ValueError:
            pass
    return vals


def _docx_text(path: Path) -> tuple[str, int]:
    from docx import Document

    doc = Document(str(path))
    parts = [p.text for p in doc.paragraphs]
    for table in doc.tables:
        for row in table.rows:
            parts.append(" ".join(c.text for c in row.cells))
    return "\n".join(parts), len(doc.tables)


def _pptx_stats(path: Path) -> dict[str, Any]:
    from pptx import Presentation

    prs = Presentation(str(path))
    texts: list[str] = []
    has_chart = has_table = has_picture = False
    for slide in prs.slides:
        for shape in slide.shapes:
            if shape.has_text_frame:
                texts.append(shape.text_frame.text)
            if getattr(shape, "has_chart", False):
                has_chart = True
            if getattr(shape, "has_table", False):
                has_table = True
            if shape.shape_type == 13:  # PICTURE
                has_picture = True
    return {
        "slides": len(prs.slides._sldIdLst),  # noqa: SLF001
        "text": "\n".join(texts),
        "has_chart": has_chart,
        "has_table": has_table,
        "has_picture": has_picture,
    }


def score_task(task: dict, ws: Path, fixtures: set[str], *, fixture_dir: Path | str | None = None) -> list[dict[str, Any]]:
    fixture_root = Path(fixture_dir) if fixture_dir is not None else FIXTURE_DIR
    checks = task.get("checks") or {}
    results: list[dict[str, Any]] = []

    def add(name: str, passed: bool, detail: str = "") -> None:
        results.append({"check": name, "passed": bool(passed), "detail": detail[:300]})

    exts = checks.get("deliverable_ext")
    candidates = [
        p for p in _find_files(ws, exts=exts, name=checks.get("deliverable_name"))
        if p.name not in fixtures
    ]
    if exts or checks.get("deliverable_name"):
        add("deliverable_exists", bool(candidates),
            "; ".join(str(p.relative_to(ws)) for p in candidates[:5]))
        if not candidates:
            return results
    main = max(candidates, key=lambda p: p.stat().st_size) if candidates else None
    if main is None and task["domain"] not in {"coding"}:
        return results

    if task["domain"] == "research":
        text = main.read_text(encoding="utf-8", errors="replace")
        add("min_chars", _cjk_len(text) >= checks.get("min_chars", 0), f"chars={_cjk_len(text)}")
        markers = re.findall(r"\[\d+\]", text)
        add("min_citation_markers", len(markers) >= checks.get("min_citation_markers", 0),
            f"markers={len(markers)}")
        sections = re.findall(r"^#{1,3} \S", text, re.MULTILINE)
        add("min_sections", len(sections) >= checks.get("min_sections", 0), f"sections={len(sections)}")
        links = set(re.findall(r"https?://[^\s)\]>]+", text))
        add("min_reference_links", len(links) >= checks.get("min_reference_links", 0),
            f"links={len(links)}")
    elif task["domain"] == "data":
        text = main.read_text(encoding="utf-8", errors="replace")
        pngs = [p for p in _find_files(ws, exts=[".png"]) if p.name not in fixtures]
        if checks.get("require_png"):
            add("png_exists", bool(pngs), "; ".join(p.name for p in pngs[:3]))
        for kw in checks.get("must_mention", []):
            add(f"mention:{kw}", _mention_hit(text, kw))
        if checks.get("min_chars"):
            add("min_chars", _cjk_len(text) >= checks.get("min_chars", 0), f"chars={_cjk_len(text)}")
        gt_path = fixture_root / checks.get("ground_truth", "")
        if gt_path.is_file():
            gt = json.loads(gt_path.read_text(encoding="utf-8"))
            tol = checks.get("total_revenue_tolerance", 0.02)
            gt_key = str(checks.get("ground_truth_key") or "total_revenue")
            target = gt.get(gt_key)
            if target is not None:
                hit = any(abs(v - float(target)) <= abs(float(target)) * tol for v in _numbers(text))
                add(gt_key, hit, f"target={target}")
    elif task["domain"] == "app":
        text = main.read_text(encoding="utf-8", errors="replace").lower()
        for kw in checks.get("must_contain", []):
            add(f"contain:{kw}", kw.lower() in text)
        for group in checks.get("feature_keywords", []):
            hit = any(kw.lower() in text for kw in group)
            add(f"feature:{group[0]}", hit)
    elif task["domain"] == "paper":
        text, n_tables = _docx_text(main)
        for sec in checks.get("docx_sections", []):
            add(f"section:{sec}", sec in text)
        add("min_chars", _cjk_len(text) >= checks.get("min_chars", 0), f"chars={_cjk_len(text)}")
        ref_idx = text.rfind("参考文献")
        ref_text = text[ref_idx:] if ref_idx >= 0 else ""
        refs = re.findall(r"(?:^|\n)\s*(?:\[\d+\]|\d+[.、])\s*\S", ref_text)
        add("min_references", len(refs) >= checks.get("min_references", 0), f"refs={len(refs)}")
        if checks.get("require_table"):
            add("has_table", n_tables >= 1, f"tables={n_tables}")
    elif task["domain"] == "ppt":
        stats = _pptx_stats(main)
        add("slide_range", checks.get("min_slides", 0) <= stats["slides"] <= checks.get("max_slides", 99),
            f"slides={stats['slides']}")
        for kw in checks.get("must_mention", []):
            add(f"mention:{kw}", _mention_hit(stats["text"], kw))
        if checks.get("require_chart_or_table"):
            add("chart_or_table", stats["has_chart"] or stats["has_table"] or stats["has_picture"],
                f"chart={stats['has_chart']} table={stats['has_table']} picture={stats['has_picture']}")
    elif task["domain"] == "document":
        text, n_tables = _docx_text(main)
        for sec in checks.get("docx_sections", []):
            add(f"section:{sec}", sec in text)
        if checks.get("min_chars"):
            add("min_chars", _cjk_len(text) >= checks.get("min_chars", 0), f"chars={_cjk_len(text)}")
        if checks.get("min_tables"):
            add("min_tables", n_tables >= checks.get("min_tables", 1), f"tables={n_tables}")
        for kw in checks.get("must_mention", []):
            add(f"mention:{kw}", _mention_hit(text, kw))
    elif task["domain"] == "coding":
        for rel in checks.get("required_files", []):
            add(f"file:{rel}", (ws / rel).is_file())
        py_text = "\n".join(
            p.read_text(encoding="utf-8", errors="replace")
            for p in sorted(ws.rglob("*.py"))
            if "__pycache__" not in p.parts and ".venv" not in p.parts
        )
        for token in checks.get("must_contain", []):
            add(f"contain:{token}", token in py_text)
        for key in ("test_command", "probe_command"):
            cmd = checks.get(key)
            if not cmd:
                continue
            cmd = str(cmd).replace("{python}", sys.executable)
            argv = shlex.split(cmd)
            if argv and argv[0] == "python":
                argv[0] = sys.executable
            try:
                proc = subprocess.run(
                    argv, cwd=str(ws), capture_output=True, text=True, timeout=180, check=False,
                )
                add(key, proc.returncode == 0, (proc.stdout + "\n" + proc.stderr)[-220:])
            except Exception as exc:  # noqa: BLE001
                add(key, False, f"{type(exc).__name__}: {exc}")
    return results


# ---------------------------------------------------------------------------
# 单任务执行
# ---------------------------------------------------------------------------

async def run_task(task: dict, label: str, keep: bool, *, fixture_dir: Path | str | None = None) -> dict[str, Any]:
    fixture_root = Path(fixture_dir) if fixture_dir is not None else FIXTURE_DIR
    root = Path(tempfile.mkdtemp(prefix=f"capbench_{task['id']}_"))
    ws = root / "workspace"
    ws.mkdir()
    fixtures = set(task.get("fixtures") or [])
    for name in fixtures:
        src = fixture_root / name
        dst = ws / name
        dst.parent.mkdir(parents=True, exist_ok=True)
        if src.is_dir():
            shutil.copytree(src, dst)
        else:
            shutil.copy2(src, dst)

    config = AgentConfig.load_default()
    config.workspace = str(ws)
    config.memory.db_path = str(root / "memory.db")
    registry = ToolRegistry(config.tools)
    register_builtin_tools(registry)
    executor = Executor(registry, config)
    executor.set_permission_manager(PermissionManager(mode=PermissionMode.FULL_AUTO, workspace=str(ws)))

    async def _approve(tool_name: str, arguments: dict) -> bool:
        return True

    executor.set_confirm_callback(_approve)

    policy = AgentRuntimePolicy.from_config(config)
    policy.max_iterations = 30
    policy.max_tool_calls = 60

    store = RunStore(str(root / "runs.db"))
    events: list[dict] = []
    session_id = f"capbench_{label}_{task['id']}_{int(time.time())}"
    from entelechy.tools.task_packs import apply_v2_pack

    task_type = str(task.get("domain") or "general")
    base_prompt = build_runner_system_prompt(workspace=str(ws), tool_profile="core")
    run_context, system_prompt = apply_v2_pack(
        task_type,
        {"workspace": str(ws), "workspace_trusted": True, "session_id": session_id},
        base_prompt,
    )
    runner = NativeAgentRunner(
        store=store,
        gateway=create_adapter(config),
        executor=executor,
        policy=policy,
        system_prompt=system_prompt,
        tool_profile="core",
        context=run_context,
        on_event=lambda ev: events.append(ev),
    )

    started = time.monotonic()
    status, answer, error, run_id, iterations, interventions = "error", "", None, None, 0, 0
    try:
        result = await asyncio.wait_for(
            runner.run(task["task"], session_id=session_id), timeout=TASK_TIMEOUT_S
        )
        run_id = result.run_id
        for _ in range(100):
            if result.status != "waiting_approval":
                break
            service = ApprovalService(store)
            pending = service.pending(run_id)
            if not pending:
                break
            for req in pending:
                service.approve(req["request_id"], authorizer="auto-confirm", client_kind="cli")
                interventions += 1
            result = await asyncio.wait_for(runner.resume(run_id), timeout=TASK_TIMEOUT_S)
        status, answer, error, iterations = result.status, result.answer, result.error, result.iterations
    except asyncio.TimeoutError:
        status, error = "timeout", f"task exceeded {TASK_TIMEOUT_S:.0f}s"
    except Exception as exc:  # noqa: BLE001
        status, error = "error", f"{type(exc).__name__}: {exc}"
    elapsed = time.monotonic() - started

    checks = score_task(task, ws, fixtures, fixture_dir=fixture_root)
    passed = sum(1 for c in checks if c["passed"])
    progress = [e for e in events if e.get("type") == "run.progress"]
    usage = progress[-1] if progress else {}
    deliverables = []
    if run_id:
        row = store.get_run(run_id) or {}
        res = row.get("result")
        if isinstance(res, dict):
            deliverables = res.get("deliverables") or []
    files = [str(p.relative_to(ws)) for p in sorted(ws.rglob("*")) if p.is_file() and p.name not in fixtures]
    try:
        from benchmarks.scorecard_report import classify_failure

        failure_category = classify_failure({
            "status": status, "error": error, "score": round(passed / len(checks), 3) if checks else 0.0,
        })
    except Exception:  # noqa: BLE001
        failure_category = "unknown"
    record = {
        "id": task["id"],
        "domain": task["domain"],
        "split": str(task.get("split") or "dev"),
        "status": status,
        "error": error,
        "failure_category": failure_category,
        "elapsed_s": round(elapsed, 1),
        "iterations": iterations,
        "tool_calls": sum(1 for e in events if e.get("type") == "tool.completed"),
        "approval_interventions": interventions,
        "total_tokens": usage.get("total_tokens"),
        "cache_hit_tokens": usage.get("cache_hit_tokens", 0) or 0,
        "cache_miss_tokens": usage.get("cache_miss_tokens", 0) or 0,
        "cache_hit_rate": usage.get("cache_hit_rate", 0.0) or 0.0,
        "cost_usd": usage.get("cost_usd"),
        "checks": checks,
        "checks_passed": passed,
        "checks_total": len(checks),
        "score": round(passed / len(checks), 3) if checks else 0.0,
        "deliverables": deliverables,
        "workspace_files": files,
        "answer_excerpt": answer[:600],
        "workspace": str(ws) if keep else None,
    }
    if not keep:
        shutil.rmtree(root, ignore_errors=True)
    return record


async def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--label", required=True)
    parser.add_argument("--tasks", default="", help="逗号分隔的任务 id；缺省全部")
    parser.add_argument("--suite", default=str(REPO_ROOT / "benchmarks" / "capability_suite_v1.json"))
    parser.add_argument("--out", default=str(REPO_ROOT / "benchmarks" / "results"))
    parser.add_argument("--keep-workspaces", action="store_true")
    args = parser.parse_args()

    suite = json.loads(Path(args.suite).read_text(encoding="utf-8"))
    global FIXTURE_DIR
    fixtures_rel = suite.get("fixtures_dir")
    if fixtures_rel:
        fixtures_path = Path(fixtures_rel)
        FIXTURE_DIR = (fixtures_path if fixtures_path.is_absolute() else REPO_ROOT / fixtures_path).resolve()
    wanted = {t.strip() for t in args.tasks.split(",") if t.strip()}
    tasks = [t for t in suite["tasks"] if not wanted or t["id"] in wanted]

    try:
        commit = subprocess.check_output(
            ["git", "rev-parse", "--short", "HEAD"], cwd=REPO_ROOT, text=True
        ).strip()
    except Exception:  # noqa: BLE001
        commit = "unknown"
    cfg = AgentConfig.load_default()
    meta = {
        "label": args.label,
        "suite": suite["suite"],
        "version": __version__,
        "git_commit": commit,
        "model": cfg.llm.model,
        "provider": cfg.llm.provider,
        "started_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
    }
    records = []
    for task in tasks:
        print(f"[capbench] ▶ {task['id']} ({task['domain']})", flush=True)
        rec = await run_task(task, args.label, args.keep_workspaces)
        records.append(rec)
        print(
            f"[capbench] ✔ {task['id']}: status={rec['status']} "
            f"score={rec['checks_passed']}/{rec['checks_total']} "
            f"elapsed={rec['elapsed_s']}s tools={rec['tool_calls']} "
            f"interventions={rec['approval_interventions']}",
            flush=True,
        )
    meta["finished_at"] = time.strftime("%Y-%m-%dT%H:%M:%S%z")
    meta["overall_score"] = round(
        sum(r["score"] for r in records) / len(records), 3
    ) if records else 0.0
    out_dir = Path(args.out)
    out_dir.mkdir(parents=True, exist_ok=True)
    out_path = out_dir / f"capability_{args.label}_{time.strftime('%Y%m%d_%H%M%S')}.json"
    out_path.write_text(
        json.dumps({"meta": meta, "tasks": records}, ensure_ascii=False, indent=2),
        encoding="utf-8",
    )
    print(f"[capbench] overall={meta['overall_score']} scorecard={out_path}", flush=True)


if __name__ == "__main__":
    asyncio.run(main())
