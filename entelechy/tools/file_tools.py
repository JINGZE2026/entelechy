"""File operation tools with safety guardrails."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Working directory jail: agent can only operate within this tree
_WORKSPACE_ROOT = Path(os.getcwd()).resolve()


def _resolve_path(path: str) -> Path:
    """Resolve a path and enforce workspace jail."""
    target = Path(path).expanduser().resolve()
    if not str(target).startswith(str(_WORKSPACE_ROOT)):
        raise PermissionError(
            f"Path '{path}' is outside the allowed workspace '{_WORKSPACE_ROOT}'"
        )
    return target


async def file_read(
    path: str,
    offset: int = 0,
    limit: int = 1000,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Read a text file.

    Args:
        path: Relative or absolute file path (jailed to workspace).
        offset: Line offset to start reading (0-indexed).
        limit: Maximum lines to read.
        context: Execution context.

    Returns:
        Dict with content, lines_read, total_lines (approx), path.
    """
    target = _resolve_path(path)
    if not target.exists():
        return {"success": False, "error": f"File not found: {path}", "content": None}
    if not target.is_file():
        return {"success": False, "error": f"Not a file: {path}", "content": None}

    try:
        with open(target, "r", encoding="utf-8", errors="replace") as f:
            lines = f.readlines()
        total = len(lines)
        selected = lines[offset : offset + limit]
        content = "".join(selected)
        return {
            "success": True,
            "content": content,
            "lines_read": len(selected),
            "total_lines": total,
            "path": str(target),
        }
    except Exception as exc:
        logger.exception("file_read failed")
        return {"success": False, "error": str(exc), "content": None}


async def file_write(
    path: str,
    content: str,
    mode: str = "write",
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Write content to a file.

    Args:
        path: Relative or absolute file path (jailed to workspace).
        content: Text content to write.
        mode: 'write' (overwrite) or 'append'.
        context: Execution context.

    Returns:
        Dict with success status, bytes_written, path.
    """
    target = _resolve_path(path)
    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        file_mode = "w" if mode == "write" else "a"
        with open(target, file_mode, encoding="utf-8") as f:
            f.write(content)
        return {
            "success": True,
            "bytes_written": len(content.encode("utf-8")),
            "path": str(target),
        }
    except Exception as exc:
        logger.exception("file_write failed")
        return {"success": False, "error": str(exc), "bytes_written": 0}


async def file_list(
    path: str = ".",
    pattern: str = "*",
    recursive: bool = False,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """List files in a directory.

    Args:
        path: Directory path (jailed to workspace).
        pattern: Glob pattern to filter files.
        recursive: Whether to search recursively.
        context: Execution context.

    Returns:
        Dict with files list.
    """
    target = _resolve_path(path)
    if not target.is_dir():
        return {"success": False, "error": f"Not a directory: {path}", "files": []}

    try:
        if recursive:
            matches = list(target.rglob(pattern))
        else:
            matches = list(target.glob(pattern))
        files = [
            {
                "name": p.name,
                "path": str(p.relative_to(_WORKSPACE_ROOT)),
                "is_dir": p.is_dir(),
                "size": p.stat().st_size if p.is_file() else None,
            }
            for p in matches
        ]
        return {"success": True, "files": files, "count": len(files)}
    except Exception as exc:
        logger.exception("file_list failed")
        return {"success": False, "error": str(exc), "files": []}
