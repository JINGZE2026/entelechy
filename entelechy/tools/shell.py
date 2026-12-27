"""Shell command execution tool with safety guardrails."""
from __future__ import annotations

import asyncio
import logging
import os
import re
import signal
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Default timeout for commands
_DEFAULT_TIMEOUT = 30.0

# Maximum output bytes
_MAX_OUTPUT = 100_000

# Blocked command patterns (dangerous commands that should never run)
_BLOCKED_PATTERNS = [
    "rm -rf /",
    "rm -r /",
    "rm -rf ~",
    "rm -rf /users",
    "sudo rm -rf",
    "mkfs",
    "dd if=",
    ":(){ :|:& };:",
    "> /dev/sd",
    # Pipe-to-shell installers only.  The previous patterns were
    # ``curl.*|\s*sh`` / ``wget.*|\s*sh`` — as regexes these are alternations,
    # so the second branch ``\s*sh`` matched ANY command containing "sh"
    # (e.g. ``python build_dashboard.py`` → "da-sh-board") and the first branch
    # blocked every plain ``curl``/``wget`` call.  Match the real hazard only.
    r"(?:curl|wget)\b[^|]*\|\s*(?:sudo\s+)?(?:env\s+)?(?:ba|z|k|da|c)?sh\b",
    r"(?:curl|wget)\b[^|]*\|\s*(?:sudo\s+)?(?:python|python3|perl|ruby|node)\b",
    "base64 -d \\|",
    "base64 --decode \\|",
    "diskutil erase",
    "chmod -R 777 /",
    "chown -R",
    "shutdown",
    "reboot",
    "init 0",
    "init 6",
]

# Allowed command whitelist (common safe commands)
_SAFE_COMMANDS = {
    "ls", "dir", "cat", "head", "tail", "less", "more",
    "grep", "find", "wc", "sort", "uniq", "diff",
    "echo", "pwd", "whoami", "hostname", "date", "uname",
    "git", "python3", "python", "pip", "pip3", "conda",
    "node", "npm", "npx",
    "curl", "wget",
    "docker", "docker-compose",
    "make", "cmake",
    "which", "whereis", "type",
    "df", "du", "free", "top", "ps",
    "env", "printenv", "export",
    "cd",
    "mkdir", "cp", "mv", "touch", "chmod", "chown",
    "tar", "gzip", "gunzip", "zip", "unzip",
    "pytest", "coverage",
    "black", "ruff", "mypy", "flake8", "pylint",
    "open",
}

# Commands that require extra confirmation
_RISKY_COMMANDS = {
    "rm", "rmdir",
    "npm publish", "pip upload", "git push",
    "docker rm", "docker rmi", "docker system prune",
}

_SAFE_ENV_KEYS = {
    "PATH", "LANG", "LC_ALL", "LC_CTYPE", "TMPDIR", "TERM", "NO_COLOR",
    "CI", "PYTHONPATH", "VIRTUAL_ENV", "CONDA_PREFIX", "NODE_PATH",
}
_SECRET_ENV_RE = re.compile(
    r"(?:KEY|TOKEN|SECRET|PASSWORD|PASSWD|CREDENTIAL|AUTH|COOKIE|SESSION)",
    re.IGNORECASE,
)


def _workspace_root() -> Path:
    return Path(os.environ.get("ENTELECHY_WORKSPACE", os.getcwd())).expanduser().resolve()


def _resolve_cwd(cwd: str | None, workspace_root: str | Path | None = None) -> Path:
    root = Path(workspace_root).expanduser().resolve() if workspace_root else _workspace_root()
    target = Path(cwd).expanduser().resolve() if cwd else root
    try:
        target.relative_to(root)
    except ValueError as exc:
        raise PermissionError(f"Working directory is outside workspace: {target}") from exc
    if not target.is_dir():
        raise ValueError(f"Working directory does not exist: {target}")
    return target


def _restricted_environment(
    extra: dict[str, str] | None = None,
    workspace_root: str | Path | None = None,
) -> dict[str, str]:
    """Build a minimal environment without silently handing tools API keys."""
    result = {key: value for key, value in os.environ.items() if key in _SAFE_ENV_KEYS}
    result.setdefault("PATH", "/usr/local/bin:/usr/bin:/bin")
    root = Path(workspace_root).expanduser().resolve() if workspace_root else _workspace_root()
    result["HOME"] = str(root)
    result["TMPDIR"] = tempfile.gettempdir()
    result["TERM"] = "dumb"
    result["NO_COLOR"] = "1"
    for key, value in (extra or {}).items():
        if _SECRET_ENV_RE.search(key):
            raise PermissionError(f"Secret-like environment variable is not allowed: {key}")
        if not re.fullmatch(r"[A-Za-z_][A-Za-z0-9_]*", key):
            raise ValueError(f"Invalid environment variable name: {key}")
        result[key] = str(value)
    return result


def _is_blocked(command: str) -> str | None:
    """Check if a command matches a blocked pattern. Returns reason or None."""
    import re as _re
    stripped = command.strip().lower()
    for pattern in _BLOCKED_PATTERNS:
        if _re.search(pattern, stripped):
            return f"Blocked pattern: {pattern}"
    return None


def _get_base_command(command: str) -> str:
    """Extract the base command name from a command string."""
    # Remove leading whitespace
    cmd = command.strip()
    # Handle sudo
    if cmd.startswith("sudo "):
        cmd = cmd[5:].strip()
    # Handle pipes — take first command
    if "|" in cmd:
        cmd = cmd.split("|")[0].strip()
    # Handle && — take first command
    if "&&" in cmd:
        cmd = cmd.split("&&")[0].strip()
    # Handle || — take first command
    if "||" in cmd:
        cmd = cmd.split("||")[0].strip()
    # Extract command name (first token)
    parts = cmd.split()
    if parts:
        # Get the basename of the executable
        return os.path.basename(parts[0])
    return ""


def assess_risk(command: str) -> dict[str, Any]:
    """Assess the risk level of a command.

    Returns dict with level (safe/risky/blocked), reason.
    """
    blocked = _is_blocked(command)
    if blocked:
        return {"level": "blocked", "reason": blocked}

    base = _get_base_command(command)
    if base in _RISKY_COMMANDS:
        return {"level": "risky", "reason": f"Risky command: {base}"}

    # Check for pipe chains with risky commands
    for part in command.split("|"):
        part_base = _get_base_command(part)
        if part_base in _RISKY_COMMANDS:
            return {"level": "risky", "reason": f"Pipe chain contains risky command: {part_base}"}

    return {"level": "safe", "reason": "Command appears safe"}


async def shell_execute(
    command: str,
    timeout: float | None = None,
    cwd: str | None = None,
    env: dict[str, str] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute a shell command with safety checks.

    Args:
        command: Shell command to execute.
        timeout: Execution timeout in seconds (default 30).
        cwd: Working directory for the command.
        env: Additional environment variables.
        context: Execution context.

    Returns:
        Dict with exit_code, stdout, stderr, timed_out, execution_time.
    """
    import time

    # Safety check
    risk = assess_risk(command)
    if risk["level"] == "blocked":
        return {
            "success": False,
            "exit_code": -1,
            "stdout": "",
            "stderr": f"Command blocked: {risk['reason']}",
            "timed_out": False,
            "execution_time": 0,
        }

    actual_timeout = timeout or _DEFAULT_TIMEOUT
    start_time = time.time()
    ctx = context or {}
    ctx_workspace = ctx.get("workspace") or os.environ.get("ENTELECHY_WORKSPACE")
    workspace_root = Path(ctx_workspace).expanduser().resolve() if ctx_workspace else _workspace_root()

    from entelechy.core.sandbox_backend import wrap_command

    force_unavailable = bool(ctx.get("force_sandbox_unavailable"))
    allow_network = bool(ctx.get("allow_network", False))
    wrap_argv, isolation_info = wrap_command(
        command, workspace_root, allow_network=allow_network,
        force_unavailable=force_unavailable,
    )
    sandbox_info = {"network": "allow" if allow_network else "deny", **isolation_info}
    if wrap_argv is None:
        # A shell command is arbitrary code; a restricted environment / cwd
        # alone is not an isolation boundary.  Fail closed for every command
        # when no OS sandbox backend is available (matches the DSH contract).
        return {
            "success": False,
            "exit_code": -1,
            "stdout": "",
            "stderr": (
                f"Sandbox unavailable ({sandbox_info.get('reason') or 'no backend'}); "
                "command blocked (fail-closed)"
            ),
            "timed_out": False,
            "execution_time": 0,
            "risk": risk,
            "error_code": "sandbox_unavailable",
            "sandbox": sandbox_info,
            "isolation": sandbox_info,
            "isolation_integrity": sandbox_info.get("integrity", "none"),
        }

    try:
        exec_env = _restricted_environment(env, workspace_root=workspace_root)
        exec_cwd = _resolve_cwd(cwd, workspace_root=workspace_root)

        if wrap_argv is not None:
            proc = await asyncio.create_subprocess_exec(
                *wrap_argv,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(exec_cwd),
                env=exec_env,
                start_new_session=True,
            )
        else:
            proc = await asyncio.create_subprocess_shell(
                command,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                cwd=str(exec_cwd),
                env=exec_env,
                start_new_session=True,
            )

        timed_out = False
        cancelled = False
        cancel_event = ctx.get("cancel_event")
        communicate_task = asyncio.create_task(proc.communicate())
        cancel_task = (
            asyncio.create_task(cancel_event.wait())
            if cancel_event is not None and hasattr(cancel_event, "wait")
            else None
        )
        wait_set = {communicate_task}
        if cancel_task is not None:
            wait_set.add(cancel_task)
        done, _ = await asyncio.wait(
            wait_set, timeout=actual_timeout, return_when=asyncio.FIRST_COMPLETED
        )
        try:
            if cancel_task is not None and cancel_task in done:
                cancelled = True
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
                await proc.wait()
                stdout, stderr = b"", b"Command cancelled"
            elif communicate_task in done:
                stdout, stderr = communicate_task.result()
            else:
                timed_out = True
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError, OSError):
                    proc.kill()
                await proc.wait()
                stdout, stderr = b"", b"Command timed out"
        finally:
            for task in (communicate_task, cancel_task):
                if task is not None and not task.done():
                    task.cancel()
            if cancel_task is not None and not cancel_task.done():
                try:
                    await cancel_task
                except asyncio.CancelledError:
                    pass
            if not communicate_task.done():
                try:
                    await communicate_task
                except asyncio.CancelledError:
                    pass
                except Exception:
                    pass

        from entelechy.security.redaction import redact_text

        stdout_str = redact_text(stdout.decode("utf-8", errors="replace"))
        stderr_str = redact_text(stderr.decode("utf-8", errors="replace"))

        # Truncate large output
        if len(stdout_str) > _MAX_OUTPUT:
            stdout_str = stdout_str[:_MAX_OUTPUT] + "\n... [truncated]"
        if len(stderr_str) > _MAX_OUTPUT:
            stderr_str = stderr_str[:_MAX_OUTPUT] + "\n... [truncated]"

        exit_code = proc.returncode if proc.returncode is not None else -1
        elapsed = time.time() - start_time

        return {
            "success": exit_code == 0 and not timed_out and not cancelled,
            "exit_code": exit_code,
            "stdout": stdout_str,
            "stderr": stderr_str,
            "timed_out": timed_out,
            "cancelled": cancelled,
            "execution_time": round(elapsed, 3),
            "risk": risk,
            "sandbox": sandbox_info,
            "isolation": sandbox_info,
            "isolation_integrity": sandbox_info.get("integrity", "unknown"),
        }

    except Exception as exc:
        elapsed = time.time() - start_time
        return {
            "success": False,
            "exit_code": -1,
            "stdout": "",
            "stderr": str(exc),
            "timed_out": False,
            "execution_time": round(elapsed, 3),
            "risk": risk,
        }
