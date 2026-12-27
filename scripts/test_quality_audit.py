#!/usr/bin/env python3
"""Report and ratchet test-suite composition.

"Static guard" files read production source text and assert strings/CSS
selectors exist. They are cheap but do not prove runtime behavior. This audit
keeps their count from growing while encouraging behavioral tests instead.
"""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
TESTS = ROOT / "tests"

# Ratchet ceilings after the P2 static-guard slimming pass: 24 historical
# CSS/UI one-off static files were removed in favour of the bundle generator
# check + 31 frontend behavioural test files (147+ tests).
MAX_STATIC_GUARD_FILES = 50
MAX_PURE_STATIC_FILES = 12
MIN_BEHAVIORAL_FILES = 143

_BEHAVIOR_MARKERS = (
    "TestClient",
    "asyncio",
    "@pytest.mark.asyncio",
    "monkeypatch",
    "tmp_path",
    "await ",
    "subprocess.run",
)


def classify() -> dict[str, object]:
    files = sorted(TESTS.glob("test_*.py"))
    static_guard: list[str] = []
    pure_static: list[str] = []
    behavioral: list[str] = []
    for path in files:
        text = path.read_text(encoding="utf-8", errors="ignore")
        reads_source = "read_text(" in text
        has_behavior = any(marker in text for marker in _BEHAVIOR_MARKERS)
        if reads_source:
            static_guard.append(path.name)
        if reads_source and not has_behavior:
            pure_static.append(path.name)
        if has_behavior:
            behavioral.append(path.name)
    return {
        "total": len(files),
        "static_guard": static_guard,
        "pure_static": pure_static,
        "behavioral": behavioral,
    }


def audit() -> tuple[dict[str, object], list[str]]:
    stats = classify()
    problems: list[str] = []
    if len(stats["static_guard"]) > MAX_STATIC_GUARD_FILES:
        problems.append(
            f"static-guard test files grew to {len(stats['static_guard'])} "
            f"(ceiling {MAX_STATIC_GUARD_FILES}); add a behavioral test instead"
        )
    if len(stats["pure_static"]) > MAX_PURE_STATIC_FILES:
        problems.append(
            f"pure-static test files grew to {len(stats['pure_static'])} "
            f"(ceiling {MAX_PURE_STATIC_FILES}); replace one with a behavior test"
        )
    if len(stats["behavioral"]) < MIN_BEHAVIORAL_FILES:
        problems.append(
            f"behavioral test files dropped to {len(stats['behavioral'])} "
            f"(floor {MIN_BEHAVIORAL_FILES})"
        )
    return stats, problems


def main() -> int:
    parser = argparse.ArgumentParser(description="Audit test-suite composition")
    parser.add_argument("--check", action="store_true", help="exit non-zero when ratchet is violated")
    args = parser.parse_args()
    stats, problems = audit()
    print(
        "TEST_QUALITY_AUDIT "
        f"total={stats['total']} static_guard={len(stats['static_guard'])} "
        f"pure_static={len(stats['pure_static'])} behavioral={len(stats['behavioral'])}"
    )
    if problems:
        for item in problems:
            print(f"TEST_QUALITY_FAIL: {item}", file=sys.stderr)
        return 1 if args.check else 0
    if args.check:
        print("TEST_QUALITY_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
