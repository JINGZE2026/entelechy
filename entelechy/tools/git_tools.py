"""Git operation tools for code project workflows."""
from __future__ import annotations

import asyncio
import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Default timeout for git commands
_GIT_TIMEOUT = 30.0

# Git binary path — resolve at import time to handle macOS Xcode CLT issues
_GIT_BIN: str | None = None


def _resolve_git_bin() -> str | None:
    """Find a working git binary, handling macOS Xcode CLT edge cases."""
    import subprocess
    import shutil

    # Try common paths in order (homebrew > /usr/local > system)
    candidates = [
        shutil.which("git") or "",
        "/opt/homebrew/bin/git",
        "/usr/local/bin/git",
        "/usr/bin/git",
    ]
    seen = set()
    for path in candidates:
        if not path or path in seen:
            continue
        seen.add(path)
        try:
            r = subprocess.run(
                [path, "--version"],
                capture_output=True, text=True, timeout=10,
            )
            if r.returncode == 0 and "git version" in r.stdout.lower():
                return path
        except Exception:
            pass
    return None


# Lazy: resolve on first use so runtime installs (e.g. Xcode CLT) take effect
_GIT_BIN_RESOLVED: bool = False


def _ensure_git_bin() -> str | None:
    """Lazily resolve git binary on first use."""
    global _GIT_BIN, _GIT_BIN_RESOLVED
    if not _GIT_BIN_RESOLVED:
        _GIT_BIN = _resolve_git_bin()
        _GIT_BIN_RESOLVED = True
        if _GIT_BIN:
            logger.info(f"git binary resolved: {_GIT_BIN}")
        else:
            logger.warning("git binary not found")
    return _GIT_BIN


def _get_repo_root(path: str | None = None) -> Path:
    """Resolve repository root from given path or cwd."""
    base = Path(path or os.getcwd()).resolve()
    return base


async def _git(
    *args: str,
    cwd: str | None = None,
    timeout: float = _GIT_TIMEOUT,
) -> dict[str, Any]:
    """Run a git command and return structured result."""
    if _ensure_git_bin() is None:
        return {
            "success": False,
            "stdout": "",
            "stderr": "git is not available (no Xcode CLT or homebrew git found)",
            "exit_code": -1,
        }
    cmd = [_GIT_BIN] + list(args)
    try:
        proc = await asyncio.create_subprocess_exec(
            *cmd,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            cwd=cwd or os.getcwd(),
        )
        stdout, stderr = await asyncio.wait_for(
            proc.communicate(), timeout=timeout
        )
        out = stdout.decode("utf-8", errors="replace").strip()
        err = stderr.decode("utf-8", errors="replace").strip()
        return {
            "success": proc.returncode == 0,
            "stdout": out,
            "stderr": err,
            "exit_code": proc.returncode,
        }
    except asyncio.TimeoutError:
        return {"success": False, "stdout": "", "stderr": f"Git command timed out after {timeout}s", "exit_code": -1}
    except FileNotFoundError:
        return {"success": False, "stdout": "", "stderr": "git is not installed or not in PATH", "exit_code": -1}
    except Exception as exc:
        return {"success": False, "stdout": "", "stderr": str(exc), "exit_code": -1}


async def git_status(
    path: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Show working tree status.

    Returns branch, staged/unstaged/untracked file counts, and full status output.
    """
    cwd = str(_get_repo_root(path))
    result = await _git("status", "--porcelain=v2", "--branch", cwd=cwd)
    if not result["success"]:
        return result

    # Parse porcelain v2 output
    branch = "unknown"
    staged = 0
    unstaged = 0
    untracked = 0
    lines = result["stdout"].splitlines()
    for line in lines:
        if line.startswith("# branch.head"):
            branch = line.split()[-1]
        elif line.startswith("1 ") or line.startswith("2 "):
            # Changed entry: XY where X is index (staged), Y is worktree (unstaged)
            parts = line.split()
            if len(parts) >= 2:
                xy = parts[1] if line.startswith("1 ") else ""
                if len(xy) >= 2:
                    if xy[0] != "." and xy[0] != "?":
                        staged += 1
                    if xy[1] != "." and xy[1] != "?":
                        unstaged += 1
        elif line.startswith("? "):
            untracked += 1

    # Also get the human-readable status for display
    pretty = await _git("status", cwd=cwd)

    return {
        "success": True,
        "branch": branch,
        "staged": staged,
        "unstaged": unstaged,
        "untracked": untracked,
        "status": pretty["stdout"],
    }


async def git_diff(
    path: str | None = None,
    staged: bool = False,
    file: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Show changes between commits, commit and working tree, etc.

    Args:
        path: Repository root path.
        staged: If True, show staged changes (--cached).
        file: Optional specific file to diff.
    """
    cwd = str(_get_repo_root(path))
    args = ["diff"]
    if staged:
        args.append("--cached")
    if file:
        args.append("--")
        args.append(file)
    result = await _git(*args, cwd=cwd)
    if result["success"]:
        result["diff"] = result["stdout"]
    return result


async def git_log(
    path: str | None = None,
    n: int = 10,
    oneline: bool = True,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Show commit history.

    Args:
        path: Repository root path.
        n: Number of commits to show.
        oneline: Use --oneline format.
    """
    cwd = str(_get_repo_root(path))
    args = ["log", f"-{n}"]
    if oneline:
        args.append("--oneline")
    result = await _git(*args, cwd=cwd)
    return result


async def git_add(
    files: list[str] | str = ".",
    path: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Stage files for commit.

    Args:
        files: File path(s) to add. Default "." adds all.
        path: Repository root path.
    """
    cwd = str(_get_repo_root(path))
    if isinstance(files, str):
        files = [files]
    result = await _git("add", *files, cwd=cwd)
    return result


async def git_commit(
    message: str,
    path: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Commit staged changes.

    Args:
        message: Commit message.
        path: Repository root path.
    """
    cwd = str(_get_repo_root(path))
    result = await _git("commit", "-m", message, cwd=cwd)
    return result


async def git_branch(
    path: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """List branches and indicate current branch."""
    cwd = str(_get_repo_root(path))
    result = await _git("branch", cwd=cwd)
    return result


async def git_show(
    ref: str = "HEAD",
    path: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Show commit details for a given ref.

    Args:
        ref: Git ref (commit hash, branch name, HEAD, etc.).
        path: Repository root path.
    """
    cwd = str(_get_repo_root(path))
    result = await _git("show", "--stat", ref, cwd=cwd)
    return result


async def git_stash(
    action: str = "list",
    path: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Manage git stash (list, push, pop).

    Args:
        action: One of 'list', 'push', 'pop'.
        path: Repository root path.
    """
    cwd = str(_get_repo_root(path))
    if action == "list":
        result = await _git("stash", "list", cwd=cwd)
    elif action == "push":
        result = await _git("stash", "push", cwd=cwd)
    elif action == "pop":
        result = await _git("stash", "pop", cwd=cwd)
    else:
        return {"success": False, "stdout": "", "stderr": f"Unknown stash action: {action}"}
    return result
