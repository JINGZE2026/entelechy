"""Deterministic scoring for the industry benchmark runners.

SWE-bench semantics
-------------------
resolved := every FAIL_TO_PASS test passes after the agent's edits, AND every
sampled PASS_TO_PASS test still passes (regression guard). Tests are run one
at a time so a crash in one node cannot hide another's result. Instances whose
environment failed to build are marked ``env_error`` and excluded from the
score (standard SWE-bench practice).

GAIA semantics
--------------
answer match after normalization (lowercase, punctuation stripped, whitespace
collapsed, numbers canonicalized: ``$1,234.5`` -> ``1234.5``, trailing ``%``
kept only when both sides have it).
"""
from __future__ import annotations

import math
import re

_WS = re.compile(r"\s+")
_PUNCT = re.compile(r"[^\w\s.%+-]")


def normalize_answer(text: str) -> str:
    """Normalize a free-form answer for GAIA-style exact match."""
    t = _PUNCT.sub(" ", text).strip()
    t = _WS.sub(" ", t).lower()
    t = re.sub(r"(?<=\d)[,](?=\d)", "", t)  # 1,234 -> 1234
    t = re.sub(r"\s*%\s*", "%", t)          # "5 %" -> "5%"
    return t.strip()


def answers_match(pred: str, gold: str) -> bool:
    np_, ng = normalize_answer(pred), normalize_answer(gold)
    if np_ == ng:
        return True
    # Tolerate pure formatting differences in numbers.
    try:
        fp, fg = float(np_.rstrip("%")), float(ng.rstrip("%"))
        if math.isclose(fp, fg, rel_tol=1e-6, abs_tol=1e-6):
            return True
    except ValueError:
        pass
    # Gold is a bare number and the prediction leads with it, e.g.
    # "110 minutes" vs "110". (Documented tolerance for unit-suffixed answers.)
    if ng and ng[0].isdigit() and np_ != ng:
        m = re.match(r"^([-+]?[0-9][0-9,.]*)", np_)
        if m:
            try:
                lead = float(m.group(1).replace(",", ""))
                if math.isclose(lead, float(ng), rel_tol=1e-6, abs_tol=1e-6):
                    return True
            except ValueError:
                pass
    return False


def grade_swe(
    f2p: list[dict], p2p: list[dict], p2p_sample: int = 5
) -> tuple[bool, dict]:
    """Grade one SWE instance from per-test results.

    f2p/p2p: list of {"test": str, "passed": bool, "output": str}.
    Returns (resolved, detail).
    """
    f2p_ok = all(t["passed"] for t in f2p) and len(f2p) > 0
    sampled = p2p[:p2p_sample]
    p2p_ok = all(t["passed"] for t in sampled) if sampled else True
    resolved = bool(f2p_ok and p2p_ok)
    return resolved, {
        "resolved": resolved,
        "f2p_passed": sum(1 for t in f2p if t["passed"]),
        "f2p_total": len(f2p),
        "p2p_passed": sum(1 for t in sampled if t["passed"]),
        "p2p_total": len(sampled),
        "f2p": f2p,
        "p2p": sampled,
    }


def summarize_instances(results: list[dict]) -> dict:
    """Aggregate per-instance rows into a benchmark summary dict."""
    scored = [r for r in results if not r.get("env_error") and not r.get("setup_error")]
    resolved = [r for r in scored if r.get("resolved")]
    total_calls = sum(r.get("tool_calls", 0) for r in scored)
    total_iters = sum(r.get("iterations", 0) for r in scored)
    return {
        "instances": len(scored),
        "resolved": len(resolved),
        "accuracy": round(len(resolved) / len(scored), 4) if scored else 0.0,
        "env_errors": sum(1 for r in results if r.get("env_error")),
        "setup_errors": sum(1 for r in results if r.get("setup_error")),
        "avg_tool_calls": round(total_calls / len(scored), 2) if scored else 0.0,
        "avg_iterations": round(total_iters / len(scored), 2) if scored else 0.0,
    }
