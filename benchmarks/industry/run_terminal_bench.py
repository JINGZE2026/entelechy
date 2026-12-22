"""Terminal-Bench runner (Docker-gated).

Terminal-Bench 2.x evaluates agents on realistic terminal tasks and is
executed inside Docker containers. On this machine Docker is unavailable, so
this runner fails fast with instructions instead of pretending to work.

Usage (on a Docker host):
    pip install terminal-bench
    .venv/bin/python benchmarks/industry/run_terminal_bench.py --tasks 20
"""
from __future__ import annotations

import argparse
import shutil
import subprocess
import sys

DOCKER_REQUIRED = "Terminal-Bench requires Docker (container sandbox)."


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__)
    ap.add_argument("--tasks", type=int, default=20)
    ap.add_argument("--image", type=str, default="")
    args = ap.parse_args()

    if shutil.which("docker") is None or subprocess.run(
        ["docker", "info"], capture_output=True, timeout=30
    ).returncode != 0:
        sys.exit(
            f"{DOCKER_REQUIRED}\n"
            "当前机器无可用 Docker，Terminal-Bench 无法在本机运行。\n"
            "在具备 Docker 的机器上：\n"
            "  1) pip install terminal-bench\n"
            "  2) 本 runner 会调用官方 CLI 评估（子集 + 指定镜像）。\n"
            "或先用离线 demo 套件验证 SWE/GAIA 管线（本仓库 run_swe.py --demo）。"
        )

    # Docker host: delegate to the official CLI on a task subset.
    cmd = ["tb", "run", f"--max-tasks={args.tasks}"]
    if args.image:
        cmd.append(f"--image={args.image}")
    print("running:", " ".join(cmd))
    raise SystemExit(subprocess.call(cmd))


if __name__ == "__main__":
    main()
