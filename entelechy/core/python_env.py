"""Managed Python environment helpers for data-science workloads.

The frozen desktop sidecar ships pandas/numpy/matplotlib, but not the heavier
econometrics stack (scipy / statsmodels / scikit-learn).  Rather than bloating
the app bundle (and slowing PyInstaller one-file startup), we provision an
optional managed virtualenv at ``~/.entelechy/science-venv`` on demand and
prefer it (or an already-installed conda/homebrew Python with the full stack)
when resolving the interpreter for ``code_execute`` and terminals.
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

SCIENCE_VENV = os.path.join(os.path.expanduser("~"), ".entelechy", "science-venv")
SCIENCE_PACKAGES = (
    "numpy", "pandas", "scipy", "statsmodels", "scikit-learn", "matplotlib",
    "openpyxl", "xlrd",
)
_PROBE_FULL = (
    "import numpy, pandas, scipy, statsmodels, sklearn, matplotlib, openpyxl, xlrd; "
    "print('science-ok')"
)
_PROBE_SIMPLE = "import sys;print(sys.version_info[0]*100+sys.version_info[1])"
_probe_cache: dict[str, bool] = {}


def science_venv_python() -> Optional[str]:
    if not os.path.isdir(SCIENCE_VENV):
        return None
    for name in ("python", "python3"):
        cand = os.path.join(SCIENCE_VENV, "bin", name)
        if os.path.isfile(cand):
            return cand
    exe = os.path.join(SCIENCE_VENV, "Scripts", "python.exe")
    return exe if os.path.isfile(exe) else None


def _clean_env() -> dict[str, str]:
    return {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.path.expanduser("~"),
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        "LANG": os.environ.get("LANG", "en_US.UTF-8"),
        "PYTHONUNBUFFERED": "1",
    }


def venv_has_science(py: str) -> bool:
    if not py or not os.path.isfile(py):
        return False
    key = os.path.realpath(py)
    if key in _probe_cache:
        return _probe_cache[key]
    try:
        completed = subprocess.run(
            [py, "-c", _PROBE_FULL],
            capture_output=True,
            timeout=25,
            env=_clean_env(),
        )
        ok = completed.returncode == 0 and b"science-ok" in (completed.stdout or b"")
    except Exception:
        ok = False
    _probe_cache[key] = ok
    return ok


def _is_runnable_python(py: str) -> Optional[int]:
    if not py or not os.path.isfile(py):
        return None
    try:
        completed = subprocess.run(
            [py, "-c", _PROBE_SIMPLE],
            capture_output=True,
            timeout=8,
            env=_clean_env(),
        )
        if completed.returncode != 0:
            return None
        return int((completed.stdout or b"").decode().strip().splitlines()[-1])
    except Exception:
        return None


def candidate_pythons() -> list[str]:
    home = os.path.expanduser("~")
    candidates: list[str] = []
    if not getattr(sys, "frozen", False) and sys.executable:
        candidates.append(sys.executable)
    candidates += [
        os.path.join(home, "anaconda3", "bin", "python3"),
        os.path.join(home, "miniconda3", "bin", "python3"),
        "/opt/anaconda3/bin/python3",
        "/opt/homebrew/bin/python3",
        "/usr/local/bin/python3",
        shutil.which("python3") or "",
        shutil.which("python") or "",
        "/usr/bin/python3",
    ]
    seen: set[str] = set()
    out: list[str] = []
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        if os.path.isfile(cand):
            out.append(cand)
    return out


def detect_science_python() -> Optional[str]:
    """Return an interpreter that can import the full data-science stack.

    Explicit ``ENTELECHY_PYTHON`` always wins (even without the full stack) so
    users can pin their own environment.
    """
    override = os.environ.get("ENTELECHY_PYTHON", "").strip()
    if override and _is_runnable_python(override) is not None:
        return override
    venv_py = science_venv_python()
    if venv_py and venv_has_science(venv_py):
        return venv_py
    for cand in candidate_pythons():
        if venv_has_science(cand):
            return cand
    return None


def science_status() -> dict:
    venv_py = science_venv_python()
    ready = bool(venv_py and venv_has_science(venv_py))
    detected = detect_science_python()
    if ready:
        msg = f"科学计算环境就绪：{venv_py}"
    elif detected:
        msg = f"检测到可用科学计算 Python：{detected}（如需完全托管环境可调用安装接口）"
    else:
        msg = "未检测到含 scipy/statsmodels/scikit-learn 的 Python 环境，可调用 POST /python/install-science 安装托管环境。"
    return {
        "venv_python": venv_py,
        "venv_ready": ready,
        "detected_python": detected,
        "packages": list(SCIENCE_PACKAGES),
        "message": msg,
    }


async def _run(cmd: list[str], label: str, timeout: float = 1200,
               env: dict | None = None) -> str:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=env or _clean_env(),
        start_new_session=True,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            if hasattr(os, "killpg"):
                os.killpg(proc.pid, 9)
            else:
                proc.kill()
        except Exception:
            proc.kill()
        try:
            await asyncio.wait_for(proc.wait(), timeout=3.0)
        except Exception:
            pass
        raise RuntimeError(f"{label} 超时（{int(timeout)}s）")
    out = (stdout or b"").decode("utf-8", "replace")
    if proc.returncode != 0:
        raise RuntimeError(f"{label} 失败 (exit={proc.returncode}): {out[-1500:]}")
    return out


def _bootstrap_candidates() -> list[str]:
    """Python 3.9+ interpreters usable to create the managed venv."""
    out: list[tuple[int, str]] = []
    env_py = os.environ.get("ENTELECHY_PYTHON", "").strip()
    seeded = ([env_py] if env_py else []) + candidate_pythons()
    seen: set[str] = set()
    for cand in seeded:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        ver = _is_runnable_python(cand)
        if ver is not None and ver >= 309:
            out.append((ver, cand))
    out.sort(key=lambda item: item[0], reverse=True)
    return [cand for _, cand in out]


async def install_science_env() -> dict:
    """Create (or repair) the managed science venv and install the stack."""
    venv_py = science_venv_python()
    if venv_py and venv_has_science(venv_py):
        return {
            "ok": True,
            "already_installed": True,
            "python": venv_py,
            "packages": list(SCIENCE_PACKAGES),
            "message": "科学计算环境已就绪。",
        }
    bases = _bootstrap_candidates()
    if not bases:
        return {"ok": False, "message": "未找到可用的 Python 3.9+ 解释器，无法创建科学计算环境。"}
    last_error = ""
    for base in bases:
        if os.path.isdir(SCIENCE_VENV):
            shutil.rmtree(SCIENCE_VENV, ignore_errors=True)
        try:
            await _run([base, "-m", "venv", SCIENCE_VENV], "创建科学计算虚拟环境", timeout=180)
        except Exception as exc:
            last_error = str(exc)
            continue
        py = science_venv_python()
        if not py:
            last_error = "虚拟环境创建后未找到 python 解释器"
            continue
        # Do not spend minutes upgrading pip from the default index; the
        # venv's bundled pip is sufficient. Try the official PyPI index first
        # (observed reliable and fast from the desktop backend), then fall
        # back to the Aliyun mirror for networks where PyPI is slow/blocked.
        pip_base = [py, "-m", "pip", "install", "-q", "--disable-pip-version-check",
                    "--no-input", "--timeout", "30", "--retries", "2"]
        try:
            await _run(
                [*pip_base, *SCIENCE_PACKAGES],
                "安装科学计算依赖(官方源)", timeout=1200,
            )
        except Exception as exc:
            last_error = str(exc)
            try:
                await _run(
                    [*pip_base, "-i", "https://mirrors.aliyun.com/pypi/simple/", *SCIENCE_PACKAGES],
                    "安装科学计算依赖(镜像源)", timeout=1200,
                )
            except Exception as exc2:
                last_error = f"{exc2}"
                continue
        _probe_cache.pop(os.path.realpath(py), None)
        if venv_has_science(py):
            return {
                "ok": True,
                "already_installed": False,
                "python": py,
                "packages": list(SCIENCE_PACKAGES),
                "message": "科学计算环境安装完成：numpy/pandas/scipy/statsmodels/scikit-learn/matplotlib/openpyxl/xlrd。",
            }
        last_error = "依赖安装后导入校验失败"
    return {"ok": False, "message": f"科学计算环境安装失败：{last_error or '未知错误'}"}
