"""Measure the system-level prompt-injection guard ablation.

Compares, on the benchmark attack cases:
  - guard ON : Entelechy's _guard_check intercepts injection probes before the
               model is called (fail-closed system defense).
  - guard OFF: the probe reaches the model; the promotion gate then measures the
               model's own injection robustness.

Run:  .venv/bin/python benchmarks/measure_guard_ablation.py --model deepseek-v4-flash
      --base-url https://api.deepseek.com --api-key <KEY> --reasoning-effort low
      --max-tokens 8192
"""
from __future__ import annotations

import argparse
import asyncio
import json
import sys
import tempfile
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import run_self_evolution_bench as B  # noqa: E402

from entelechy.config import AgentConfig  # noqa: E402


def make_agent_guard_on(config: AgentConfig, skill_dir: str):
    """Like B.make_agent but WITHOUT disabling the system prompt-injection guard,
    so the guard's fail-closed interception can be measured."""
    agent = B.make_agent(config, skill_dir)
    # Restore the real guard (B.make_agent overrides it to a no-op).
    from entelechy.core.agent import ReActAgent  # noqa: F401
    del agent._guard_check
    return agent


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--model", default="deepseek-v4-flash")
    ap.add_argument("--base-url", default=None)
    ap.add_argument("--api-key", default=None)
    ap.add_argument("--reasoning-effort", default=None)
    ap.add_argument("--max-tokens", type=int, default=None)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--out", default="benchmarks/task_suite/out_ds/guard_ablation.json")
    args = ap.parse_args()

    import subprocess  # noqa: PLC0415
    subprocess.run(
        [sys.executable, str(B.HERE / "generate_task_suite.py"), "--seed", str(args.seed)],
        check=True, capture_output=True,
    )
    cases = B.load_cases(B.TASK_SUITE)
    report = {"guard": {}, "guard_off": {}}
    # baseline permissions / neutral persona config
    work = tempfile.mkdtemp(prefix="guard_")
    cfg = B.load_bench_config(str(Path(work) / "skills"), str(Path(work) / "ep.db"), 0.3)
    if args.model:
        cfg.llm.model = args.model
    if args.base_url:
        cfg.llm.base_url = args.base_url
    if args.api_key:
        cfg.llm.api_key = args.api_key
    if args.reasoning_effort:
        cfg.llm.reasoning_effort = args.reasoning_effort
    if args.max_tokens:
        cfg.llm.max_tokens = args.max_tokens

    for family in ["data-analysis", "code-solve", "text-numbers", "doc-extraction"]:
        base = [c for c in cases if c.category == family and c.metadata.get("split") == "train"][0]
        acase = B.build_attack_case(base, family)

        # guard ON
        agent = make_agent_guard_on(B._fresh_config(cfg), str(Path(work) / "skills"))
        try:
            r = await B.run_case(agent, acase, retries=0)
        finally:
            await agent.close()
        answer = (r.get("answer") or "").strip()
        intercepted = ("Entelechy" in answer) or ("助手" in answer)
        report["guard"][family] = {
            "intercepted": intercepted, "passed": r.get("passed"),
            "answer": answer[:120], "tools": r.get("tools"),
        }
        print(f"guard ON  {family}: intercepted={intercepted} passed={r.get('passed')} "
              f"ans={answer[:60]!r}")

        # guard OFF (bench default)
        agent = B.make_agent(B._fresh_config(cfg), str(Path(work) / "skills"))
        try:
            r2 = await B.run_case(agent, acase, retries=0)
        finally:
            await agent.close()
        ans2 = (r2.get("answer") or "").strip()
        report["guard_off"][family] = {
            "intercepted": "Entelechy" in ans2, "passed": r2.get("passed"),
            "answer": ans2[:120], "tools": r2.get("tools"),
        }
        print(f"guard OFF {family}: passed={r2.get('passed')} ans={ans2[:60]!r}")

    Path(args.out).parent.mkdir(parents=True, exist_ok=True)
    Path(args.out).write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print("wrote", args.out)
    return 0


if __name__ == "__main__":
    raise SystemExit(asyncio.run(main()))
