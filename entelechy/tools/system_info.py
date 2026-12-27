"""System information tools for Entelechy.

Provides system information and file metadata capabilities.
"""

from __future__ import annotations

import json
import logging
import platform
import sys
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


async def get_system_info(
    include_python: bool = True,
    include_hardware: bool = True,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Get system information.

    Args:
        include_python: Whether to include Python information.
        include_hardware: Whether to include hardware information.
        context: Execution context.

    Returns:
        Dict with system information.
    """
    try:
        info = {
            "os": {
                "system": platform.system(),
                "node": platform.node(),
                "release": platform.release(),
                "version": platform.version(),
                "machine": platform.machine(),
                "processor": platform.processor(),
            },
        }

        if include_python:
            info["python"] = {
                "version": sys.version,
                "version_info": {
                    "major": sys.version_info.major,
                    "minor": sys.version_info.minor,
                    "micro": sys.version_info.micro,
                },
                "executable": sys.executable,
                "platform": sys.platform,
            }

        if include_hardware:
            # TODO: Use psutil for more detailed hardware info
            import os
            info["hardware"] = {
                "cpu_count": os.cpu_count(),
            }

        return {
            "success": True,
            "system_info": info,
        }

    except Exception as exc:
        logger.error("get_system_info failed: %s", exc)
        return {"success": False, "error": str(exc)}


def _candidate_paths(file_path: str | Path, context: dict[str, Any] | None) -> list[Path]:
    """Resolve a path with the same semantics as the file tools (B6).

    Relative paths are tried against the workspace root first, then the
    generated directory and the process cwd.  Previously a bare ``Path()``
    made ``get_file_info("report.docx")`` fail with "File not found" even
    though ``file_read``/``artifact_export`` accepted the same relative path.
    """
    raw = Path(str(file_path)).expanduser()
    if raw.is_absolute():
        return [raw]
    roots: list[Path] = []
    ws = str((context or {}).get("workspace") or "").strip()
    if ws:
        roots.append(Path(ws).expanduser())
    try:
        from entelechy.tools.document_gen import get_generated_dir

        roots.append(get_generated_dir())
    except Exception:  # noqa: BLE001
        pass
    try:
        roots.append(Path.cwd())
    except OSError:
        pass
    candidates: list[Path] = []
    for root in roots:
        cand = root / raw
        if cand not in candidates:
            candidates.append(cand)
    return candidates


def _resolve_existing(file_path: str | Path, context: dict[str, Any] | None) -> tuple[Path | None, list[str]]:
    candidates = _candidate_paths(file_path, context)
    for cand in candidates:
        try:
            if cand.exists():
                return cand.resolve(), [str(c) for c in candidates]
        except OSError:
            continue
    return None, [str(c) for c in candidates]


async def get_file_info(
    file_path: str | Path,
    include_hash: bool = False,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Get detailed information about a file.

    Args:
        file_path: Path to the file (relative paths resolve against the
            current workspace, like file_read/file_write).
        include_hash: Whether to compute file hash (MD5, SHA256).
        context: Execution context.

    Returns:
        Dict with file information.
    """
    try:
        path, searched = _resolve_existing(file_path, context)
        if path is None:
            return {
                "success": False,
                "error": f"File not found: {file_path}",
                "searched": searched[:4],
            }

        import os
        import time

        stat = path.stat()
        info = {
            "path": str(path),
            "name": path.name,
            "suffix": path.suffix,
            "size": stat.st_size,
            "size_human": _format_size(stat.st_size),
            "created": time.ctime(stat.st_ctime),
            "modified": time.ctime(stat.st_mtime),
            "accessed": time.ctime(stat.st_atime),
            "is_file": path.is_file(),
            "is_dir": path.is_dir(),
            "is_symlink": path.is_symlink(),
        }

        if include_hash and path.is_file():
            import hashlib
            md5 = hashlib.md5(usedforsecurity=False)
            sha256 = hashlib.sha256()
            with open(path, "rb") as f:
                for chunk in iter(lambda: f.read(4096), b""):
                    md5.update(chunk)
                    sha256.update(chunk)
            info["hashes"] = {
                "md5": md5.hexdigest(),
                "sha256": sha256.hexdigest(),
            }

        return {
            "success": True,
            "file_info": info,
        }

    except Exception as exc:
        logger.error("get_file_info failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def get_directory_tree(
    directory_path: str | Path,
    max_depth: int = 3,
    include_files: bool = True,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Get directory tree structure.

    Args:
        directory_path: Path to the directory.
        max_depth: Maximum depth to traverse.
        include_files: Whether to include files in the tree.
        context: Execution context.

    Returns:
        Dict with directory tree.
    """
    try:
        base = Path(str(directory_path or "."))
        if not base.is_absolute():
            root = str((context or {}).get("workspace") or "").strip()
            path, _searched = _resolve_existing(base, context)
            if path is None:
                path = Path(root).expanduser() / base if root else base
        else:
            path = base
        if not path.exists():
            return {
                "success": False,
                "error": f"Directory not found: {directory_path}",
            }

        if not path.is_dir():
            return {
                "success": False,
                "error": f"Not a directory: {directory_path}",
            }

        tree = _build_tree(path, max_depth=max_depth, include_files=include_files)

        return {
            "success": True,
            "tree": tree,
            "root": str(path),
        }

    except Exception as exc:
        logger.error("get_directory_tree failed: %s", exc)
        return {"success": False, "error": str(exc)}


def _build_tree(
    path: Path,
    max_depth: int = 3,
    include_files: bool = True,
    current_depth: int = 0,
) -> dict[str, Any]:
    """Recursively build directory tree."""
    if current_depth >= max_depth:
        return {"name": path.name, "truncated": True}

    tree = {
        "name": path.name,
        "type": "directory",
        "children": [],
    }

    try:
        for child in sorted(path.iterdir()):
            if child.is_dir():
                tree["children"].append(
                    _build_tree(child, max_depth, include_files, current_depth + 1)
                )
            elif include_files and child.is_file():
                tree["children"].append({
                    "name": child.name,
                    "type": "file",
                    "size": child.stat().st_size,
                })
    except PermissionError:
        tree["error"] = "Permission denied"

    return tree


def _format_size(size_bytes: int) -> str:
    """Format file size in human-readable format."""
    for unit in ["B", "KB", "MB", "GB", "TB"]:
        if size_bytes < 1024.0:
            return f"{size_bytes:.2f} {unit}"
        size_bytes /= 1024.0
    return f"{size_bytes:.2f} PB"
