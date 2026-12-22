"""Execution environments for industry benchmarks.

SWE-bench-style evaluation needs a real checkout of the repository at the
instance's base commit plus a Python environment that can run its test suite.
This module caches both per ``repo@commit``:

- ``clone_repo``   — ``git clone --filter=blob:none --no-checkout`` + checkout
  of the base commit (keeps transfer small; blobs are fetched on demand).
- ``build_venv``   — a dedicated ``venv`` per repo (prefers python3.11, falls
  back to the current interpreter) with the repo installed in editable mode
  plus ``pytest``.

For the offline demo suite (``repo == "entelechy/demo-repo"``) a local copy of
``benchmarks/industry/demo_repo`` is used instead of cloning, and a single
shared demo venv is built once.
"""
from __future__ import annotations

import logging
import shutil
import subprocess
import sys
from pathlib import Path

logger = logging.getLogger("industry.envs")

HERE = Path(__file__).resolve().parent
DEMO_REPO_SRC = HERE / "demo_repo"
CACHE = HERE / "cache"

# Prefer python3.11 (best compatibility with older SWE-bench era repos).
_PY_CANDIDATES = ["python3.11", "python3.12", sys.executable]


def _which_python() -> str:
    for cand in _PY_CANDIDATES:
        try:
            subprocess.run([cand, "--version"], capture_output=True, timeout=10, check=True)
            return cand
        except Exception:
            continue
    return sys.executable


def _run(cmd: list[str], cwd: Path | None = None, timeout: int = 600) -> tuple[int, str]:
    try:
        proc = subprocess.run(
            cmd, cwd=str(cwd) if cwd else None, capture_output=True, text=True, timeout=timeout
        )
        tail = (proc.stdout + "\n" + proc.stderr).strip()[-1500:]
        return proc.returncode, tail
    except subprocess.TimeoutExpired:
        return -1, f"command timed out after {timeout}s: {cmd[0]}"
    except Exception as exc:  # pragma: no cover - defensive
        return -1, f"command failed to start: {exc}"


def repo_cache_key(instance: dict) -> str:
    return f"{instance['repo'].replace('/', '__')}__{instance['base_commit']}"


def is_demo(instance: dict) -> bool:
    return instance.get("repo") == "entelechy/demo-repo"


def prepare(instance: dict) -> dict:
    """Ensure the repo checkout + venv exist; return env info dict.

    Returns keys: repo_dir, venv_python, env_key, error (if any).
    """
    key = repo_cache_key(instance)
    if is_demo(instance):
        repo_dir = CACHE / "repos" / "demo_repo"
        if not repo_dir.exists():
            shutil.copytree(DEMO_REPO_SRC, repo_dir)
        venv_dir = CACHE / "venvs" / "demo"
        python_bin = sys.executable
        if not (venv_dir / "bin" / "python").exists():
            _run([sys.executable, "-m", "venv", str(venv_dir)], timeout=300)
            py = str(venv_dir / "bin" / "python")
            _run([py, "-m", "pip", "install", "-q", "--disable-pip-version-check", "pytest"], timeout=600)
        return {
            "repo_dir": str(repo_dir),
            "venv_python": str(venv_dir / "bin" / "python"),
            "env_key": key,
            "demo": True,
            "python_bin": python_bin,
            "error": None,
        }

    repo_dir = CACHE / "repos" / key
    if not (repo_dir / ".git").exists():
        logger.info("cloning %s @ %s", instance["repo"], instance["base_commit"])
        tmp = repo_dir.with_suffix(".tmp")
        if tmp.exists():
            shutil.rmtree(tmp)
        rc, tail = _run(
            [
                "git", "clone", "--filter=blob:none", "--no-checkout",
                f"https://github.com/{instance['repo']}.git", str(tmp),
            ],
            timeout=900,
        )
        if rc != 0:
            return {"error": f"clone failed: {tail}", "env_key": key}
        rc, tail = _run(["git", "-C", str(tmp), "checkout", instance["base_commit"]], timeout=300)
        if rc != 0:
            return {"error": f"checkout {instance['base_commit']} failed: {tail}", "env_key": key}
        tmp.rename(repo_dir)

    venv_dir = CACHE / "venvs" / key
    venv_py = venv_dir / "bin" / "python"
    if not venv_py.exists():
        logger.info("building venv for %s", key)
        py_bin = _which_python()
        rc, tail = _run([py_bin, "-m", "venv", str(venv_dir)], timeout=300)
        if rc != 0:
            return {"error": f"venv create failed: {tail}", "env_key": key, "repo_dir": str(repo_dir)}
        rc, tail = _run(
            [str(venv_py), "-m", "pip", "install", "-q", "--disable-pip-version-check", "pytest"],
            timeout=600,
        )
        # Editable install is best-effort: some old repos fail on modern pip.
        rc2, tail2 = _run([str(venv_py), "-m", "pip", "install", "-q", "-e", str(repo_dir)], timeout=900)
        if rc2 != 0:
            logger.warning("editable install failed for %s (continuing): %s", key, tail2[-300:])
    return {
        "repo_dir": str(repo_dir),
        "venv_python": str(venv_py),
        "env_key": key,
        "demo": False,
        "python_bin": str(venv_py),
        "error": None,
    }


def apply_test_patch(repo_dir: str, test_patch: str) -> tuple[bool, str]:
    """Apply the gold test patch into the checkout (SWE-bench convention)."""
    if not test_patch.strip():
        return True, "(no test patch)"
    patch_file = CACHE / "tmp_test_patch.patch"
    patch_file.write_text(test_patch, encoding="utf-8")
    rc, tail = _run(["git", "-C", repo_dir, "apply", "--whitespace=nowarn", str(patch_file)], timeout=60)
    return rc == 0, tail


def run_pytest(venv_python: str, repo_dir: str, test_id: str, timeout: int = 300) -> tuple[bool, str]:
    """Run a single pytest node; returns (passed, output_tail)."""
    rc, tail = _run(
        [venv_python, "-m", "pytest", "-q", "--no-header", "--no-summary", test_id],
        cwd=Path(repo_dir),
        timeout=timeout,
    )
    return rc == 0, tail


def clear_demo_env() -> None:
    """Remove cached demo venv (used when demo_repo changes)."""
    venv_dir = CACHE / "venvs" / "demo"
    if venv_dir.exists():
        shutil.rmtree(venv_dir)
