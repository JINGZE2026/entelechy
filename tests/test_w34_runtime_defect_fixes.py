"""W34: regression tests for the defects found in the economics grad-student trial.

Covers:
- P0-1 model gateway token budget / empty-response retry / runner never marks
  an empty answer as succeeded
- P0-2 browser worker isolation + honest capability probe
- P0-3 blocking filesystem calls off the event loop with a TCC timeout
- P1-4/5/11 terminal env hygiene, timeout grace and code_execute interpreter
"""
from __future__ import annotations

import asyncio
import json
import os
import stat
import sys
import time
from pathlib import Path
from types import SimpleNamespace

import pytest


# ---------------------------------------------------------------------------
# P0-1: model tool-loop empty response
# ---------------------------------------------------------------------------
class TestModelEmptyResponse:
    def _adapter_cfg(self, max_tokens=4096, temperature=0.3, reasoning_effort=None):
        return SimpleNamespace(
            model="fake-model",
            temperature=temperature,
            max_tokens=max_tokens,
            reasoning_effort=reasoning_effort,
        )

    @pytest.mark.asyncio
    async def test_gateway_uses_cfg_budget_and_retries_empty_once(self):
        from entelechy.core.model_gateway import AdapterModelGateway
        from entelechy.models.llm_adapter import LLMResponse

        calls = []

        class _Adapter:
            cfg = self_cfg = SimpleNamespace(max_tokens=4096, temperature=0.3, reasoning_effort=None)

            async def chat(self, messages, **kwargs):
                calls.append(kwargs)
                if len(calls) == 1:
                    return LLMResponse(content="", tool_calls=None, finish_reason="length")
                return LLMResponse(content="最终答案", tool_calls=None, finish_reason="stop")

        adapter = _Adapter()
        gw = AdapterModelGateway(adapter)
        resp = await gw.complete([], tools=[])
        assert resp.content == "最终答案"
        assert len(calls) == 2
        assert calls[0]["max_tokens"] == 4096
        assert calls[0]["temperature"] == 0.3
        assert calls[1]["max_tokens"] == 8192
        assert calls[1]["reasoning_effort"] == "low"
        assert gw.attempts == 2

    @pytest.mark.asyncio
    async def test_gateway_raises_model_call_error_when_always_empty(self):
        from entelechy.core.model_gateway import AdapterModelGateway, ModelCallError
        from entelechy.models.llm_adapter import LLMResponse

        class _Adapter:
            cfg = SimpleNamespace(max_tokens=2048, temperature=0.7, reasoning_effort=None)

            async def chat(self, messages, **kwargs):
                return LLMResponse(content="", tool_calls=None, finish_reason="stop")

        gw = AdapterModelGateway(_Adapter())
        with pytest.raises(ModelCallError) as exc:
            await gw.complete([], tools=[])
        assert "空响应" in str(exc.value)
        assert getattr(exc.value, "truncated", False) is False

    @pytest.mark.asyncio
    async def test_gateway_marks_length_truncation_for_runner_recovery(self):
        """A2: finish_reason=length must be reported as truncated, not as a
        generic empty response, so the runner can ask the model to chunk."""
        from entelechy.core.model_gateway import AdapterModelGateway, ModelCallError
        from entelechy.models.llm_adapter import LLMResponse

        class _Adapter:
            cfg = SimpleNamespace(max_tokens=2048, temperature=0.7, reasoning_effort=None)

            async def chat(self, messages, **kwargs):
                return LLMResponse(content="", tool_calls=None, finish_reason="length")

        gw = AdapterModelGateway(_Adapter())
        with pytest.raises(ModelCallError) as exc:
            await gw.complete([], tools=[])
        assert exc.value.truncated is True
        assert "截断" in str(exc.value)

    @pytest.mark.asyncio
    async def test_runner_never_marks_empty_answer_as_succeeded(self, tmp_path):
        from entelechy.core.run_store import RunStore
        from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner

        class _Gateway:
            async def complete(self, messages, tools=None):
                from entelechy.core.model_gateway import ModelResponse

                return ModelResponse(content="", tool_calls=[])

        class _Executor:
            registry = None

        runner = NativeAgentRunner(
            store=RunStore(tmp_path / "entelechy.db"),
            gateway=_Gateway(),
            executor=_Executor(),
            policy=AgentRuntimePolicy(max_tool_calls=5),
        )
        result = await runner.run("做点事", session_id="s1")
        assert result.status == "failed"
        assert "空响应" in (result.error or "")
        assert result.answer == ""


# ---------------------------------------------------------------------------
# P0-2: browser worker isolation + honest probe
# ---------------------------------------------------------------------------
class TestBrowserWorkerIsolation:
    def test_missing_venv_reports_not_installed(self, tmp_path, monkeypatch):
        from entelechy.browser import automation

        monkeypatch.setattr(automation, "_BROWSER_VENV", str(tmp_path / "nope"))
        eng = automation.BrowserEngine()
        assert eng.is_available() is False
        st = eng.status()
        assert st.available is False
        assert st.running is False
        assert "未安装 Playwright" in st.message

    def test_broken_venv_probe_reports_unavailable(self, tmp_path, monkeypatch):
        from entelechy.browser import automation

        venv = tmp_path / "broken-venv"
        bin_dir = venv / "bin"
        bin_dir.mkdir(parents=True)
        fake_py = bin_dir / "python"
        fake_py.write_text("#!/bin/sh\nexit 1\n", encoding="utf-8")
        fake_py.chmod(fake_py.stat().st_mode | stat.S_IEXEC)
        monkeypatch.setattr(automation, "_BROWSER_VENV", str(venv))
        eng = automation.BrowserEngine()
        assert eng.is_available() is False
        st = eng.status()
        assert st.available is False
        assert "损坏" in st.message or "不可用" in st.message

    def test_automation_does_not_import_playwright_in_process(self):
        root = Path(__file__).resolve().parents[1]
        src = (root / "entelechy" / "browser" / "automation.py").read_text(encoding="utf-8")
        assert "sys.path.insert" not in src
        for line in src.splitlines():
            stripped = line.strip()
            assert not stripped.startswith("from playwright"), stripped
            assert not stripped.startswith("import playwright"), stripped
        worker = root / "entelechy" / "browser" / "worker.py"
        assert worker.is_file()
        compile(worker.read_text(encoding="utf-8"), str(worker), "exec")

    def test_worker_script_is_bundled_in_sidecar_spec(self):
        root = Path(__file__).resolve().parents[1]
        spec = (root / "client" / "packaging" / "entelechy-backend.spec").read_text(encoding="utf-8")
        assert "worker.py" in spec
        assert "entelechy/browser" in spec


# ---------------------------------------------------------------------------
# P0-3: filesystem calls off the event loop
# ---------------------------------------------------------------------------
class TestFsNonBlocking:
    @pytest.mark.asyncio
    async def test_blocking_fs_times_out_without_blocking_event_loop(self, monkeypatch):
        from fastapi import HTTPException

        from entelechy import api_server

        monkeypatch.setattr(api_server, "_FS_IO_TIMEOUT", 0.2)
        ticks: list[float] = []

        async def ticker():
            for _ in range(5):
                ticks.append(time.monotonic())
                await asyncio.sleep(0.02)

        def slow_fs():
            time.sleep(0.6)
            return "late"

        async def run_slow():
            return await api_server._run_fs_blocking(slow_fs)

        with pytest.raises(HTTPException) as exc:
            await asyncio.gather(run_slow(), ticker())
        assert exc.value.status_code == 504
        assert "TCC" in exc.value.detail
        # The event loop kept ticking while the worker thread was blocked.
        assert len(ticks) == 5

    def test_fs_tree_endpoint_returns_504_instead_of_hanging(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient

        from entelechy import api_server

        monkeypatch.setenv("ENTELECHY_WORKSPACE_ROOTS", str(tmp_path))
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        monkeypatch.setattr(api_server, "_FS_IO_TIMEOUT", 0.15)
        target = tmp_path / "tcc-blocked"
        target.mkdir()
        real_listdir = os.listdir

        def slow_listdir(path):
            if str(path) == str(target):
                time.sleep(0.5)
            return real_listdir(path)

        monkeypatch.setattr(api_server.os, "listdir", slow_listdir)
        with TestClient(api_server.create_app()) as client:
            started = time.monotonic()
            resp = client.get("/fs/tree", params={"path": str(target)})
            elapsed = time.monotonic() - started
            assert resp.status_code == 504, resp.text
            assert "TCC" in resp.json()["detail"]
            assert elapsed < 1.2
            assert client.get("/health").status_code == 200


# ---------------------------------------------------------------------------
# P1-4 / P1-5 / P1-11: terminal env, timeout grace, code_execute interpreter
# ---------------------------------------------------------------------------
class TestTerminalAndCodeExecute:
    def test_terminal_env_strips_host_and_secret_variables(self, monkeypatch):
        from entelechy import api_server

        monkeypatch.setenv("_PYI_ARCHIVE_FILE", "/Applications/Entelechy.app/entelechy-backend")
        monkeypatch.setenv("ENTELECHY_PORT", "18755")
        monkeypatch.setenv("ENTELECHY_RESOURCE_ROOT", "/tmp/_MEI123")
        monkeypatch.setenv("MPLCONFIGDIR", "/tmp/gone-mpl")
        monkeypatch.setenv("MY_API_KEY", "secret-value")
        monkeypatch.setenv("PLAYWRIGHT_BROWSERS_PATH", "/Users/x/Library/Caches/ms-playwright")
        env = api_server._terminal_env()
        assert "_PYI_ARCHIVE_FILE" not in env
        assert "ENTELECHY_PORT" not in env
        assert "ENTELECHY_RESOURCE_ROOT" not in env
        assert "MPLCONFIGDIR" not in env
        assert "MY_API_KEY" not in env
        assert env.get("PLAYWRIGHT_BROWSERS_PATH") == "/Users/x/Library/Caches/ms-playwright"
        assert "HOME" in env and "PATH" in env

    def test_terminal_timeout_returns_promptly(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient

        from entelechy import api_server

        monkeypatch.setenv("ENTELECHY_WORKSPACE_ROOTS", str(tmp_path))
        monkeypatch.setenv("ENTELECHY_TERMINAL_AUDIT_LOG", str(tmp_path / "audit.jsonl"))
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda request: True)
        with TestClient(api_server.create_app()) as client:
            started = time.monotonic()
            resp = client.post("/terminal/exec", json={"command": "sleep 10", "timeout": 1})
            elapsed = time.monotonic() - started
            assert resp.status_code == 200, resp.text
            data = resp.json()
            assert data["timed_out"] is True
            assert data["ok"] is False
            assert elapsed < 5.0, f"timed-out command took {elapsed:.1f}s to return"

    def test_code_execute_resolves_real_python_even_when_frozen(self, monkeypatch):
        import importlib

        ce = importlib.import_module("entelechy.tools.code_execute")

        monkeypatch.setattr(ce, "_PYTHON_CMD_CACHE", None)
        monkeypatch.setattr(sys, "frozen", True, raising=False)
        monkeypatch.setattr(sys, "executable", "/Applications/Entelechy.app/Contents/MacOS/entelechy-backend")
        monkeypatch.delenv("ENTELECHY_PYTHON", raising=False)
        resolved = ce._resolve_python_cmd()
        assert resolved
        assert resolved != sys.executable
        assert os.path.isfile(resolved)
        monkeypatch.setattr(ce, "_PYTHON_CMD_CACHE", None)

    @pytest.mark.asyncio
    async def test_code_execute_still_runs_print(self):
        import importlib

        ce = importlib.import_module("entelechy.tools.code_execute")
        result = await ce.code_execute(code="print(6 * 7)", timeout=30)
        assert result["success"] is True, result
        assert "42" in result["stdout"]
