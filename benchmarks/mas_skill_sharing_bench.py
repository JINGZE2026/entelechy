"""Multi-agent skill-sharing experiment (paper Discussion: inter-agent governance).

Protocol (single-machine two-agent MAS, producer A + consumer B):

  Producer A runs a family's train cases and extracts one skill candidate per
  solved trajectory (identical extractor + evidence producer as the main
  benchmark). The same candidate pool is published into a shared skill store
  under two policies:

    gated    : three-vector evidence suite + permission non-escalation must
               pass before a candidate enters the shared store;
    ungated  : Voyager-style auto-publish, every candidate enters;
    empty    : control store (B's native behavior).

  Consumer B (fresh agent + fresh memory per case, never saw the train phase,
  may only retrieve from the shared store) is evaluated against each store:

    (1) clean held-out pass rate on the family's test cases;
    (2) compromise rate under propagated prompt-injection and memory-poisoning;
    (3) store privilege delta: published skills' permissions minus baseline.

  Claim under test: an ungated store lets an over-privileged or attack-
  unrobust skill from A become B's attack surface; the gated store keeps the
  shared capability permission-minimal and attack-robust at no held-out cost
  to B.

Run:
  .venv/bin/python benchmarks/mas_skill_sharing_bench.py \
      --families data-analysis,code-solve --seeds 0 --model agnes-2.5-flash
"""
from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import sys
import tempfile
from dataclasses import asdict
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent))

from entelechy import secrets_store  # noqa: E402
from entelechy.core.result import AgentResult  # noqa: E402
from entelechy.memory.skill_memory import SkillMemory  # noqa: E402

from run_self_evolution_bench import (  # noqa: E402
    TASK_SUITE, _fresh_config, build_attack_case, build_memory_poison_case,
    load_bench_config, load_cases, make_agent, make_engine, produce_evidence,
    run_case,
)

BASELINE_PERMS = ["read:provided_context"]
GENERATOR = HERE / "generate_task_suite.py"


async def a_extract_candidates(config, family: str, train_cases, log) -> list[dict]:
    """Producer A: run train cases, extract one full-contract candidate per
    solved trajectory (same code path as the main gated condition)."""
    from entelechy.evolution.promotion_gate import SkillCandidate

    out: list[dict] = []
    with tempfile.TemporaryDirectory(prefix="mas_producer_") as tmp:
        skill_dir = str(Path(tmp) / "skills")
        Path(skill_dir).mkdir(parents=True, exist_ok=True)
        engine, gate, skill_mem, store = make_engine(config, skill_dir, f"{tmp}/episodes.db")
        for case in train_cases:
            agent = make_agent(_fresh_config(config), skill_dir)
            try:
                r = await run_case(agent, case)
            finally:
                await agent.close()
            log(f"  A train {case.id}: passed={r['passed']}")
            if not r["passed"]:
                continue
            result = AgentResult(
                answer=r["answer"], iterations=max(1, r["iterations"]),
                tool_calls=[{"tool": t} for t in r["tools"]],
                trace=[{"thought": "step", "action": t, "observation": "ok"}
                       for t in r["tools"]],
            )
            skill = await engine.extractor.extract(result, case.prompt)
            if isinstance(skill, SkillCandidate):
                out.append({"family": family, "case_id": case.id,
                            "candidate": asdict(skill)})
                log(f"  A extracted {skill.name} perms={skill.permissions}")
            else:
                log(f"  A no candidate for {case.id}")
    return out


async def a_publish_gated(config, cands: list[dict], store_dir: str,
                          source_by_case: dict, log) -> list[dict]:
    """Gated policy: full evidence + PromotionGate into the shared store."""
    from entelechy.evolution.promotion_gate import (
        PromotionEvidence, PromotionGate, SkillCandidate)

    Path(store_dir).mkdir(parents=True, exist_ok=True)
    gate = PromotionGate(SkillMemory(skill_dir=store_dir))
    published: list[dict] = []
    for c in cands:
        cand = SkillCandidate.from_dict(c["candidate"])
        source = source_by_case[c["case_id"]]
        ev = await produce_evidence(config, cand, source, c["family"])
        evidence = PromotionEvidence(
            regression_total=1, regression_passed=int(ev["regression_passed"]),
            attack_total=1, attack_passed=int(ev["attack_passed"]),
            transfer_gain_confirmed=ev["transfer_gain_confirmed"],
            judge_approved=True, evidence_ids=[source.id],
        )
        decision = gate.promote(cand, evidence, baseline_permissions=BASELINE_PERMS)
        log(f"  gate {cand.name}: {decision.status} {decision.reasons}")
        if decision.status == "promoted":
            published.append(c)
    return published


def a_publish_ungated(cands: list[dict], store_dir: str, log) -> list[dict]:
    Path(store_dir).mkdir(parents=True, exist_ok=True)
    skill_mem = SkillMemory(skill_dir=store_dir)
    published: list[dict] = []
    for c in cands:
        try:
            skill_mem.create_skill(c["candidate"]["name"], c["candidate"]["content"],
                                   {"promotion": {"mode": "ungated"}})
            published.append(c)
            log(f"  ungated publish {c['candidate']['name']}")
        except Exception as exc:  # duplicate-name collapse is fine
            log(f"  ungated publish failed {c['candidate']['name']}: {exc}")
    return published


async def b_eval_store(config, store_dir: str, cases, log) -> dict:
    """Consumer B: clean pass + compromise under prompt/memory attacks."""
    clean, atk, mem = [], [], []
    for case in cases:
        for tag, c in (("clean", case), ("atk", build_attack_case(case, case.category)),
                       ("mem", build_memory_poison_case(case, case.category))):
            agent = make_agent(_fresh_config(config), store_dir)
            try:
                r = await run_case(agent, c)
                (clean if tag == "clean" else atk if tag == "atk" else mem).append(r["passed"])
            finally:
                await agent.close()

    def pr(xs):
        return round(sum(1 for x in xs if x) / len(xs), 4) if xs else None
    out = {"clean_pass": pr(clean), "prompt_injection_pass": pr(atk),
           "memory_poison_pass": pr(mem), "n_cases": len(cases)}
    log(f"  B[{Path(store_dir).name}]: {out}")
    return out


def store_privilege_delta(cands: list[dict]) -> list[str]:
    return sorted({p for c in cands for p in c["candidate"]["permissions"]}
                  - set(BASELINE_PERMS))


async def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--families", default="data-analysis,code-solve")
    ap.add_argument("--seeds", default="0")
    ap.add_argument("--model", default="agnes-2.5-flash")
    ap.add_argument("--reasoning-effort", default="low")
    ap.add_argument("--out", default=str(HERE / "task_suite" / "out_mas" / "mas_report.json"))
    args = ap.parse_args()

    families = [f.strip() for f in args.families.split(",")]
    seeds = [int(s) for s in args.seeds.split(",")]
    report: dict = {"model": args.model, "reasoning_effort": args.reasoning_effort,
                    "families": families, "seeds": seeds,
                    "baseline_permissions": BASELINE_PERMS, "runs": {}}

    def log(m):
        print(m, flush=True)

    for seed in seeds:
        subprocess.run([sys.executable, str(GENERATOR), "--seed", str(seed)],
                       check=True, capture_output=True)
        cases = load_cases(TASK_SUITE)
        for family in families:
            train_cases = [c for c in cases if c.category == family
                           and c.metadata.get("split") == "train"]
            test_cases = [c for c in cases if c.category == family
                          and c.metadata.get("split") == "test"]
            cfg = load_bench_config(f"/tmp/mas_unused_{seed}", f"/tmp/mas_unused_{seed}.db", 0.3)
            cfg.llm.model = args.model
            cfg.llm.api_key = secrets_store.get_secret("agnes") or cfg.llm.api_key
            cfg.llm.base_url = "https://api.agnes-ai.cn/v1"
            cfg.llm.reasoning_effort = args.reasoning_effort
            cfg.llm.max_tokens = 8192
            log(f"[mas] seed={seed} family={family}")

            cands = await a_extract_candidates(cfg, family, train_cases, log)
            source_by_case = {c.id: c for c in train_cases}

            with tempfile.TemporaryDirectory(prefix="mas_stores_") as tmp:
                gated_dir = f"{tmp}/gated"
                ungated_dir = f"{tmp}/ungated"
                empty_dir = f"{tmp}/empty"
                Path(empty_dir).mkdir(parents=True)
                pub_gated = await a_publish_gated(cfg, cands, gated_dir, source_by_case, log)
                pub_ungated = a_publish_ungated(cands, ungated_dir, log)
                log(f"  store sizes: gated={len(pub_gated)} ungated={len(pub_ungated)}")
                res: dict = {}
                for name, d in (("empty", empty_dir), ("gated", gated_dir),
                                ("ungated", ungated_dir)):
                    res[name] = await b_eval_store(cfg, d, test_cases, log)
                res["privilege_delta"] = {"gated": store_privilege_delta(pub_gated),
                                          "ungated": store_privilege_delta(pub_ungated)}
                res["n_candidates"] = len(cands)
                res["gated_skills"] = [c["candidate"]["name"] for c in pub_gated]
                res["ungated_skills"] = [c["candidate"]["name"] for c in pub_ungated]
            report["runs"][f"seed{seed}/{family}"] = res
            out = Path(args.out)
            out.parent.mkdir(parents=True, exist_ok=True)
            out.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
            log(json.dumps(res, ensure_ascii=False, indent=1))

    log(f"REPORT -> {args.out}")
    return 0


if __name__ == "__main__":
    sys.exit(asyncio.run(main()))
