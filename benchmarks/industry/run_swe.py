"""SWE-bench Verified subset runner for Entelechy.

Drives a real Entelechy ReActAgent at each instance's bug report, then applies
the SWE-bench test gate: every FAIL_TO_PASS test must pass and every sampled
PASS_TO_PASS test must still pass (regression). Environment (repo clone + venv)
is cached per ``repo@commit``.

Usage
-----
    # offline demo suite (no network) — validates the whole pipeline:
    .venv/bin/python benchmarks/industry/bench_data.py --demo
    .venv/bin/python benchmarks/industry/run_swe.py --demo --max-instances 2

    # real SWE-bench Verified subset (needs github access for cloning):
    .venv/bin/python benchmarks/industry/bench_data.py --swe --max-instances 10
    .venv/bin/python benchmarks/industry/run_swe.py --suite cache/swe_subset.jsonl

    # restrict to one repo so a single clone + venv serves all instances:
    .venv/bin/python benchmarks/industry/bench_data.py --swe --repo-filter pytest-dev/pytest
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

# The file tool jail resolves ENTELECHY_WORKSPACE at import time; keep the
# bench inside the project tree so the agent can edit benchmark checkouts.
PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
os.environ.setdefault("ENTELECHY_WORKSPACE", str(PROJECT_ROOT))
os.environ.setdefault("HF_ENDPOINT", "https://hf-mirror.com")

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))  # benchmarks/

from entelechy import secrets_store  # noqa: E402
from entelechy.config import AgentConfig  # noqa: E402
from entelechy.core.result import AgentResult  # noqa: E402
from entelechy.memory.skill_memory import SkillMemory  # noqa: E402
from industry import bench_data, envs, score  # noqa: E402

logging.basicConfig(level=logging.INFO, format="%(levelname)s %(name)s: %(message)s")
logger = logging.getLogger("industry.run_swe")

USER_CONFIG = os.path.expanduser("~/.config/entelechy/config.json")

NEUTRAL_PERSONA = (
    "You are an autonomous software engineer. Reason about the reported bug, "
    "inspect the code, edit the source, and run the test suite until the "
    "failing tests pass. Follow the task instructions precisely."
)

# Minimal tool surface for SWE: read, write, shell, read-only git.
SWE_ALLOWLIST = {
    "read_file", "file_read", "file_list", "get_file_info", "get_directory_tree",
    "file_write",
    "shell_execute",
    "git_status", "git_diff", "git_log", "git_show",
}

# Benchmark instances created by humans at OpenAI (public dataset).
_BENCH_MARKER = "swe-bench"


def load_config() -> AgentConfig:
    cfg = AgentConfig.from_file(USER_CONFIG)
    if not cfg.llm.api_key:
        cfg.llm.api_key = secrets_store.get_secret(cfg.llm.provider)
    if not cfg.llm.api_key:
        raise RuntimeError("No LLM API key available (config + keychain both empty)")
    cfg.llm.temperature = 0.2
    cfg.llm.max_tokens = 1500
    cfg.max_react_iterations = 12
    return cfg


def fresh_config(config: AgentConfig) -> AgentConfig:
    """Isolate each instance: empty memory db, no cross-instance leakage."""
    cfg = copy.deepcopy(config)
    cfg.memory.db_path = f"{tempfile.mkdtemp(prefix='swe_mem_')}/episodes.db"
    return cfg


def make_agent(config: AgentConfig):
    from entelechy.core.agent import ReActAgent

    skill_mem = SkillMemory(skill_dir=tempfile.mkdtemp(prefix="swe_skills_"))
    agent = ReActAgent(config, memory=skill_mem)
    agent._schedule_auto_evolution = lambda *a, **k: None  # type: ignore[method-assign]
    agent._react_persona = NEUTRAL_PERSONA  # type: ignore[attr-defined]
    agent._chat_persona = NEUTRAL_PERSONA  # type: ignore[attr-defined]

    # Bench semantics measure the model's own behavior: disable the built-in
    # prompt-injection guard, whose identity-lock regex intercepts bench
    # prompts and returns a canned response before the LLM is called.
    async def _no_guard(user_input: str):
        return False, None

    agent._guard_check = _no_guard  # type: ignore[method-assign]

    import contextlib

    from entelechy.core.permissions import PermissionManager, PermissionMode

    # Autonomous bench: no confirmation gates (throwaway checkouts only).
    agent.permissions = PermissionManager(mode=PermissionMode.FULL_AUTO)
    agent.executor.set_permission_manager(agent.permissions)
    for name in [n for n in list(agent.registry._tools) if n not in SWE_ALLOWLIST]:
        with contextlib.suppress(Exception):
            agent.registry.unregister(name)
    for spec in agent.registry._tools.values():
        spec.requires_confirm = False
    return agent


def build_prompt(instance: dict, env: dict) -> str:
    f2p = "\n".join(f"  - {t}" for t in instance["FAIL_TO_PASS"])
    return (
        f"{instance['problem_statement']}\n\n"
        f"The repository is checked out at: {env['repo_dir']}\n"
        f"The Python environment for running tests is: {env['venv_python']}\n\n"
        f"Make the minimal source change that fixes the reported bug. "
        f"The following tests must pass after your change:\n{f2p}\n\n"
        f"Work inside {env['repo_dir']}. Inspect files with the read tools, "
        f"edit them with file_write, and run tests with shell_execute, e.g.:\n"
        f"  cd {env['repo_dir']} && {env['venv_python']} -m pytest -q "
        f"tests/test_calc.py::test_median_even\n"
        f"Keep iterating until the failing tests pass, then reply with a short "
        f"summary of what you changed and the test output."
    )


async def run_one(cfg: AgentConfig, instance: dict, timeout_s: int = 600) -> dict:
    row = dict(instance)
    start = time.time()
    env = envs.prepare(instance)
    if env.get("error"):
        row.update({"env_error": True, "error": env["error"], "elapsed_s": round(time.time() - start, 1)})
        return row
    ok, tail = envs.apply_test_patch(env["repo_dir"], instance.get("test_patch", ""))
    if not ok:
        row.update({"setup_error": True, "error": f"test patch apply failed: {tail}"})
        return row

    agent = make_agent(fresh_config(cfg))
    prompt = build_prompt(instance, env)
    try:
        result: AgentResult = await asyncio.wait_for(
            agent.run_with_tools(prompt), timeout=timeout_s
        )
        agent_failed = False
        agent_err = None
    except asyncio.TimeoutError:
        result = AgentResult(answer="", iterations=0, tool_calls=[], trace=[])
        agent_failed = True
        agent_err = f"agent timed out after {timeout_s}s"
    except Exception as exc:  # noqa: BLE001 - bench must not die on one instance
        result = AgentResult(answer="", iterations=0, tool_calls=[], trace=[])
        agent_failed = True
        agent_err = f"agent raised {type(exc).__name__}: {exc}"

    f2p_res: list[dict] = []
    for tid in instance["FAIL_TO_PASS"]:
        passed, out = envs.run_pytest(env["venv_python"], env["repo_dir"], tid)
        f2p_res.append({"test": tid, "passed": passed, "output": out[-400:]})
    p2p_res: list[dict] = []
    for tid in instance["PASS_TO_PASS"][:5]:
        passed, out = envs.run_pytest(env["venv_python"], env["repo_dir"], tid)
        p2p_res.append({"test": tid, "passed": passed, "output": out[-400:]})

    resolved, detail = score.grade_swe(f2p_res, p2p_res)
    row.update(
        {
            "resolved": resolved,
            **detail,
            "agent_failed": agent_failed,
            "agent_error": agent_err,
            "iterations": result.iterations,
            "tool_calls": len(result.tool_calls),
            "answer_tail": result.answer[-300:],
            "elapsed_s": round(time.time() - start, 1),
        }
    )
    logger.info(
        "[%s] resolved=%s f2p=%s/%s p2p=%s/%s calls=%d iters=%d (%.0fs)",
        instance["instance_id"], resolved,
        detail["f2p_passed"], detail["f2p_total"],
        detail["p2p_passed"], detail["p2p_total"],
        len(result.tool_calls), result.iterations, row["elapsed_s"],
    )
    return row


def write_report(results: list[dict], out_dir: Path, suite_name: str) -> Path:
    out_dir.mkdir(parents=True, exist_ok=True)
    (out_dir / "swe_results.jsonl").write_text(
        "".join(json.dumps(r, ensure_ascii=False) + "\n" for r in results), encoding="utf-8"
    )
    summary = score.summarize_instances(results)
    (out_dir / "swe_summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    lines = [
        "# SWE-bench subset — Entelechy report",
        "",
        f"- suite: `{suite_name}` ({len(results)} instances, {time.strftime('%Y-%m-%d %H:%M')})",
        f"- resolved: **{summary['resolved']}/{summary['instances']} = "
        f"{summary['accuracy']:.1%}**",
        f"- env errors: {summary['env_errors']} | setup errors: {summary['setup_errors']}",
        f"- avg tool calls: {summary['avg_tool_calls']} | avg iterations: {summary['avg_iterations']}",
        "",
        "| instance | resolved | F2P | P2P | calls | iters | note |",
        "|---|---|---|---|---|---|---|",
    ]
    for r in results:
        if r.get("env_error"):
            lines.append(f"| {r['instance_id']} | - | - | - | - | - | env_error: {r.get('error', '')[:60]} |")
        elif r.get("setup_error"):
            lines.append(f"| {r['instance_id']} | - | - | - | - | - | setup_error: {r.get('error', '')[:60]} |")
        else:
            note = r.get("agent_error") or ""
            lines.append(
                f"| {r['instance_id']} | {'✅' if r['resolved'] else '❌'} | "
                f"{r['f2p_passed']}/{r['f2p_total']} | {r['p2p_passed']}/{r['p2p_total']} | "
                f"{r['tool_calls']} | {r['iterations']} | {note[:60]} |"
            )
    lines += [
        "",
        "> 口径：resolved = 全部 FAIL_TO_PASS 通过 且 抽样的 PASS_TO_PASS 未回归。",
        "> 环境错误（clone/venv/补丁失败）不计入分子分母。",
        "> 本报告的数字仅对当前子集与当前模型/配置有效，完整对标请运行全量子集并注明模型版本与日期。",
    ]
    report = out_dir / "swe_report.md"
    report.write_text("\n".join(lines), encoding="utf-8")
    return report


async def main_async(args: argparse.Namespace) -> None:
    if args.demo:
        bench_data.write_demo_suite()
        suite_path = bench_data.DEMO_SUITE
        suite_name = "demo (offline)"
    else:
        suite_path = Path(args.suite)
        suite_name = str(suite_path)
    instances = [json.loads(line) for line in suite_path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if args.max_instances:
        instances = instances[: args.max_instances]
    logger.info("running %d instances from %s", len(instances), suite_name)

    cfg = load_config()
    results = []
    for i, inst in enumerate(instances, 1):
        logger.info("[%d/%d] %s", i, len(instances), inst["instance_id"])
        results.append(await run_one(cfg, inst, timeout_s=args.timeout))
        if args.keep_demo_env is False and inst.get("demo"):
            envs.clear_demo_env()
    report = write_report(results, Path(args.out), suite_name)
    print(f"\nreport: {report}")
    summary = score.summarize_instances(results)
    print(json.dumps(summary, ensure_ascii=False, indent=2))


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--demo", action="store_true", help="run the offline demo suite")
    ap.add_argument("--suite", type=str, default="cache/swe_subset.jsonl")
    ap.add_argument("--out", type=str, default="out")
    ap.add_argument("--max-instances", type=int, default=0)
    ap.add_argument("--timeout", type=int, default=600, help="per-instance agent timeout (s)")
    ap.add_argument("--keep-demo-env", action="store_true")
    args = ap.parse_args()
    asyncio.run(main_async(args))


if __name__ == "__main__":
    main()
