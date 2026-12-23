"""Sandboxed code execution tool."""
from __future__ import annotations

import ast
import logging
import os
import shutil
import subprocess
import sys
from typing import Any

from entelechy.core.sandbox import NetworkPolicy, Sandbox, SandboxConfig, SandboxLevel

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
        # NOTE: "Import" and "ImportFrom" are now allowed but validated
        # against _SAFE_MODULES in _is_ast_safe() below.
        # Definitions
        "ClassDef",
        # Try/Except
        "Try",
        "ExceptHandler",
        "TryStar",
        # Imports (allowed but validated in _is_ast_safe)
        "Import",
        "ImportFrom",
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
        "globals",
        "locals",
        "vars",
        "dir",
        "getattr",
        "setattr",
        "delattr",
        "type",
        "object",
        "classmethod",
        "staticmethod",
        "property",
    }
)

# Safe modules that can be imported via the restricted environment
_SAFE_MODULES = frozenset(
    {
        # Standard library (core)
        "math",
        "random",
        "statistics",
        "itertools",
        "collections",
        "functools",
        "datetime",
        "re",
        "json",
        "string",
        "fractions",
        "decimal",
        "hashlib",
        "base64",
        "textwrap",
        "copy",
        "pprint",
        "enum",
        "dataclasses",
        "typing",
        "pathlib",
        "os",
        "sys",
        "tempfile",
        "time",
        "logging",
        "io",
        "csv",
        "configparser",
        "argparse",
        "struct",
        "array",
        "queue",
        "threading",
        "uuid",
        "weakref",
        "contextlib",
        "abc",
        "operator",
        "heapq",
        "bisect",
        "cmath",
        "unicodedata",
        # Data science (common, safe)
        "numpy",
        "pandas",
        "scipy",
        "sklearn",
        "matplotlib",
        "seaborn",
        "statsmodels",
        "sympy",
        "networkx",
        # Web/API (read-only safe)
        "requests",
        "httpx",
        "urllib",
        "beautifulsoup4",
        "bs4",
        "lxml",
        # Utilities
        "tqdm",
        "pydantic",
        "rich",
        "click",
        "PIL",
        "yaml",
        "toml",
        # Testing (safe for skill validation)
        "pytest",
        # B5: office / document toolkits commonly needed for workbook and
        # document snippets (openpyxl was previously rejected while the sandbox
        # already isolated the process, forcing the model to shell out).
        "openpyxl",
        "xlsxwriter",
        "xlrd",
        "docx",
        "pptx",
        "zipfile",
        "pypdf",
        "PyPDF2",
        "pdfplumber",
        "reportlab",
        "dateutil",
        "pytz",
        "tabulate",
        "markdown",
        "html",
        "html5lib",
        "chardet",
    }
)

# B5: names that must not be *called* from snippet source.  ``exec(open(...))``
# and ``eval`` previously passed the AST gate (only node types were checked),
# so the builtin blocklist below is now enforced at the gate as well.
_BLOCKED_CALL_NAMES = frozenset(
    {
        "exec",
        "eval",
        "compile",
        "open",
        "__import__",
        "input",
        "breakpoint",
        "globals",
        "locals",
        "vars",
        "setattr",
        "delattr",
        "memoryview",
    }
)

# Dunder attributes that enable sandbox/builtins escapes from a snippet.
_DUNDER_BLOCKLIST = frozenset(
    {
        "__builtins__",
        "__globals__",
        "__subclasses__",
        "__bases__",
        "__mro__",
        "__class__",
        "__code__",
        "__closure__",
        "__dict__",
        "__import__",
        "__loader__",
        "__spec__",
        "__getattribute__",
        "__reduce__",
        "__reduce_ex__",
        "__init_subclass__",
        "__set_name__",
    }
)


# Attribute "sinks" per module that remain importable. Accessing any of these
# (or importing them directly, e.g. ``from os import system``) is rejected.
# This is defense-in-depth on top of the OS-level Sandbox: os/sys stay usable
# for read-only introspection (os.name, sys.platform) while the destructive or
# process-escaping surface is closed even in the subprocess fallback path.
_DANGEROUS_MODULE_ATTRS: dict[str, frozenset[str]] = {
    "os": frozenset({
        "system", "popen", "startfile",
        "spawn", "spawnl", "spawnle", "spawnlp", "spawnlpe",
        "spawnv", "spawnve", "spawnvp", "spawnvpe", "posix_spawn",
        "execl", "execle", "execlp", "execlpe", "execv", "execve",
        "execvp", "execvpe",
        "remove", "unlink", "rmdir", "removedirs", "rename", "renames", "replace",
        "kill", "killpg", "chmod", "chown", "chflags", "truncate",
        "mkfifo", "mknod", "symlink", "link",
    }),
    "pathlib": frozenset({
        "unlink", "rmdir", "write_text", "write_bytes", "chmod", "chown",
    }),
    "shutil": frozenset({
        "rmtree", "move", "copy", "copytree", "chown", "chmod",
    }),
    "glob": frozenset(),  # no longer importable; kept for the sink table
    "subprocess": frozenset({
        "run", "call", "check_call", "check_output", "Popen",
        "create_subprocess_exec", "create_subprocess_shell",
    }),
    "sys": frozenset(),  # sys stays readable; nothing destructive to block here
}

# Every dangerous attribute name across all modules, for dynamic-escape checks
_ALL_DANGEROUS_SINKS = frozenset().union(*_DANGEROUS_MODULE_ATTRS.values())


def _attribute_root(node: ast.Attribute) -> str | None:
    """Return the leftmost root identifier of an attribute chain.

    ``os.path.join`` -> "os"; ``items.remove`` -> "items".
    """
    current = node
    while isinstance(current, ast.Attribute):
        current = current.value
    if isinstance(current, ast.Name):
        return current.id
    return None


def _is_ast_safe(source: str) -> tuple[bool, str]:
    """Check that source only uses allowed AST nodes, safe imports, and no
    dangerous module attribute sinks (os.system, subprocess.run, ...)."""
    try:
        tree = ast.parse(source)
    except SyntaxError as exc:
        return False, f"Syntax error: {exc}"

    imported_modules: set[str] = set()

    # Pass 1: collect imported top-level module names so attribute chains
    # rooted at them can be resolved even when the import is aliased.
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            for alias in node.names:
                imported_modules.add(alias.name.split(".")[0])
        elif isinstance(node, ast.ImportFrom) and node.module:
            imported_modules.add(node.module.split(".")[0])

    # Pass 2: node allowlist + import allowlist + sink blocking.
    for node in ast.walk(tree):
        node_name = type(node).__name__
        if node_name not in _ALLOWED_AST_NODES:
            return False, f"Disallowed AST node: {node_name}"
        if isinstance(node, ast.Import):
            for alias in node.names:
                top_level = alias.name.split(".")[0]
                if top_level not in _SAFE_MODULES:
                    return False, f"Import of '{alias.name}' is not allowed. Safe modules: {sorted(_SAFE_MODULES)}"
                if top_level == "os":
                    # `import os` is fine; there is no submodule that escapes
                    pass
        elif isinstance(node, ast.ImportFrom) and node.module:
            top_level = node.module.split(".")[0]
            if top_level not in _SAFE_MODULES:
                return False, f"Import from '{node.module}' is not allowed. Safe modules: {sorted(_SAFE_MODULES)}"
            sinks = _DANGEROUS_MODULE_ATTRS.get(top_level, frozenset())
            for alias in node.names:
                if alias.name == "*" and sinks:
                    return False, f"Star import from '{node.module}' is not allowed"
                if alias.name in sinks:
                    return False, f"Import of '{top_level}.{alias.name}' is not allowed"
        elif isinstance(node, ast.Attribute):
            if node.attr in _DUNDER_BLOCKLIST:
                return False, f"Dunder attribute access is not allowed: '{node.attr}'"
            root = _attribute_root(node)
            sinks = _DANGEROUS_MODULE_ATTRS.get(root, frozenset())
            if root and node.attr in sinks:
                return False, f"Dangerous attribute access: '{root}.{node.attr}' is not allowed"
        elif isinstance(node, ast.Name) and node.id in _DUNDER_BLOCKLIST:
            return False, f"Access to '{node.id}' is not allowed"
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _BLOCKED_CALL_NAMES
        ):
            return False, (
                f"Call to builtin '{node.func.id}' is not allowed in code_execute; "
                "use run_python_analysis or file tools for file I/O and pass results explicitly."
            )
        elif (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id == "getattr"
            and len(node.args) >= 2
            and isinstance(node.args[1], ast.Constant)
            and isinstance(node.args[1].value, str)
            and node.args[1].value in _ALL_DANGEROUS_SINKS
        ):
            # Dynamic escape: getattr(os, 'system') / getattr(any_mod, 'run')
            target = node.args[0]
            target_name = None
            if isinstance(target, ast.Name):
                target_name = target.id
            elif isinstance(target, ast.Constant) and isinstance(target.value, str):
                target_name = target.value
            if target_name in imported_modules or target_name in _DANGEROUS_MODULE_ATTRS:
                return False, f"Dangerous dynamic attribute access is not allowed: getattr({target_name!r}, {node.args[1].value!r})"
    return True, ""


_PYTHON_CMD_CACHE: str | None = None


def _resolve_python_cmd() -> str | None:
    """Locate a real Python interpreter for sandboxed code execution.

    In the frozen desktop sidecar ``sys.executable`` is the ``entelechy-backend``
    binary itself and cannot run a script, so prefer an explicit override,
    then well-known scientific Python installs, then PATH lookups. Falls back to
    ``sys.executable`` only when it is a genuine (non-frozen) Python binary.
    """
    global _PYTHON_CMD_CACHE
    if _PYTHON_CMD_CACHE:
        return _PYTHON_CMD_CACHE
    home = os.path.expanduser("~")
    try:
        from entelechy.core.python_env import detect_science_python

        science_py = detect_science_python()
        if science_py:
            _PYTHON_CMD_CACHE = science_py
            return science_py
    except Exception:
        logger.debug("science python detection failed", exc_info=True)
    candidates: list[str] = []
    override = os.environ.get("ENTELECHY_PYTHON", "").strip()
    if override:
        candidates.append(override)
    exe = sys.executable or ""
    exe_name = os.path.basename(exe).lower()
    if not getattr(sys, "frozen", False) and exe and exe_name.startswith("python"):
        candidates.append(exe)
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
    for cand in candidates:
        if not cand or cand in seen:
            continue
        seen.add(cand)
        if not (os.path.isfile(cand) or shutil.which(cand)):
            continue
        try:
            completed = subprocess.run(
                [cand, "-c", "print('ok')"],
                capture_output=True,
                timeout=5,
                env={"PATH": os.environ.get("PATH", "/usr/bin:/bin"), "HOME": home},
            )
            if completed.returncode == 0 and b"ok" in (completed.stdout or b""):
                _PYTHON_CMD_CACHE = cand
                return cand
        except Exception:
            continue
    return None


def _build_sandbox(timeout: float) -> Sandbox:
    """Build the OS-level Sandbox for code execution.

    - Default: Docker container isolation (auto-detected; falls back to a
      restricted subprocess when Docker is unavailable).
    - ``ENTELECHY_SANDBOX_LEVEL=none`` disables isolation (trusted code only).
    - ``ENTELECHY_SANDBOX_NETWORK=allow_all`` lifts the default deny-all
      network policy (e.g. for data pipelines that fetch datasets).
    - ``ENTELECHY_SANDBOX_IMAGE`` overrides the Docker image (default
      ``python:3.12-slim``); use a data-science image if code needs numpy etc.
    """
    level = SandboxLevel.DOCKER
    if os.environ.get("ENTELECHY_SANDBOX_LEVEL", "").lower() in ("none", "off"):
        level = SandboxLevel.NONE
    network = NetworkPolicy.DENY_ALL
    if os.environ.get("ENTELECHY_SANDBOX_NETWORK", "").lower() in ("allow_all", "allow"):
        network = NetworkPolicy.ALLOW_ALL
    cfg = SandboxConfig(
        level=level,
        network=network,
        timeout=int(timeout),
        docker_image=os.environ.get("ENTELECHY_SANDBOX_IMAGE", "python:3.12-slim"),
    )
    return Sandbox(cfg)


async def code_execute(
    code: str,
    language: str = "python",
    timeout: float = 30.0,
    context: dict[str, Any] | None = None,
    **_ignored: Any,
) -> dict[str, Any]:
    """Execute code in a sandboxed environment.

    Execution is layered:
    1. AST gate — only allowed node types, safe imports, and no dangerous
       attribute sinks (``os.system``, ``subprocess.run``, ``shutil.rmtree``,
       ``getattr``-based escapes). This rejects the obvious attacks before
       anything is spawned.
    2. OS-level Sandbox — Docker container isolation (read-only root,
       ``--network=none``, memory/CPU/pid limits) when available, otherwise a
       restricted subprocess running the project's own Python interpreter.

    Args:
        code: Source code string.
        language: Programming language (only 'python' supported).
        timeout: Execution timeout in seconds.
        context: Execution context.
        **_ignored: Extra model-invented arguments (e.g. ``description``) are
            dropped instead of raising ``TypeError`` and killing the run.

    Returns:
        Dict with stdout, stderr, success, exit_code, sandbox_level.
    """
    if language.lower() != "python":
        return {
            "success": False,
            "stdout": "",
            "stderr": f"Language '{language}' not supported. Use 'python'.",
            "return_value": None,
        }

    # AST safety check (defense-in-depth; Sandbox provides OS-level isolation)
    safe, reason = _is_ast_safe(code)
    if not safe:
        return {
            "success": False,
            "stdout": "",
            "stderr": f"Code safety check failed: {reason}",
            "return_value": None,
        }

    try:
        python_cmd = _resolve_python_cmd()
        if not python_cmd:
            return {
                "success": False,
                "stdout": "",
                "stderr": "未找到可用的 Python 解释器：请安装 python3 或设置 ENTELECHY_PYTHON。",
                "return_value": None,
            }
        sandbox = _build_sandbox(timeout)
        result = await sandbox.execute_python(
            code,
            timeout=int(timeout),
            python_cmd=python_cmd,
        )
        isolation = dict(result.isolation or sandbox.isolation_report())
        return {
            "success": result.success,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "return_value": None,
            "exit_code": result.exit_code,
            "timed_out": result.timed_out,
            "execution_time": result.execution_time,
            "sandbox_level": result.sandbox_level.value,
            "isolation": isolation,
            "isolation_integrity": isolation.get("integrity", "unknown"),
        }
    except Exception as exc:
        logger.exception("code_execute failed")
        return {
            "success": False,
            "stdout": "",
            "stderr": str(exc),
            "return_value": None,
        }
