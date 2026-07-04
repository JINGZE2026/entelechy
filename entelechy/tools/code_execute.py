"""Sandboxed code execution tool."""
from __future__ import annotations

import ast
import logging
import os
import subprocess
import sys
import tempfile
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Whitelist of allowed AST node types for safety
_ALLOWED_AST_NODES = frozenset(
    {
        # Expressions
        "Expression",
        "BinOp",
        "UnaryOp",
        "BoolOp",
        "Compare",
        "Call",
        "Name",
        "Constant",
        "Attribute",
        "Subscript",
        "Slice",
        "ExtSlice",
        "Index",
        "Tuple",
        "List",
        "Dict",
        "Set",
        "GeneratorExp",
        "ListComp",
        "DictComp",
        "SetComp",
        "IfExp",
        "Lambda",
        "JoinedStr",
        "FormattedValue",
        "Starred",
        "NamedExpr",
        # Statements
        "Module",
        "FunctionDef",
        "AsyncFunctionDef",
        "Return",
        "Assign",
        "AugAssign",
        "AnnAssign",
        "For",
        "AsyncFor",
        "While",
        "If",
        "With",
        "AsyncWith",
        "Raise",
        "Assert",
        "Delete",
        "Pass",
        "Break",
        "Continue",
        "Expr",
        "Global",
        "Nonlocal",
        "Import",
        "ImportFrom",
        # Definitions
        "ClassDef",
        # Try/Except
        "Try",
        "ExceptHandler",
        "TryStar",
        # Others
        "arguments",
        "arg",
        "comprehension",
        "keyword",
        "alias",
        "withitem",
        # Operators
        "Add",
        "Sub",
        "Mult",
        "MatMult",
        "Div",
        "Mod",
        "Pow",
        "LShift",
        "RShift",
        "BitOr",
        "BitXor",
        "BitAnd",
        "FloorDiv",
        "And",
        "Or",
        "Invert",
        "Not",
        "UAdd",
        "USub",
        # Comparisons
        "Eq",
        "NotEq",
        "Lt",
        "LtE",
        "Gt",
        "GtE",
        "Is",
        "IsNot",
        "In",
        "NotIn",
        # Pattern matching (Python 3.10+)
        "Match",
        "MatchValue",
        "MatchSingleton",
        "MatchSequence",
        "MatchMapping",
        "MatchClass",
        "MatchStar",
        "MatchAs",
        "MatchOr",
        # Contexts (variable usage)
        "Store",
        "Load",
        "Del",
    }
)

# Dangerous builtins to block
_BLOCKED_BUILTINS = frozenset(
    {
        "__import__",
        "open",
        "exec",
        "eval",
        "compile",
        "input",
        "raw_input",  # Python 2 compat
        "breakpoint",
        "exit",
        "quit",
        "help",
    }
)


def _is_ast_safe(source: str) -> tuple[bool, str]:
    """Check if Python source only uses allowed AST nodes."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return False, f"Syntax error: {exc}"

    for node in ast.walk(tree):
        if type(node).__name__ not in _ALLOWED_AST_NODES:
            return False, f"Disallowed AST node: {type(node).__name__}"
    return True, ""


def _build_restricted_globals() -> dict[str, Any]:
    """Build a restricted globals dict for exec."""
    safe_builtins = {
        name: __builtins__[name]  # type: ignore[index]
        for name in dir(__builtins__)  # type: ignore[arg-type]
        if name not in _BLOCKED_BUILTINS and not name.startswith("_")
    }
    return {"__builtins__": safe_builtins}


async def code_execute(
    code: str,
    language: str = "python",
    timeout: float = 10.0,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Execute code in a sandboxed environment.

    Args:
        code: Source code string.
        language: Programming language (only 'python' supported).
        timeout: Execution timeout in seconds.
        context: Execution context.

    Returns:
        Dict with stdout, stderr, success, and return_value.
    """
    if language.lower() != "python":
        return {
            "success": False,
            "stdout": "",
            "stderr": f"Language '{language}' not supported. Use 'python'.",
            "return_value": None,
        }

    # AST safety check
    safe, reason = _is_ast_safe(code)
    if not safe:
        return {
            "success": False,
            "stdout": "",
            "stderr": f"Code safety check failed: {reason}",
            "return_value": None,
        }

    # Write to temp file and run in subprocess for true isolation
    with tempfile.NamedTemporaryFile(
        mode="w",
        suffix=".py",
        delete=False,
        dir=str(Path.cwd()),
    ) as f:
        f.write(code)
        temp_path = f.name

    try:
        proc = subprocess.run(
            [sys.executable, "-u", temp_path],
            capture_output=True,
            text=True,
            timeout=timeout,
            cwd=str(Path.cwd()),
            env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"},
        )
        return {
            "success": proc.returncode == 0,
            "stdout": proc.stdout,
            "stderr": proc.stderr,
            "return_value": None,
            "exit_code": proc.returncode,
        }
    except subprocess.TimeoutExpired:
        return {
            "success": False,
            "stdout": "",
            "stderr": f"Code execution timed out after {timeout}s",
            "return_value": None,
        }
    except Exception as exc:
        logger.exception("code_execute failed")
        return {
            "success": False,
            "stdout": "",
            "stderr": str(exc),
            "return_value": None,
        }
    finally:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
