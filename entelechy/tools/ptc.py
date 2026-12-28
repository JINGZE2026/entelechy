"""P1: Programmatic Tool Calling (PTC) runtime for ``ptc_run``.

Lets the model submit a small restricted Python script that orchestrates
multiple read-only tool calls in one round trip.  The script is AST-gated to a
safe subset, executed in a worker thread with a step budget and wall-clock
timeout, and its ``call(tool, **kwargs)`` helper bridges back to the running
event loop to invoke whitelisted read-only tools through the existing
``Executor`` (preflight + execution), returning structured results plus a
per-call log.
"""
from __future__ import annotations

import ast
import asyncio
import concurrent.futures
import copy
import inspect
import json
import sys
import threading
import time
from typing import Any

# Model-facing tool timeout budget (seconds); the script's own timeout argument
# is bounded below this value by callers.
PTC_TOOL_TIMEOUT = 90.0
PTC_DEFAULT_TIMEOUT = 30.0
PTC_MAX_TIMEOUT = 120.0
PTC_DEFAULT_MAX_CALLS = 20
PTC_HARD_MAX_CALLS = 100
PTC_MAX_STEPS = 200_000
PTC_MAX_CALL_RESULT_CHARS = 8_000
PTC_MAX_TOTAL_CHARS = 40_000
PTC_MAX_STDOUT_CHARS = 8_000
PTC_MAX_CODE_CHARS = 100_000
PTC_FILENAME = "<ptc>"

# Inner-call allowlist: read-only / data-inspection tools only.  Verified
# against the registered built-in surface (retired tools are excluded).
PTC_ALLOWED_TOOLS: frozenset[str] = frozenset(
    {
        "file_read",
        "read_file",
        "file_list",
        "get_directory_tree",
        "get_file_info",
        "get_system_info",
        "analyze_spreadsheet",
        "duckdb_query",
        "process_document",
        "describe_image",
        "web_search",
        "web_fetch",
        "memory_search",
        "skill_list",
        "skill_search",
        "artifact_list",
        "git_status",
        "git_diff",
        "git_log",
        "git_show",
    }
)

# Explicitly unsafe tools (defense-in-depth documentation; they are already
# outside PTC_ALLOWED_TOOLS): ptc_run itself and all write/process/desktop tools.
PTC_FORBIDDEN_TOOLS: frozenset[str] = frozenset(
    {
        "ptc_run",
        "file_write",
        "shell_execute",
        "code_execute",
        "run_python_analysis",
        "run_stata_analysis",
        "apply_patch",
        "skill_run",
        "automation_run",
        "make_chart",
        "artifact_generate",
        "artifact_edit",
        "browser_interact",
        "browser_click",
        "browser_fill",
        "browser_navigate",
    }
)

_PTC_ALLOWED_SCOPES = frozenset({"none", "read", "network_read"})

# Restricted AST node subset for PTC scripts (no imports, classes, try/with,
# async, global/nonlocal, delete, raise, match, etc.).
_PTC_ALLOWED_NODES = frozenset(
    {
        "Module",
        "Expression",
        # Statements
        "Assign",
        "AugAssign",
        "FunctionDef",
        "Return",
        "For",
        "While",
        "If",
        "Break",
        "Continue",
        "Pass",
        "Expr",
        # Expressions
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
        "Index",
        "ExtSlice",
        "Tuple",
        "List",
        "Dict",
        "Set",
        "ListComp",
        "SetComp",
        "DictComp",
        "GeneratorExp",
        "IfExp",
        "Lambda",
        "JoinedStr",
        "FormattedValue",
        "Starred",
        "NamedExpr",
        # Helpers
        "arguments",
        "arg",
        "comprehension",
        "keyword",
        # Contexts
        "Load",
        "Store",
        # Operators
        "Add",
        "Sub",
        "Mult",
        "Div",
        "FloorDiv",
        "Mod",
        "Pow",
        "LShift",
        "RShift",
        "BitOr",
        "BitXor",
        "BitAnd",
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
    }
)

_BLOCKED_NAMES = frozenset(
    {
        "__import__",
        "open",
        "eval",
        "exec",
        "compile",
        "input",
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
        "memoryview",
        "classmethod",
        "staticmethod",
        "property",
        "super",
        "__builtins__",
        "__loader__",
        "__spec__",
        "__name__",
        "__file__",
        "__package__",
        "__doc__",
    }
)

_BLOCKED_ATTR_NAMES = frozenset({"format", "format_map"})
_RESERVED_ARG_NAMES = frozenset({"context"})


class _StepBudgetExceeded(Exception):
    """Raised by the trace hook when a script exceeds its line-event budget."""


class _PtcTimeout(Exception):
    """Raised when the overall PTC deadline is reached."""


def _safe_builtin_names() -> frozenset[str]:
    return frozenset(
        {
            "len",
            "range",
            "enumerate",
            "zip",
            "sorted",
            "sum",
            "min",
            "max",
            "abs",
            "round",
            "any",
            "all",
            "dict",
            "list",
            "set",
            "tuple",
            "str",
            "int",
            "float",
            "bool",
            "print",
        }
    )


_PTC_HELPER_NAMES = frozenset({"call", "calls"})
_PTC_CALLABLE_NAMES = _safe_builtin_names() | _PTC_HELPER_NAMES


def validate_ptc_code(source: str) -> tuple[bool, str]:
    """Validate PTC script source against the restricted AST subset.

    Returns ``(is_safe, reason)``.  Rejects imports, dunder/private attribute
    access, unsafe builtins, non-whitelisted calls, and unsupported syntax.
    """
    if not isinstance(source, str) or not source.strip():
        return False, "code must be a non-empty string"
    if len(source) > PTC_MAX_CODE_CHARS:
        return False, f"code exceeds maximum length of {PTC_MAX_CODE_CHARS} characters"
    try:
        tree = ast.parse(source, filename=PTC_FILENAME, mode="exec")
    except SyntaxError as exc:
        return False, f"Syntax error: {exc.msg} (line {exc.lineno})"

    # Names bound to script-defined functions/lambdas may be called.
    local_callables: set[str] = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef):
            local_callables.add(node.name)
        elif isinstance(node, ast.Assign) and isinstance(node.value, ast.Lambda):
            for target in node.targets:
                if isinstance(target, ast.Name):
                    local_callables.add(target.id)

    for node in ast.walk(tree):
        node_name = type(node).__name__
        if node_name not in _PTC_ALLOWED_NODES:
            return False, f"Disallowed syntax in ptc_run script: {node_name}"
        if isinstance(node, ast.FunctionDef):
            if (
                node.name.startswith("__")
                or node.name.endswith("__")
                or node.name in _BLOCKED_NAMES
            ):
                return False, f"Function name '{node.name}' is not allowed"
            if node.decorator_list:
                return False, "Function decorators are not allowed in ptc_run"
        elif isinstance(node, ast.Name):
            name = node.id
            if (
                name in _BLOCKED_NAMES
                or name.startswith("__")
                or name.endswith("__")
            ):
                return False, f"Access to name '{name}' is not allowed in ptc_run"
        elif isinstance(node, ast.Attribute):
            attr = node.attr
            if attr.startswith("_") or attr.endswith("__") or attr in _BLOCKED_ATTR_NAMES:
                return False, f"Attribute access '.{attr}' is not allowed in ptc_run"
            if isinstance(node.ctx, ast.Store):
                return False, "Attribute assignment is not allowed in ptc_run"
        elif isinstance(node, ast.Call):
            func = node.func
            if isinstance(func, ast.Name):
                fname = func.id
                if (
                    fname not in _PTC_CALLABLE_NAMES
                    and fname not in local_callables
                ):
                    return False, (
                        f"Call to '{fname}' is not allowed in ptc_run; use call(tool, **kwargs), "
                        "calls(tool, items), print, safe builtins, or a function defined in the script"
                    )
            elif isinstance(func, ast.Attribute):
                # Attribute name already validated above (no dunder/format).
                pass
            else:
                return False, "Only direct function/helper and method calls are allowed in ptc_run"
    return True, ""


def _dumps(value: Any) -> str:
    try:
        return json.dumps(value, ensure_ascii=False, default=str, sort_keys=True)
    except Exception:
        return json.dumps(str(value), ensure_ascii=False)


def _jsonable(value: Any, _depth: int = 0) -> Any:
    """Convert *value* into a bounded, JSON-serializable structure."""
    if _depth > 40:
        return str(value)
    if value is None or isinstance(value, (bool, int, float, str)):
        if isinstance(value, float) and (value != value or value in (float("inf"), float("-inf"))):
            return str(value)
        return value
    if isinstance(value, dict):
        return {
            (k if isinstance(k, str) else str(k)): _jsonable(v, _depth + 1)
            for k, v in value.items()
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        items = sorted(value, key=str) if isinstance(value, (set, frozenset)) else value
        return [_jsonable(v, _depth + 1) for v in items]
    if isinstance(value, bytes):
        return value.decode("utf-8", errors="replace")
    try:
        return _jsonable(str(value), _depth + 1)
    except Exception:
        return "<unserializable>"


def _normalize_tool_result(raw: Any) -> tuple[bool, Any, str | None]:
    """Normalize ExecutionResult / registry dict / plain output to (ok, output, error)."""
    if raw is None:
        return True, None, None
    if hasattr(raw, "success") and hasattr(raw, "output"):
        return (
            bool(getattr(raw, "success", False)),
            getattr(raw, "output", None),
            getattr(raw, "error", None),
        )
    if isinstance(raw, dict) and "success" in raw and (
        "result" in raw or "output" in raw or "error" in raw
    ):
        ok = bool(raw.get("success"))
        out = raw.get("output", raw.get("result"))
        return ok, out, raw.get("error")
    return True, raw, None


async def _await_value(value: Any) -> Any:
    return await value


class _PtcRuntime:
    """Per-call state and synchronous ``call`` helper executed on the worker thread."""

    def __init__(
        self,
        *,
        executor: Any,
        loop: asyncio.AbstractEventLoop,
        outer_context: dict[str, Any],
        max_calls: int,
        deadline: float,
        max_steps: int | None = None,
    ) -> None:
        self.executor = executor
        self.loop = loop
        self.max_calls = max(1, int(max_calls))
        self.deadline = deadline
        self.max_steps = int(PTC_MAX_STEPS if max_steps is None else max_steps)
        self.lock = threading.Lock()
        self.call_log: list[dict[str, Any]] = []
        self.attempts = 0
        self.total_chars = 0
        self.stdout_parts: list[str] = []
        self.stdout_size = 0
        self.stdout_truncated = False
        self.inner_context = self._build_inner_context(outer_context)

    @staticmethod
    def _build_inner_context(outer: dict[str, Any] | None) -> dict[str, Any]:
        excluded = {
            "_runner",
            "executor",
            "approval_granted",
            "approval_id",
            "progress_callback",
            "confirm_callback",
        }
        inner = {k: v for k, v in dict(outer or {}).items() if k not in excluded}
        # Keep workspace / workspace_trusted / untrusted_content (copied above).
        return inner

    # -- stdout capture -----------------------------------------------------
    def write_stdout(self, text: str) -> None:
        with self.lock:
            if self.stdout_truncated:
                return
            remaining = PTC_MAX_STDOUT_CHARS - self.stdout_size
            if len(text) > remaining:
                if remaining > 0:
                    self.stdout_parts.append(text[:remaining])
                    self.stdout_size += remaining
                self.stdout_truncated = True
                return
            self.stdout_parts.append(text)
            self.stdout_size += len(text)

    def snapshot(self) -> dict[str, Any]:
        with self.lock:
            return {
                "calls": [dict(entry) for entry in self.call_log],
                "attempts": self.attempts,
                "stdout": "".join(self.stdout_parts),
                "stdout_truncated": self.stdout_truncated,
            }

    # -- async bridge -------------------------------------------------------
    def _resolve_on_loop(self, value: Any) -> Any:
        if not inspect.isawaitable(value):
            return value
        remaining = self.deadline - time.monotonic()
        if remaining <= 0:
            raise _PtcTimeout("ptc_run timed out while waiting for inner tool call")
        coro = value if asyncio.iscoroutine(value) else _await_value(value)
        try:
            future = asyncio.run_coroutine_threadsafe(coro, self.loop)
        except Exception:
            try:
                coro.close()  # type: ignore[union-attr]
            except Exception:
                pass
            raise
        try:
            return future.result(timeout=remaining)
        except concurrent.futures.TimeoutError as exc:
            future.cancel()
            raise _PtcTimeout("ptc_run timed out while waiting for inner tool call") from exc

    # -- per-call logging ---------------------------------------------------
    def _record(
        self,
        tool: str,
        ok: bool,
        *,
        result: Any = None,
        error: str | None = None,
    ) -> dict[str, Any]:
        entry: dict[str, Any] = {"tool": tool, "ok": bool(ok)}
        if ok:
            value = _jsonable(result)
            serialized = _dumps(value)
            if len(serialized) > PTC_MAX_CALL_RESULT_CHARS:
                value = serialized[:PTC_MAX_CALL_RESULT_CHARS] + "...[truncated]"
                entry["truncated"] = True
            entry["result"] = value
        else:
            message = str(error or "tool call failed")
            if len(message) > 2000:
                message = message[:2000] + "...[truncated]"
            entry["error"] = message
        with self.lock:
            size = len(_dumps(entry))
            if self.total_chars + size > PTC_MAX_TOTAL_CHARS:
                if ok:
                    entry["result"] = "[truncated: total output budget exceeded]"
                    entry["truncated"] = True
                    size = len(_dumps(entry))
                if self.total_chars + size > PTC_MAX_TOTAL_CHARS:
                    entry["error"] = str(entry.get("error", ""))[:300]
                    size = len(_dumps(entry))
            self.total_chars += size
            self.call_log.append(entry)
        return copy.deepcopy(entry)

    # -- script helpers -----------------------------------------------------
    def call(self, tool: str, **kwargs: Any) -> dict[str, Any]:
        tool_name = str(tool or "").strip()
        with self.lock:
            self.attempts += 1
            attempt_no = self.attempts
        if attempt_no > self.max_calls:
            return {
                "tool": tool_name,
                "ok": False,
                "error": f"max_calls limit ({self.max_calls}) exceeded",
            }
        if time.monotonic() > self.deadline:
            raise _PtcTimeout("ptc_run timed out before inner tool call")
        if not tool_name or tool_name in PTC_FORBIDDEN_TOOLS or tool_name not in PTC_ALLOWED_TOOLS:
            return self._record(
                tool_name,
                False,
                error=(
                    f"Tool '{tool_name}' is not allowed in ptc_run; allowed read-only tools: "
                    f"{', '.join(sorted(PTC_ALLOWED_TOOLS))}"
                ),
            )
        for key in kwargs:
            if not isinstance(key, str) or key.startswith("_") or key in _RESERVED_ARG_NAMES:
                return self._record(
                    tool_name, False, error=f"Reserved argument name '{key}' is not allowed"
                )
        arguments = copy.deepcopy(dict(kwargs))

        # Defensive: even allowlisted tools must be read-only in the registry.
        registry = getattr(self.executor, "registry", None)
        if registry is not None:
            try:
                spec = registry.get(tool_name)
            except Exception:
                return self._record(
                    tool_name, False, error=f"Tool '{tool_name}' not found in registry"
                )
            if not getattr(spec, "read_only", False):
                return self._record(
                    tool_name, False, error=f"Tool '{tool_name}' is not read-only"
                )
            scope = str(getattr(spec, "side_effect_scope", "") or "")
            if scope not in _PTC_ALLOWED_SCOPES:
                return self._record(
                    tool_name,
                    False,
                    error=f"Tool '{tool_name}' has disallowed side_effect_scope '{scope}'",
                )

        # Preflight without blocking/popping an approval prompt.
        classify = getattr(self.executor, "classify_call", None)
        if callable(classify):
            try:
                decision = self._resolve_on_loop(
                    classify(tool_name, copy.deepcopy(arguments), self.inner_context)
                )
            except _PtcTimeout:
                raise
            except Exception as exc:
                return self._record(
                    tool_name, False, error=f"preflight failed: {type(exc).__name__}: {exc}"
                )
            if isinstance(decision, dict):
                allowed = bool(decision.get("allowed", False))
                requires_confirmation = bool(decision.get("requires_confirmation", False))
                reason = decision.get("reason") or decision.get("code") or "policy denied"
            else:
                allowed = bool(getattr(decision, "allowed", False))
                requires_confirmation = bool(getattr(decision, "requires_confirmation", False))
                reason = (
                    getattr(decision, "reason", None)
                    or getattr(decision, "code", None)
                    or "policy denied"
                )
            if not allowed:
                return self._record(
                    tool_name, False, error=f"Tool '{tool_name}' denied by policy: {reason}"
                )
            if requires_confirmation:
                return self._record(
                    tool_name,
                    False,
                    error=(
                        f"Tool '{tool_name}' requires user confirmation and cannot be called "
                        "inside ptc_run"
                    ),
                )

        execute = getattr(self.executor, "execute_tool", None)
        if not callable(execute):
            return self._record(
                tool_name, False, error="Executor does not support execute_tool"
            )
        try:
            raw = self._resolve_on_loop(
                execute(tool_name, arguments, context=copy.deepcopy(self.inner_context))
            )
        except _PtcTimeout:
            raise
        except Exception as exc:
            return self._record(
                tool_name, False, error=f"{type(exc).__name__}: {exc}"
            )
        ok, output, error = _normalize_tool_result(raw)
        if not ok:
            return self._record(tool_name, False, error=str(error or "tool call failed"))
        return self._record(tool_name, True, result=output)

    def calls(self, tool: str, items: Any) -> list[dict[str, Any]]:
        if not isinstance(items, (list, tuple)):
            return [
                {
                    "tool": str(tool or ""),
                    "ok": False,
                    "error": "calls(tool, items) requires a list of argument dicts",
                }
            ]
        results: list[dict[str, Any]] = []
        for item in items:
            if not isinstance(item, dict) or not all(
                isinstance(key, str) for key in item
            ):
                results.append(
                    {
                        "tool": str(tool or ""),
                        "ok": False,
                        "error": "each item must be a dict with string keys",
                    }
                )
                continue
            results.append(self.call(tool, **dict(item)))
        return results


def _make_print(runtime: _PtcRuntime):
    def _print(*args: Any, sep: str = " ", end: str = "\n") -> None:
        runtime.write_stdout(f"{sep}".join(str(a) for a in args) + f"{end}")

    return _print


def _execute_script(code: str, runtime: _PtcRuntime) -> dict[str, Any]:
    """Worker-thread script execution with trace-based step/time budget."""
    safe_builtins: dict[str, Any] = {
        "len": len,
        "range": range,
        "enumerate": enumerate,
        "zip": zip,
        "sorted": sorted,
        "sum": sum,
        "min": min,
        "max": max,
        "abs": abs,
        "round": round,
        "any": any,
        "all": all,
        "dict": dict,
        "list": list,
        "set": set,
        "tuple": tuple,
        "str": str,
        "int": int,
        "float": float,
        "bool": bool,
        "print": _make_print(runtime),
    }
    env: dict[str, Any] = {
        "__builtins__": safe_builtins,
        "__name__": "__ptc__",
        "call": runtime.call,
        "calls": runtime.calls,
    }

    steps = 0
    max_steps = runtime.max_steps

    def _trace(frame: Any, event: str, arg: Any):
        nonlocal steps
        if frame.f_code.co_filename != PTC_FILENAME:
            return None
        if event == "line":
            steps += 1
            if steps > max_steps:
                raise _StepBudgetExceeded(
                    f"Step budget exceeded ({max_steps} line events); simplify loops in ptc_run script"
                )
            if time.monotonic() > runtime.deadline:
                raise _PtcTimeout("ptc_run timed out")
        return _trace

    previous_trace = sys.gettrace()
    error: str | None = None
    saved_result: Any = None
    try:
        compiled = compile(code, PTC_FILENAME, "exec")
        sys.settrace(_trace)
        try:
            exec(compiled, env, env)  # noqa: S102 - AST validated above
        finally:
            sys.settrace(previous_trace)
        if "result" in env:
            saved_result = env.get("result")
    except _StepBudgetExceeded as exc:
        error = str(exc)
    except _PtcTimeout as exc:
        error = str(exc)
    except Exception as exc:  # noqa: BLE001 - surface structured script error
        error = f"{type(exc).__name__}: {exc}"
    finally:
        try:
            sys.settrace(previous_trace)
        except Exception:
            pass

    return {
        "success": error is None,
        "result": saved_result if error is None else None,
        "error": error,
    }


def _resolve_executor(context: dict[str, Any] | None) -> Any:
    ctx = context or {}
    executor = ctx.get("executor")
    if executor is not None:
        return executor
    runner = ctx.get("_runner")
    if runner is not None:
        executor = getattr(runner, "executor", None)
        if executor is not None:
            return executor
    return None


def _failure(
    error: str,
    *,
    runtime_snapshot: dict[str, Any] | None = None,
) -> dict[str, Any]:
    snap = runtime_snapshot or {}
    calls = snap.get("calls", [])
    return {
        "success": False,
        "result": None,
        "error": error,
        "calls": calls,
        "all_ok": False,
        "stdout": snap.get("stdout", ""),
        "stdout_truncated": bool(snap.get("stdout_truncated", False)),
        "result_truncated": False,
    }


async def ptc_run(
    code: str,
    timeout: float = PTC_DEFAULT_TIMEOUT,
    max_calls: int = PTC_DEFAULT_MAX_CALLS,
    context: dict[str, Any] | None = None,
    **kwargs: Any,
) -> dict[str, Any]:
    """Run a restricted Python script that orchestrates read-only tool calls.

    The script can call ``call(tool, **kwargs)`` / ``calls(tool, items)`` to
    invoke allowlisted read-only tools, use ``print(...)`` for captured stdout,
    and assign the final value to the variable ``result``.

    Returns a JSON-serializable dict with ``success``, ``result``, ``error``,
    ``calls`` (per-call log), ``all_ok``, ``stdout`` and ``stdout_truncated``.
    """
    safe, reason = validate_ptc_code(code)
    if not safe:
        return _failure(f"Code safety check failed: {reason}")

    try:
        timeout_value = float(timeout) if timeout is not None else PTC_DEFAULT_TIMEOUT
    except (TypeError, ValueError):
        timeout_value = PTC_DEFAULT_TIMEOUT
    if timeout_value != timeout_value or timeout_value <= 0:
        timeout_value = PTC_DEFAULT_TIMEOUT
    timeout_value = max(0.1, min(timeout_value, PTC_MAX_TIMEOUT))

    try:
        max_calls_value = int(max_calls) if max_calls is not None else PTC_DEFAULT_MAX_CALLS
    except (TypeError, ValueError):
        max_calls_value = PTC_DEFAULT_MAX_CALLS
    max_calls_value = max(1, min(max_calls_value, PTC_HARD_MAX_CALLS))

    executor = _resolve_executor(context)
    if executor is None:
        return _failure(
            "ptc_run requires an executor: no executor is available in the execution context"
        )

    loop = asyncio.get_running_loop()
    deadline = time.monotonic() + timeout_value
    runtime = _PtcRuntime(
        executor=executor,
        loop=loop,
        outer_context=context or {},
        max_calls=max_calls_value,
        deadline=deadline,
    )

    try:
        outcome = await asyncio.wait_for(
            asyncio.to_thread(_execute_script, code, runtime),
            timeout=timeout_value,
        )
    except asyncio.TimeoutError:
        return _failure(
            f"ptc_run timed out after {timeout_value:g}s", runtime_snapshot=runtime.snapshot()
        )
    except Exception as exc:  # noqa: BLE001 - defensive: worker failed unexpectedly
        return _failure(
            f"ptc_run execution failed: {type(exc).__name__}: {exc}",
            runtime_snapshot=runtime.snapshot(),
        )

    snapshot = runtime.snapshot()
    calls_log = snapshot["calls"]
    calls_log = copy.deepcopy(calls_log) if not outcome.get("success") else calls_log
    stdout = snapshot["stdout"]
    stdout_truncated = bool(snapshot["stdout_truncated"])
    if len(stdout) > PTC_MAX_STDOUT_CHARS:
        stdout = stdout[:PTC_MAX_STDOUT_CHARS] + "...[truncated]"
        stdout_truncated = True

    if not outcome.get("success"):
        return {
            "success": False,
            "result": None,
            "error": outcome.get("error") or "ptc_run script failed",
            "calls": calls_log,
            "all_ok": False,
            "stdout": stdout,
            "stdout_truncated": stdout_truncated,
            "result_truncated": False,
        }

    result_value = _jsonable(outcome.get("result"))
    result_truncated = False
    serialized = _dumps(result_value)
    if len(serialized) > PTC_MAX_TOTAL_CHARS:
        result_value = serialized[:PTC_MAX_TOTAL_CHARS] + "...[truncated]"
        result_truncated = True

    all_ok = all(bool(entry.get("ok")) for entry in calls_log)
    return {
        "success": True,
        "result": result_value,
        "error": None,
        "calls": calls_log,
        "all_ok": all_ok,
        "stdout": stdout,
        "stdout_truncated": stdout_truncated,
        "result_truncated": result_truncated,
    }
