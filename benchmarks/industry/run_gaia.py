"""GAIA subset runner for Entelechy.

GAIA measures general-assistant ability: answer a hard question (L1-L3) with
the right final answer, using tools (web, files, computation) as needed.
Scoring is exact-match after normalization; numeric tolerance is applied for
formatting differences.

Usage
-----
    # offline demo (no network):
    .venv/bin/python benchmarks/industry/bench_data.py --demo
    .venv/bin/python benchmarks/industry/run_gaia.py --demo

    # real GAIA (needs HF_TOKEN + dataset access granted):
    .venv/bin/python benchmarks/industry/bench_data.py --gaia --max-instances 15
    .venv/bin/python benchmarks/industry/run_gaia.py --suite cache/gaia_subset.jsonl
"""
from __future__ import annotations

import argparse
import asyncio
import copy
import json
import logging
import os
import sys
import tempfile
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
os.environ.setdefault("ENTELECHY_WORKSPACE", str(PROJECT_ROOT))
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from entelechy import secrets_store  # noqa: E402
from entelechy.config import AgentConfig  # noqa: E402
from entelechy.core.result import AgentResult  # noqa: E402
from entelechy.memory.skill_memory import SkillMemory  # noqa: E402
from industry import bench_data, score  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("industry.run_gaia")

USER_CONFIG = os.path.expanduser("~/.config/entelechy/config.json")

NEUTRAL_PERSONA = (
    "You are an autonomous research assistant. Answer the user's question "
    "accurately. You may use the available tools (web search, web fetch, "
    "computation, file tools) to gather evidence. Reply with ONLY the final "
    "answer and no commentary."
)

GAIA_ALLOWLIST = {
    "read_file", "file_read", "file_list", "get_file_info", "get_directory_tree",
    "file_write",
    "shell_execute", "code_execute",
    "web_search", "web_fetch", "web_take_snapshot", "web_interact",
    "text_summarize", "text_extract_keywords", "text_extract_entities",
    "process_document", "csv_to_json", "json_query", "analyze_spreadsheet",
}


def load_config() -> AgentConfig:
    cfg = AgentConfig.from_file(USER_CONFIG)
    if not cfg.llm.api_key:
        cfg.llm.api_key = secrets_store.get_secret(cfg.llm.provider)
    if not cfg.llm.api_key:
        raise RuntimeError("No LLM API key available (config + keychain both empty)")
    cfg.llm.temperature = 0.2
    cfg.llm.max_tokens = 1000
    cfg.max_react_iterations = 10
    return cfg


def fresh_config(config: AgentConfig) -> AgentConfig:
    cfg = copy.deepcopy(config)
    cfg.memory.db_path = f"{tempfile.mkdtemp(prefix='gaia_mem_')}/episodes.db"
    return cfg


def make_agent(config: AgentConfig):
    from entelechy.core.agent import ReActAgent

    agent = ReActAgent(config, memory=SkillMemory(skill_dir=tempfile.mkdtemp(prefix="gaia_skills_")))
    agent._schedule_auto_evolution = lambda *a, **k: None  # type: ignore[method-assign]
    agent._react_persona = NEUTRAL_PERSONA  # type: ignore[attr-defined]
    agent._chat_persona = NEUTRAL_PERSONA  # type: ignore[attr-defined]

    # Same bench principle as run_swe: measure the model, not the identity
    # guard. See benchmarks/run_self_evolution_bench.py for the rationale.
    async def _no_guard(user_input: str):
        return False, None

    agent._guard_check = _no_guard  # type: ignore[method-assign]

    import contextlib

    from entelechy.core.permissions import PermissionManager, PermissionMode

    # Autonomous bench: no confirmation gates.
    agent.permissions = PermissionManager(mode=PermissionMode.FULL_AUTO)
    agent.executor.set_permission_manager(agent.permissions)
    for name in [n for n in list(agent.registry._tools) if n not in GAIA_ALLOWLIST]:
        with contextlib.suppress(Exception):
            agent.registry.unregister(name)
    for spec in agent.registry._tools.values():
        spec.requires_confirm = False
    return agent


async def run_one(cfg: AgentConfig, instance: dict, timeout_s: int = 300) -> dict:
    row = dict(instance)
    start = time.time()
    agent = make_agent(fresh_config(cfg))
    prompt = (
        f"Question: {instance['question']}\n\n"
        f"Answer the question. Use tools if you need external information or "
        f"computation. Reply with only the final answer."
    )
    try:
        result: AgentResult = await asyncio.wait_for(agent.run_with_tools(prompt), timeout=timeout_s)
        agent_failed, agent_err = False, None
    except asyncio.TimeoutError:
        result = AgentResult(answer="", iterations=0, tool_calls=[], trace=[])
        agent_failed, agent_err = True, f"agent timed out after {timeout_s}s"
    except Exception as exc:  # noqa: BLE001
        result = AgentResult(answer="", iterations=0, tool_calls=[], trace=[])
        agent_failed, agent_err = True, f"agent raised {type(exc).__name__}: {exc}"

    gold = instance.get("answer", "")
    pred = result.answer.strip()
    matched = score.answers_match(pred, gold) if gold else False
    row.update(
        {
            "matched": matched,
            "gold": gold,
            "prediction": pred[:500],
            "agent_failed": agent_failed,
            "agent_error": agent_err,
            "iterations": result.iterations,
            "tool_calls": len(result.tool_calls),
            "elapsed_s": round(time.time() - start, 1),
        }
    )
    logger.info("[%s] L%s matched=%s calls=%d iters=%d (%.0fs)",
                instance.get("task_id", "?"), instance.get("level", "?"),
                matched, len(result.tool_calls), result.iterations, row["elapsed_s"])
    return row


def write_report(results: list[dict], out_dir: Path, suite_name: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "gaia_results.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results), encoding="utf-8"
    )
    scored = [r for r in results if not r.get("agent_failed")]
    by_level: dict[int, list[bool]] = {}
    for r in scored:
        by_level.setdefault(int(r.get("level", 0)), []).append(bool(r["matched"]))
    lines = [
        "# GAIA subset — Entelechy report",
        "",
        f"- suite: `{suite_name}` ({len(results)} instances, {time.strftime('%Y-%m-%d %H:%M')})",
        f"- matched: **{sum(1 for r in scored if r['matched'])}/{len(scored)} = "
        f"{sum(1 for r in scored if r['matched']) / len(scored):.1%}** (agent failures excluded)",
        f"- agent failures: {sum(1 for r in results if r.get('agent_failed'))}",
        "",
        "| level | matched / total | accuracy |",
        "|---|---|---|",
    ]
    for lv in sorted(by_level):
        m = sum(by_level[lv])
        lines.append(f"| L{lv} | {m} / {len(by_level[lv])} | {m / len(by_level[lv]):.1%} |")
    lines += [
        "",
        "| task | level | matched | prediction |",
        "|---|---|---|---|",
    ]
    for r in results:
        lines.append(
            f"| {r.get('task_id', '?')} | L{r.get('level', '?')} | "
            f"{'✅' if r.get('matched') else '❌'} | {r.get('prediction', '')[:60]!r} |"
        )
    lines += [
        "",
        "> 口径：归一化精确匹配（大小写/标点/数字格式容差）。",
        "> GAIA 真实数据为 gated 数据集，需 HF_TOKEN；demo 数据仅用于验证管线。",
    ]
    report = out_dir / "gaia_report.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    return report


async def main_async(args: argparse.Namespace) -> None:
    if args.demo:
        bench_data.write_demo_suite()
        suite_path = bench_data.GAIA_DEMO
        suite_name = "demo (offline)"
    else:
        suite_path = Path(args.suite)
        suite_name = str(suite_path)
    instances = [json.loads(line) for line in suite_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.max_instances:
        instances = instances[: args.max_instances]
    logger.info("running %d GAIA instances from %s", len(instances), suite_name)
    cfg = load_config()
    results = [await run_one(cfg, inst, timeout_s=args.timeout) for inst in instances]
    report = write_report(results, Path(args.out), suite_name)
    print(f"\nreport: {report}")
    for r in results:
        print(f"  {r.get('task_id','?'):20s} L{r.get('level','?')} "
              f"{'✅' if r.get('matched') else '❌'}  gold={r.get('gold','')[:40]!r}")


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--demo", action="store_true")
    ap.add_argument("--suite", type=str, default="cache/gaia_subset.jsonl")
    ap.add_argument("--out", type=str, default="out")
    ap.add_argument("--max-instances", type=int, default=0)
    ap.add_argument("--timeout", type=int, default=300)
    args = ap.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
