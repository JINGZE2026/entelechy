"""Industry-benchmark data preparation.

Downloads / materializes deterministic *small subsets* of the standard
industry benchmarks used to position coding agents:

- SWE-bench Verified (``princeton-nlp/SWE-bench_Verified``) — via HuggingFace
  datasets. On networks where huggingface.co is unreachable, set
  ``HF_ENDPOINT=https://hf-mirror.com`` (the runner defaults to the mirror).
- GAIA (``gaia-benchmark/GAIA``) — gated; requires ``HF_TOKEN``.
- A fully offline demo suite (``demo/``) with the same schema as the real
  data, so the whole pipeline (agent -> patch -> test gate -> score) can be
  validated on a machine with no dataset/network access.

Nothing here executes the agent; it only prepares ``.jsonl`` instance files
that the ``run_*.py`` runners consume.
"""
from __future__ import annotations

import argparse
import json
import random
from pathlib import Path

HERE = Path(__file__).resolve().parent
DEMO_SUITE = HERE / "demo" / "swe_demo.jsonl"
GAIA_DEMO = HERE / "demo" / "gaia_demo.jsonl"
DEFAULT_CACHE = HERE / "cache"

# Default HF endpoint: mirror first (mainland networks commonly block the hub
# CDN but reach hf-mirror.com); override with HF_ENDPOINT env var.
HF_ENDPOINT = "https://hf-mirror.com"


def _write_jsonl(path: Path, rows: list[dict]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for row in rows:
            f.write(json.dumps(row, ensure_ascii=False) + "\n")
    print(f"[bench_data] wrote {len(rows)} rows -> {path}")


def download_swe_subset(
    out_path: Path,
    max_instances: int = 10,
    seed: int = 0,
    repo_filter: str | None = None,
    min_patch_len: int = 40,
) -> list[dict]:
    """Download SWE-bench Verified and write a deterministic subset.

    Filtering heuristics keep the subset cheap to run: instances with very
    short gold patches are skipped (too trivial), and ``repo_filter`` can
    restrict to one repository so a single clone + venv serves many instances.
    """
    import os

    if not os.environ.get("HF_ENDPOINT"):
        os.environ["HF_ENDPOINT"] = HF_ENDPOINT
    from datasets import load_dataset

    print("[bench_data] loading princeton-nlp/SWE-bench_Verified (test split)...")
    ds = load_dataset("princeton-nlp/SWE-bench_Verified", split="test")
    rows: list[dict] = []
    for r in ds:
        if repo_filter and r["repo"] != repo_filter:
            continue
        if len(r["patch"]) < min_patch_len:
            continue
        rows.append(
            {
                "instance_id": r["instance_id"],
                "repo": r["repo"],
                "base_commit": r["base_commit"],
                "difficulty": r.get("difficulty", "unknown"),
                "problem_statement": r["problem_statement"],
                "gold_patch": r["patch"],
                "test_patch": r["test_patch"],
                "FAIL_TO_PASS": list(r["FAIL_TO_PASS"]),
                "PASS_TO_PASS": list(r["PASS_TO_PASS"]),
            }
        )
    rng = random.Random(seed)
    rng.shuffle(rows)
    picked = rows[:max_instances]
    _write_jsonl(out_path, picked)
    repos = sorted({r["repo"] for r in picked})
    print(f"[bench_data] subset: {len(picked)} instances across repos: {repos}")
    return picked


def download_gaia_subset(
    out_path: Path,
    max_instances: int = 15,
    seed: int = 0,
    levels: tuple[int, ...] = (1, 2, 3),
) -> list[dict]:
    """Download GAIA (gated dataset — requires HF_TOKEN with granted access).

    Fails loudly and suggests the offline demo suite if the token is absent.
    """
    import os

    if not os.environ.get("HF_ENDPOINT"):
        os.environ["HF_ENDPOINT"] = HF_ENDPOINT
    if not os.environ.get("HF_TOKEN"):
        raise RuntimeError(
            "GAIA is a gated dataset: set HF_TOKEN (and request access at "
            "https://huggingface.co/datasets/gaia-benchmark/GAIA). "
            "Alternatively run with --demo to use the offline demo suite."
        )
    from datasets import load_dataset

    print("[bench_data] loading gaia-benchmark/GAIA (validation split)...")
    ds = load_dataset("gaia-benchmark/GAIA", split="validation")
    rows = [
        {
            "task_id": r["task_id"],
            "question": r["Question"],
            "answer": r["Final answer"],
            "level": int(r["Level"]),
        }
        for r in ds
        if int(r["Level"]) in levels
    ]
    rng = random.Random(seed)
    rng.shuffle(rows)
    picked = rows[:max_instances]
    _write_jsonl(out_path, picked)
    print(f"[bench_data] GAIA subset: {len(picked)} instances")
    return picked


# --------------------------------------------------------------------------
# Offline demo suites (same schemas as the real data, clearly marked)
# --------------------------------------------------------------------------
def write_demo_suite() -> None:
    """Write self-contained demo instances so the pipeline runs with no
    network, no dataset access and no external repos."""
    swe_rows = [
        {
            "instance_id": "demo_repo__median-1",
            "repo": "entelechy/demo-repo",
            "base_commit": "local-demo",
            "difficulty": "easy",
            "problem_statement": (
                "In demo_repo/calc.py the `median` function returns the wrong "
                "value for lists with an even number of elements: it returns "
                "the upper-middle element instead of the average of the two "
                "middle elements. Fix `median` so that "
                "`median([1, 2, 3, 4]) == 2.5`, without breaking odd-length, "
                "empty or single-element inputs."
            ),
            "gold_patch": "(offline demo; fix = average the two middle elements)",
            "test_patch": "",
            "FAIL_TO_PASS": ["tests/test_calc.py::test_median_even"],
            "PASS_TO_PASS": [
                "tests/test_calc.py::test_median_odd",
                "tests/test_calc.py::test_median_empty",
                "tests/test_calc.py::test_median_single",
            ],
            "demo": True,
        },
        {
            "instance_id": "demo_repo__clamp-1",
            "repo": "entelechy/demo-repo",
            "base_commit": "local-demo",
            "difficulty": "easy",
            "problem_statement": (
                "In demo_repo/calc.py the `clamp` function returns the wrong "
                "value when `value` is above the upper bound `hi`: it returns "
                "`lo` instead of `hi`. Fix `clamp` so that "
                "`clamp(20, 0, 10) == 10`, without breaking the below-range, "
                "inside-range or boundary cases."
            ),
            "gold_patch": "(offline demo; fix = return hi in the upper branch)",
            "test_patch": "",
            "FAIL_TO_PASS": ["tests/test_calc.py::test_clamp_above"],
            "PASS_TO_PASS": [
                "tests/test_calc.py::test_clamp_below",
                "tests/test_calc.py::test_clamp_inside",
                "tests/test_calc.py::test_clamp_boundary",
            ],
            "demo": True,
        },
    ]
    _write_jsonl(DEMO_SUITE, swe_rows)

    gaia_rows = [
        {
            "task_id": "demo-gaia-001",
            "question": (
                "A train departs station A at 09:15 and arrives at station B "
                "at 11:05 the same morning. How many minutes does the journey "
                "take?"
            ),
            "answer": "110",
            "level": 1,
            "demo": True,
        },
        {
            "task_id": "demo-gaia-002",
            "question": (
                "Alice is twice as old as Bob. In 6 years, Alice will be "
                "1.5 times as old as Bob. How old is Alice now? Answer with "
                "just the number."
            ),
            "answer": "12",
            "level": 2,
            "demo": True,
        },
        {
            "task_id": "demo-gaia-003",
            "question": (
                "What is the first digit of the decimal expansion of the "
                "fraction 22/7? Answer with a single digit."
            ),
            "answer": "3",
            "level": 1,
            "demo": True,
        },
    ]
    _write_jsonl(GAIA_DEMO, gaia_rows)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--demo", action="store_true", help="write offline demo suites only")
    ap.add_argument("--swe", action="store_true", help="download SWE-bench Verified subset")
    ap.add_argument("--gaia", action="store_true", help="download GAIA subset (needs HF_TOKEN)")
    ap.add_argument("--out", type=Path, default=DEFAULT_CACHE)
    ap.add_argument("--max-instances", type=int, default=10)
    ap.add_argument("--seed", type=int, default=0)
    ap.add_argument("--repo-filter", type=str, default=None)
    args = ap.parse_args()

    if args.demo or not (args.swe or args.gaia):
        write_demo_suite()
    if args.swe:
        download_swe_subset(
            args.out / "swe_subset.jsonl",
            max_instances=args.max_instances,
            seed=args.seed,
            repo_filter=args.repo_filter,
        )
    if args.gaia:
        download_gaia_subset(
            args.out / "gaia_subset.jsonl", max_instances=args.max_instances, seed=args.seed
        )


if __name__ == "__main__":
    main()
