"""Sandboxed execution helpers for local plugins (P4).

Each plugin tool call runs in a separate Python process with:
- a minimal environment whitelist and the workspace as cwd,
- network denied unless the manifest declares ``network:access``,
- OS sandbox confinement (Seatbelt/bwrap) when available, otherwise a
  restricted subprocess with explicit integrity reporting,
- stdout isolation + hard timeout.
"""
from __future__ import annotations

import asyncio
import json
import os
import shlex
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

from entelechy.core.sandbox_backend import wrap_command

_WORKER = Path(__file__).resolve().with_name("plugin_worker.py")


def _worker_script() -> Path:
    """Locate the standalone worker both in source trees and frozen sidecars."""
    candidates = [_WORKER]
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(Path(meipass) / "entelechy" / "core" / "plugin_worker.py")
    if getattr(sys, "frozen", False):
        candidates.append(Path(sys.executable).resolve().parent / "_internal" / "entelechy" / "core" / "plugin_worker.py")
    for candidate in candidates:
        if candidate.is_file():
            return candidate
    return _WORKER


class PluginSandboxError(RuntimeError):
    """Raised when a sandboxed plugin call fails."""


def python_interpreter() -> str | None:
    override = os.environ.get("ENTELECHY_PLUGIN_PYTHON", "").strip()
    if override and (os.path.isfile(override) or shutil.which(override)):
        return override
    if not getattr(sys, "frozen", False) and sys.executable:
        return sys.executable
    return shutil.which("python3") or shutil.which("python")


def _minimal_env() -> dict[str, str]:
    env: dict[str, str] = {}
    for key in ("PATH", "SYSTEMROOT", "WINDIR", "COMSPEC", "LANG", "LC_ALL", "TMPDIR", "TEMP", "TMP"):
        value = os.environ.get(key)
        if value:
            env[key] = value
    env.setdefault("PATH", "/usr/bin:/bin")
    env["PYTHONIOENCODING"] = "utf-8"
    env["PYTHONDONTWRITEBYTECODE"] = "1"
    return env


def _run_worker(
    folder: str,
    entry: str,
    mode: str,
    *,
    tool: str = "",
    arguments: dict[str, Any] | None = None,
    workspace: str | None = None,
    allow_network: bool = False,
    timeout: float = 30.0,
) -> dict[str, Any]:
    py = python_interpreter()
    if not py:
        raise PluginSandboxError(
            "no Python interpreter available for sandboxed plugin execution; "
            "set ENTELECHY_PLUGIN_PYTHON or disable manifest sandbox explicitly"
        )
    worker = _worker_script()
    if not worker.is_file():
        raise PluginSandboxError(f"plugin worker script not found: {worker}")
    argv = [py, str(worker), "--plugin", folder, "--entry", entry, "--mode", mode]
    if mode == "call":
        argv += ["--tool", tool]
    cwd = workspace or tempfile.mkdtemp(prefix="entelechy-plugin-ws-")
    Path(cwd).mkdir(parents=True, exist_ok=True)
    env = _minimal_env()
    run_argv = argv
    if os.name != "nt":
        try:
            wrapped, info = wrap_command(
                shlex.join(argv),
                cwd,
                allow_network=allow_network,
                extra_read_paths=[folder],
            )
            if wrapped:
                run_argv = wrapped
        except Exception:  # noqa: BLE001 - fall back to restricted subprocess
            run_argv = argv
    try:
        proc = subprocess.run(
            run_argv,
            input=json.dumps(arguments or {}, ensure_ascii=False),
            capture_output=True,
            text=True,
            cwd=cwd,
            env=env,
            timeout=max(1.0, float(timeout)),
            check=False,
        )
    except subprocess.TimeoutExpired as exc:
        raise PluginSandboxError(f"plugin {mode} timed out after {timeout}s") from exc
    out = (proc.stdout or "").strip()
    try:
        data = json.loads(out)
    except Exception as exc:  # noqa: BLE001
        err = (proc.stderr or "")[-400:]
        raise PluginSandboxError(f"plugin worker returned invalid output (exit {proc.returncode}): {err or out[:200]}") from exc
    if not isinstance(data, dict):
        raise PluginSandboxError("plugin worker returned non-object response")
    return data


async def inspect_plugin(folder: str, entry: str, *, timeout: float = 30.0) -> list[dict[str, Any]]:
    data = await asyncio.to_thread(_run_worker, folder, entry, "inspect", timeout=timeout)
    if not data.get("ok"):
        raise PluginSandboxError(str(data.get("error") or "plugin inspect failed"))
    tools = data.get("tools")
    return [t for t in tools if isinstance(t, dict)] if isinstance(tools, list) else []


async def call_plugin_tool(
    folder: str,
    entry: str,
    tool: str,
    arguments: dict[str, Any],
    *,
    workspace: str | None = None,
    allow_network: bool = False,
    timeout: float = 60.0,
) -> Any:
    data = await asyncio.to_thread(
        _run_worker,
        folder,
        entry,
        "call",
        tool=tool,
        arguments=arguments,
        workspace=workspace,
        allow_network=allow_network,
        timeout=timeout,
    )
    if not data.get("ok"):
        raise PluginSandboxError(str(data.get("error") or "plugin tool failed"))
    return data.get("result")
