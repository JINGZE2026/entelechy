"""Tests for P1 programmatic tool calling (ptc_run)."""
from __future__ import annotations

import asyncio
from types import SimpleNamespace
from typing import Any

import pytest

from entelechy.config import AgentConfig
from entelechy.core.executor import ExecutionResult, Executor
from entelechy.tools import register_builtin_tools
from entelechy.tools import ptc
from entelechy.tools.ptc import PTC_ALLOWED_TOOLS, PTC_FORBIDDEN_TOOLS, ptc_run, validate_ptc_code
from entelechy.tools.registry import ToolRegistry


class FakeExecutor:
    """Minimal executor stand-in for PTC tests (async execute_tool bridge)."""

    def __init__(
        self,
        results: dict[str, Any] | None = None,
        decisions: dict[str, Any] | None = None,
        registry: Any = None,
    ) -> None:
        self.results = results or {}
        self.decisions = decisions or {}
        self.registry = registry
        self.executed: list[tuple[str, dict[str, Any], dict[str, Any]]] = []
        self.classify_calls: list[tuple[str, dict[str, Any], dict[str, Any]]] = []

    def classify_call(self, tool_name: str, arguments: dict, context: dict | None = None) -> dict:
        self.classify_calls.append((tool_name, dict(arguments), dict(context or {})))
        decision = self.decisions.get(tool_name)
        if decision is not None:
            return dict(decision)
        return {
            "allowed": True,
            "requires_confirmation": False,
            "code": "ok",
            "reason": "",
            "source": "ok",
        }

    async def execute_tool(
        self, tool_name: str, arguments: dict, context: dict | None = None
    ) -> ExecutionResult:
        self.executed.append((tool_name, dict(arguments), dict(context or {})))
        await asyncio.sleep(0)  # proves the coroutine ran on the captured loop
        result = self.results.get(tool_name)
        if callable(result):
            result = result(arguments)
        if isinstance(result, ExecutionResult):
            return result
        if isinstance(result, dict) and "success" in result and (
            "result" in result or "error" in result
        ):
            return ExecutionResult(
                bool(result["success"]), result.get("result"), tool_name, result.get("error")
            )
        if result is None:
            return ExecutionResult(True, {"tool": tool_name, "args": arguments}, tool_name, None)
        return ExecutionResult(True, result, tool_name, None)


def _ctx(executor: Any, **extra: Any) -> dict[str, Any]:
    return {"executor": executor, "workspace": "/tmp/ws", **extra}


class TestPtcRunHappyPath:
    @pytest.mark.asyncio
    async def test_script_calls_two_tools_and_returns_result_and_log(self):
        fake = FakeExecutor(
            results={
                "file_read": lambda args: {"content": f"data:{args['path']}"},
                "file_list": lambda args: {"files": ["a.txt", "b.txt"]},
            }
        )
        progress = object()
        code = (
            'a = call("file_read", path="a.txt")\n'
            'b = call("file_list", path=".")\n'
            'print("calls", a["ok"], b["ok"])\n'
            'def add(x, y):\n'
            "    return x + y\n"
            'twice = lambda n: n * 2\n'
            'result = {"a": a["result"], "b": b["result"], "sum": add(twice(2), 3)}\n'
        )
        out = await ptc_run(
            code,
            context={
                "workspace": "/tmp/ws",
                "workspace_trusted": True,
                "untrusted_content": False,
                "_runner": SimpleNamespace(executor=fake),
                "approval_granted": True,
                "progress_callback": progress,
            },
        )
        assert out["success"] is True, out
        assert out["error"] is None
        assert out["result"] == {
            "a": {"content": "data:a.txt"},
            "b": {"files": ["a.txt", "b.txt"]},
            "sum": 7,
        }
        assert [c["tool"] for c in out["calls"]] == ["file_read", "file_list"]
        assert all(c["ok"] for c in out["calls"])
        assert out["all_ok"] is True
        assert out["stdout"] == "calls True True\n"
        assert out["stdout_truncated"] is False
        assert [e[0] for e in fake.executed] == ["file_read", "file_list"]
        assert fake.executed[0][1] == {"path": "a.txt"}
        assert len(fake.classify_calls) == 2
        # Inner context keeps workspace/trust/taint but strips runner/approval/progress.
        inner = fake.executed[0][2]
        assert inner["workspace"] == "/tmp/ws"
        assert inner["workspace_trusted"] is True
        assert inner["untrusted_content"] is False
        for key in ("_runner", "approval_granted", "progress_callback", "executor"):
            assert key not in inner

    @pytest.mark.asyncio
    async def test_calls_helper_runs_items_sequentially_and_counts(self):
        fake = FakeExecutor(results={"file_read": lambda args: {"path": args["path"]}})
        code = (
            'rows = calls("file_read", [{"path": "a"}, {"path": "b"}, {"path": "c"}])\n'
            'result = [r["ok"] for r in rows] + [r["result"]["path"] for r in rows]\n'
        )
        out = await ptc_run(code, context=_ctx(fake))
        assert out["success"] is True, out
        assert out["result"] == [True, True, True, "a", "b", "c"]
        assert len(fake.executed) == 3
        assert [e[1]["path"] for e in fake.executed] == ["a", "b", "c"]
        assert [c["tool"] for c in out["calls"]] == ["file_read"] * 3

    @pytest.mark.asyncio
    async def test_result_is_json_safe_and_exceptions_are_structured(self):
        fake = FakeExecutor()
        out = await ptc_run('result = {"s": set([3, 1, 2]), "t": (1, 2)}', context=_ctx(fake))
        assert out["success"] is True
        assert out["result"] == {"s": [1, 2, 3], "t": [1, 2]}

        code = 'print("before")\nr = call("file_read", path="a")\nresult = 1 / 0\n'
        out2 = await ptc_run(code, context=_ctx(fake))
        assert out2["success"] is False
        assert "ZeroDivisionError" in out2["error"]
        assert out2["stdout"] == "before\n"
        assert len(out2["calls"]) == 1
        assert out2["calls"][0]["ok"] is True
        assert out2["result"] is None


class TestPtcSecurityValidation:
    @pytest.mark.asyncio
    @pytest.mark.parametrize(
        "code",
        [
            "import os\nresult = os.getcwd()",
            "from os import system\nresult = system('ls')",
            "result = open('/etc/passwd').read()",
            "result = eval('1 + 1')",
            "result = exec('x = 1')",
            "result = compile('1', '<x>', 'eval')",
            "result = __import__('os')",
            "result = ().__class__.__bases__",
            "result = call.__globals__",
            "result = getattr(call, '__globals__')",
            "result = globals()",
            "result = vars()",
            "result = locals()",
            "a = 1\na.b = 2",
            "result = '{0.__class__}'.format(1)",
            "unknown_fn()",
            "class Evil:\n    pass",
            "try:\n    x = 1\nexcept Exception:\n    x = 2",
        ],
    )
    async def test_unsafe_scripts_rejected_before_execution(self, code):
        fake = FakeExecutor()
        out = await ptc_run(code, context=_ctx(fake))
        assert out["success"] is False, (code, out)
        assert "Code safety check failed" in out["error"]
        assert out["calls"] == []
        assert fake.executed == []
        assert fake.classify_calls == []

    def test_validation_helpers_and_syntax_errors(self):
        assert validate_ptc_code("result = 1 + 2")[0] is True
        assert validate_ptc_code("")[0] is False
        assert validate_ptc_code("def f(x):\n    return x\nresult = f(1)")[0] is True
        ok, reason = validate_ptc_code("result = (")
        assert ok is False and "Syntax error" in reason
        ok, reason = validate_ptc_code("result = open('x')")
        assert ok is False and "open" in reason

    @pytest.mark.asyncio
    async def test_disallowed_tool_is_returned_to_script_not_executed(self):
        fake = FakeExecutor()
        code = (
            'r1 = call("file_write", path="x", content="y")\n'
            'r2 = call("shell_execute", command="echo hi")\n'
            'r3 = call("ptc_run", code="result = 1")\n'
            'r4 = call("code_execute", code="print(1)")\n'
            'result = [r["ok"] for r in (r1, r2, r3, r4)]\n'
        )
        out = await ptc_run(code, context=_ctx(fake))
        assert out["success"] is True, out
        assert out["result"] == [False, False, False, False]
        assert out["all_ok"] is False
        assert len(out["calls"]) == 4
        assert all(not c["ok"] for c in out["calls"])
        assert all("not allowed" in c["error"] for c in out["calls"])
        assert fake.executed == []
        assert fake.classify_calls == []

    @pytest.mark.asyncio
    async def test_requires_confirmation_and_policy_denial_return_errors(self):
        fake = FakeExecutor(
            decisions={
                "web_search": {
                    "allowed": True,
                    "requires_confirmation": True,
                    "code": "permission_confirmation",
                    "reason": "needs approval",
                    "source": "ok",
                },
                "duckdb_query": {
                    "allowed": False,
                    "requires_confirmation": False,
                    "code": "dangerous_command",
                    "reason": "blocked by harness",
                    "source": "hard_harness",
                },
            }
        )
        code = (
            'a = call("web_search", query="q")\n'
            'b = call("duckdb_query", sql="select 1")\n'
            'result = [a["error"], b["error"]]\n'
        )
        out = await ptc_run(code, context=_ctx(fake))
        assert out["success"] is True, out
        assert "requires user confirmation" in out["calls"][0]["error"]
        assert out["calls"][1]["ok"] is False
        assert "denied" in out["calls"][1]["error"]
        assert "blocked by harness" in out["calls"][1]["error"]
        assert fake.executed == []

    @pytest.mark.asyncio
    async def test_inner_tool_failure_is_reported_per_call(self):
        fake = FakeExecutor(
            results={
                "file_read": ExecutionResult(False, None, "file_read", "No such file"),
                "duckdb_query": {"columns": ["n"], "rows": [[1]]},
            }
        )
        code = (
            'a = call("file_read", path="missing.txt")\n'
            'b = call("duckdb_query", sql="select 1 as n")\n'
            'result = {"a_ok": a["ok"], "a_err": a["error"], "b": b["result"]}\n'
        )
        out = await ptc_run(code, context=_ctx(fake))
        assert out["success"] is True
        assert out["all_ok"] is False
        assert out["result"]["a_ok"] is False
        assert "No such file" in out["result"]["a_err"]
        assert out["result"]["b"] == {"columns": ["n"], "rows": [[1]]}
        assert [c["ok"] for c in out["calls"]] == [False, True]

    @pytest.mark.asyncio
    async def test_reserved_context_argument_rejected(self):
        fake = FakeExecutor()
        out = await ptc_run(
            'r = call("file_read", context={"approval_granted": True}, path="a")\nresult = r["error"]\n',
            context=_ctx(fake),
        )
        assert out["success"] is True
        assert out["calls"][0]["ok"] is False
        assert "Reserved argument" in out["calls"][0]["error"]
        assert fake.executed == []


class TestPtcLimits:
    @pytest.mark.asyncio
    async def test_max_calls_counts_failed_attempts(self):
        fake = FakeExecutor()
        code = (
            'r1 = call("file_write", path="x")\n'
            'r2 = call("file_read", path="a.txt")\n'
            'r3 = call("file_read", path="b.txt")\n'
            'result = [r1["ok"], r2["ok"], r3["ok"], r2["result"]["args"], r3["error"]]\n'
        )
        out = await ptc_run(code, max_calls=2, context=_ctx(fake))
        assert out["success"] is True, out
        assert out["result"][:3] == [False, True, False]
        assert out["result"][3] == {"path": "a.txt"}
        assert "max_calls limit (2) exceeded" in out["result"][4]
        assert [e[1]["path"] for e in fake.executed] == ["a.txt"]
        assert len(out["calls"]) == 2
        assert [c["ok"] for c in out["calls"]] == [False, True]

    @pytest.mark.asyncio
    async def test_step_budget_stops_infinite_loop(self, monkeypatch):
        monkeypatch.setattr(ptc, "PTC_MAX_STEPS", 500)
        fake = FakeExecutor()
        out = await ptc_run("while True:\n    x = 1\n", timeout=5, context=_ctx(fake))
        assert out["success"] is False
        assert "Step budget exceeded" in out["error"]
        assert out["result"] is None
        assert out["calls"] == []
        assert fake.executed == []

    @pytest.mark.asyncio
    async def test_timeout_stops_infinite_loop(self, monkeypatch):
        monkeypatch.setattr(ptc, "PTC_MAX_STEPS", 10_000_000)
        fake = FakeExecutor()
        out = await ptc_run("while True:\n    x = 1\n", timeout=0.4, context=_ctx(fake))
        assert out["success"] is False
        assert "timed out" in out["error"].lower()

    @pytest.mark.asyncio
    async def test_missing_executor_returns_clear_error(self):
        for context in (None, {}, {"workspace": "/tmp/ws"}):
            out = await ptc_run("result = 1", context=context)
            assert out["success"] is False
            assert "executor" in out["error"].lower()
            assert out["calls"] == []
        runner_without = {"_runner": SimpleNamespace()}
        out = await ptc_run("result = 1", context=runner_without)
        assert out["success"] is False
        assert "executor" in out["error"].lower()

    @pytest.mark.asyncio
    async def test_stdout_and_call_result_truncation(self):
        fake = FakeExecutor(results={"file_read": {"blob": "y" * 20_000}})
        code = (
            'print("x" * 9000)\n'
            'r = call("file_read", path="a")\n'
            'result = {"ok": r["ok"], "size": len(r["result"])}\n'
        )
        out = await ptc_run(code, context=_ctx(fake))
        assert out["success"] is True, out
        assert out["stdout_truncated"] is True
        assert len(out["stdout"]) <= ptc.PTC_MAX_STDOUT_CHARS + 20
        assert out["calls"][0]["truncated"] is True
        assert len(out["calls"][0]["result"]) <= ptc.PTC_MAX_CALL_RESULT_CHARS + 20
        assert out["result"]["ok"] is True

    @pytest.mark.asyncio
    async def test_large_script_result_truncated(self):
        fake = FakeExecutor()
        out = await ptc_run('result = "z" * 50000', context=_ctx(fake))
        assert out["success"] is True
        assert out["result_truncated"] is True
        assert isinstance(out["result"], str)
        assert out["result"].endswith("...[truncated]")


class TestPtcRegistryIntegration:
    def _registry(self) -> ToolRegistry:
        reg = ToolRegistry(AgentConfig().tools)
        register_builtin_tools(reg)
        return reg

    def test_registered_metadata_and_contract(self):
        reg = self._registry()
        spec = reg.get("ptc_run")
        assert spec.read_only is True
        assert spec.side_effect_scope == "none"
        assert spec.sandbox_requirement == "none"
        assert spec.requires_confirm is False
        assert spec.metadata_complete is True
        assert "core" in spec.profiles
        assert spec.timeout == ptc.PTC_TOOL_TIMEOUT
        assert spec.parameters["required"] == ["code"]
        assert set(spec.parameters["properties"]) == {"code", "timeout", "max_calls"}
        assert spec.output_schema is not None
        assert spec.path_fields == ()
        assert callable(spec.handler)

    def test_allowlist_matches_registered_read_only_tools(self):
        reg = self._registry()
        names = {s.name for s in reg.list_tools()}
        assert PTC_ALLOWED_TOOLS <= names, PTC_ALLOWED_TOOLS - names
        assert not (PTC_ALLOWED_TOOLS & PTC_FORBIDDEN_TOOLS)
        for forbidden in ("ptc_run", "file_write", "shell_execute", "code_execute", "apply_patch"):
            assert forbidden not in PTC_ALLOWED_TOOLS
        for spec in reg.list_tools():
            if spec.name in PTC_ALLOWED_TOOLS:
                assert spec.read_only is True, spec.name
                assert spec.side_effect_scope in {"none", "read", "network_read"}, spec.name

    @pytest.mark.asyncio
    async def test_real_executor_runs_ptc_with_inner_file_read(self, tmp_path):
        (tmp_path / "note.txt").write_text("hello ptc", encoding="utf-8")
        cfg = AgentConfig()
        reg = ToolRegistry(cfg.tools)
        register_builtin_tools(reg)
        executor = Executor(reg, cfg)
        context = {
            "workspace": str(tmp_path),
            "workspace_trusted": True,
            "_runner": SimpleNamespace(executor=executor),
        }
        code = (
            'r = call("file_read", path="note.txt")\n'
            'print(r["ok"])\n'
            'result = {"ok": r["ok"], "content": r["result"]["content"]}\n'
        )
        res = await executor.execute_tool("ptc_run", {"code": code}, context=context)
        assert res.success is True, res.error
        assert res.output["success"] is True, res.output
        assert res.output["result"] == {"ok": True, "content": "hello ptc"}
        assert res.output["calls"][0]["tool"] == "file_read"
        assert res.output["stdout"] == "True\n"

    @pytest.mark.asyncio
    async def test_registry_execute_wraps_ptc_result(self):
        reg = self._registry()
        fake = FakeExecutor(results={"file_read": {"content": "ok"}})
        wrapped = await reg.execute(
            "ptc_run",
            {"code": 'result = call("file_read", path="a.txt")["result"]'},
            context={"executor": fake, "workspace": "/tmp/ws", "_runner": SimpleNamespace(executor=fake)},
        )
        assert wrapped["success"] is True, wrapped
        inner = wrapped["result"]
        assert inner["success"] is True, inner
        assert inner["result"] == {"content": "ok"}
        assert inner["calls"][0]["tool"] == "file_read"


def test_ptc_run_taints_because_it_can_orchestrate_web_tools():
    from entelechy.core.tool_trust import tool_result_taints

    assert tool_result_taints("ptc_run") is True
