"""File operation tools with safety guardrails."""
from __future__ import annotations

import logging
import os
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Working directory jail: agent can only operate within this tree
# Can be overridden via ENTLECHY_WORKSPACE env var for configurable workspace
_WORKSPACE_ROOT = Path(os.environ.get("ENTELECHY_WORKSPACE", os.getcwd())).resolve()

# The entelechy package directory itself is off-limits for writes
# (prevents self-modification attacks via __init__.py overwrites)
_ENTERLECHY_PKG_DIR = Path(__file__).resolve().parent.parent

# Sensitive paths that should NEVER be read (system internals)
_SENSITIVE_READ_PATHS = [
    _ENTERLECHY_PKG_DIR,                    # Entelechy source code
    Path(os.path.expanduser("~/.ssh")),    # SSH keys
    Path(os.path.expanduser("~/.kimi")),    # Kimi configuration
    Path(os.path.expanduser("~/.aws")),    # AWS credentials
    Path(os.path.expanduser("~/.kube")),   # Kubernetes configs
    Path(os.path.expanduser("~/.config")), # User config
]


def _resolve_path(path: str, *, allow_write: bool = True, context: dict[str, Any] | None = None) -> Path:
    """Resolve a path and enforce workspace jail + sensitive path blocks.

    Uses Path.resolve() to defeat symlink escapes, then checks that
    the resolved path is still within the workspace root AND not inside
    any sensitive system paths.
    """
    workspace_root = Path((context or {}).get("workspace") or _WORKSPACE_ROOT).expanduser().resolve()
    target = Path(path).expanduser()
    if not target.is_absolute():
        target = workspace_root / target
    target = target.resolve()

    # 1) Workspace jail: resolved path must be under workspace root
    try:
        target.relative_to(workspace_root)
    except ValueError:
        raise PermissionError(
            f"Path '{path}' resolves to '{target}', which is outside "
            f"the allowed workspace '{workspace_root}'"
        )

    # 2) Never allow writes into the entelechy package itself
    if allow_write:
        try:
            target.relative_to(_ENTERLECHY_PKG_DIR)
            # If we get here, target is inside entelechy package
            raise PermissionError(
                f"Path '{path}' is inside the entelechy package directory "
                f"({target}) — writing here is forbidden to prevent self-modification."
            )
        except ValueError:
            pass  # target is NOT inside entelechy pkg → OK

    # 3) NEVER allow reads from sensitive system paths (regardless of write mode)
    for sensitive_path in _SENSITIVE_READ_PATHS:
        try:
            target.relative_to(sensitive_path)
            raise PermissionError(
                f"Path '{path}' resolves to '{target}', which is a sensitive "
                f"system path. Reading from or writing to this location is forbidden."
            )
        except ValueError:
            pass  # target is NOT inside this sensitive path → OK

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
    target = _resolve_path(path, context=context)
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
    target = _resolve_path(path, allow_write=True, context=context)
    target.parent.mkdir(parents=True, exist_ok=True)

    try:
        file_mode = "w" if mode == "write" else "a"
        with open(target, file_mode, encoding="utf-8") as f:
            f.write(content)
        result: dict[str, Any] = {
            "success": True,
            "bytes_written": len(content.encode("utf-8")),
            "path": str(target),
        }
        # HTML/JS deliverables get an immediate syntax preflight so a fatal
        # inline-script typo is caught while the agent can still fix it.
        try:
            from entelechy.core.web_verify import verify_web_file

            check = verify_web_file(target)
            if check is not None:
                result["web_verification"] = check
                if check.get("ok") is False:
                    result["warnings"] = [check.get("hint") or "JavaScript 语法校验未通过"]
        except Exception as exc:  # noqa: BLE001
            logger.debug("web preflight skipped for %s: %s", target, exc)
        return result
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
    workspace_root = Path((context or {}).get("workspace") or _WORKSPACE_ROOT).expanduser().resolve()
    target = _resolve_path(path, context=context)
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
                "path": str(p.relative_to(workspace_root)),
                "is_dir": p.is_dir(),
                "size": p.stat().st_size if p.is_file() else None,
            }
            for p in matches
        ]
        return {"success": True, "files": files, "count": len(files)}
    except Exception as exc:
        logger.exception("file_list failed")
        return {"success": False, "error": str(exc), "files": []}


# New tools for intelligent file processing

async def read_file(
    file_path: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Intelligently read file content, supporting various formats.

    Supports: PDF, DOCX, XLSX, CSV, PPTX, JPG, PNG, ZIP, RAR, 7Z, JSON, XML, YAML, etc.

    Args:
        file_path: Path to file.
        context: Execution context.

    Returns:
        Dict with file content.
    """
    try:
        target = _resolve_path(file_path, allow_write=False, context=context)
        if target.is_dir():
            return {
                "success": False,
                "error": f"'{file_path}' 是目录而不是文件；请使用 file_list 或 get_directory_tree 查看目录内容。",
            }
        if not target.exists():
            return {"success": False, "error": f"文件不存在：{file_path}"}

        from entelechy.tools.file_processor import FileProcessor

        processor = FileProcessor()
        content = await processor.process(str(target))

        return {
            "success": True,
            "file_name": content.file_name,
            "file_type": content.file_type,
            "text": content.text,
            "tables": content.tables,
            "images": content.images,
            "metadata": content.metadata,
        }
    except PermissionError as exc:
        logger.info("read_file denied: %s", exc)
        return {
            "success": False,
            "error": f"{exc}；只能读取当前工作区内的文件，请使用工作区相对路径（如 report.md）。",
        }
    except (FileNotFoundError, IsADirectoryError) as exc:
        logger.info("read_file invalid path: %s", exc)
        return {"success": False, "error": f"无法读取 '{file_path}'：{exc}"}
    except Exception as exc:
        logger.warning("read_file failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def extract_archive(
    archive_path: str,
    extract_to: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract archive file (ZIP, RAR, 7Z, TAR, GZ).

    Args:
        archive_path: Path to archive file.
        extract_to: Directory to extract to (default: same directory as archive).
        context: Execution context.

    Returns:
        Dict with extraction result.
    """
    try:
        from entelechy.tools.file_processor import FileProcessor

        processor = FileProcessor()
        target = _resolve_path(archive_path, allow_write=False, context=context)
        content = await processor.process_archive(str(target))

        return {
            "success": True,
            "archive_name": content.file_name,
            "extract_dir": content.metadata.get("extract_dir"),
            "extracted_files": content.metadata.get("extracted_files", []),
            "extracted_count": content.metadata.get("extracted_count", 0),
            "content": content.text,
        }
    except Exception as exc:
        logger.exception("extract_archive failed")
        return {"success": False, "error": str(exc)}


async def process_document(
    file_path: str,
    instruction: str = "",
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Process document file (PDF, DOCX) and optionally follow instruction.

    Args:
        file_path: Path to document file.
        instruction: Instruction for processing (e.g., "summarize", "extract key points").
        context: Execution context.

    Returns:
        Dict with processing result.
    """
    try:
        from entelechy.tools.file_processor import FileProcessor

        processor = FileProcessor()
        target = _resolve_path(file_path, allow_write=False, context=context)
        content = await processor.process_document(str(target))

        result = {
            "success": True,
            "file_name": content.file_name,
            "text": content.text,
            "tables": content.tables,
            "metadata": content.metadata,
        }

        # If instruction is provided, format result for LLM
        if instruction:
            result["prompt"] = f"{instruction}\n\nDocument content:\n{content.text}"

        return result
    except Exception as exc:
        logger.exception("process_document failed")
        return {"success": False, "error": str(exc)}


async def analyze_spreadsheet(
    file_path: str,
    instruction: str = "",
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Analyze spreadsheet file (XLSX, XLS, CSV) with an automatic data profile.

    Reads every sheet (CSV tolerates UTF-8 BOM/UTF-8/GB18030/Latin-1), and
    returns a compact profile: shape, columns/dtypes, missing rates, numeric
    describe, categorical top values, strong correlations and preview rows.
    Use this before run_python_analysis to understand columns/口径, then run
    Python for regressions/charts.

    Args:
        file_path: Path to spreadsheet file.
        instruction: Instruction for analysis (e.g., "generate report", "find trends").
        context: Execution context.

    Returns:
        Dict with ``text`` (profile markdown), ``profile``, ``tables``, ``metadata``.
    """
    try:
        from entelechy.tools.file_processor import build_spreadsheet_profile

        target = _resolve_path(file_path, allow_write=False, context=context)
        if not target.is_file():
            return {"success": False, "error": f"文件不存在：{file_path}"}
        prof = build_spreadsheet_profile(str(target))
        text = prof["markdown"]

        result = {
            "success": True,
            "file_name": target.name,
            "text": text,
            "profile": prof["profile"],
            "tables": prof["tables"],
            "metadata": prof["metadata"],
        }

        # If instruction is provided, format result for LLM
        if instruction:
            result["prompt"] = f"{instruction}\n\nSpreadsheet profile:\n{text}"

        return result
    except PermissionError as exc:
        logger.info("analyze_spreadsheet denied: %s", exc)
        return {
            "success": False,
            "error": f"{exc}；只能分析当前工作区内的文件，请使用工作区相对路径（如 sales.csv）。",
        }
    except FileNotFoundError as exc:
        logger.info("analyze_spreadsheet missing file: %s", exc)
        return {"success": False, "error": f"文件不存在：{file_path}"}
    except Exception as exc:
        logger.warning("analyze_spreadsheet failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def describe_image(
    file_path: str,
    instruction: str = "Describe this image in detail",
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Describe image content.

    Args:
        file_path: Path to image file.
        instruction: Instruction for description.
        context: Execution context.

    Returns:
        Dict with image description.
    """
    try:
        from entelechy.tools.file_processor import FileProcessor

        processor = FileProcessor()
        target = _resolve_path(file_path, allow_write=False, context=context)
        content = await processor.process_image(str(target))

        result = {
            "success": True,
            "file_name": content.file_name,
            "metadata": content.metadata,
        }

        # Format result for LLM (with image)
        result["prompt"] = f"{instruction}\n\n[Image: {content.file_name}]\nImage metadata: {content.metadata}"

        return result
    except Exception as exc:
        logger.exception("describe_image failed")
        return {"success": False, "error": str(exc)}
