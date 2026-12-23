"""W78 / P2-8 legacy 收敛：core/agent.py 移除、后台任务/API 走原生内核。"""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

import pytest

from entelechy.config import AgentConfig
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.run_store import RunStore
from entelechy.core.session_runtime import NativeBackgroundAgent, run_native_task_once

REPO_ROOT = Path(__file__).resolve().parents[1]


class _Registry:
    def to_openai_functions(self, profile=None):
        return []

    def get(self, name):
        return None


class _Executor:
    def __init__(self):
        self.registry = _Registry()
        self.sandbox = None

    async def execute_tool(self, tool_name, arguments, context=None):
        return {"success": True}


class _Gateway:
    def __init__(self, content="native done"):
        self.content = content

    async def complete(self, messages, tools=None, **kwargs):
        return ModelResponse(content=self.content)


def _config(tmp_path: Path) -> AgentConfig:
    cfg = AgentConfig()
    cfg.memory.db_path = str(tmp_path / "runs.db")
    cfg.enable_task_planning = False
    cfg.enable_quality_rubric = False
    cfg.max_react_iterations = 4
    cfg.max_tool_calls = 8
    return cfg


def test_core_agent_removed_and_isolated_in_legacy():
    assert not (REPO_ROOT / "entelechy" / "core" / "agent.py").exists()
    legacy = REPO_ROOT / "entelechy" / "legacy" / "agent.py"
    assert legacy.is_file()
    assert "class ReActAgent" in legacy.read_text(encoding="utf-8")
    # production desktop/API/background/swarm modules no longer import legacy agent
    for rel in (
        "entelechy/api_server.py",
        "entelechy/core/background_tasks.py",
        "entelechy/research/deep_research.py",
        "entelechy/swarm/parallel.py",
    ):
        source = (REPO_ROOT / rel).read_text(encoding="utf-8")
        assert "entelechy.legacy.agent" not in source, rel


@pytest.mark.asyncio
async def test_native_background_agent_streams_legacy_events(tmp_path):
    cfg = _config(tmp_path)
    runtime = SimpleNamespace(
        llm=_Gateway("后台原生完成"),
        executor=_Executor(),
        registry=_Registry(),
        sandbox=None,
        session_workspace=str(tmp_path),
    )
    agent = NativeBackgroundAgent(cfg, runtime=runtime, session_id="bg-sess")
    lines = [json.loads(line) async for line in agent.run_stream("做点事")]
    types = [item.get("type") for item in lines]
    assert "answer" in types
    answer = next(item for item in lines if item.get("type") == "answer")
    assert answer["content"] == "后台原生完成"
    assert agent._last_history_mode == "native"
    assert agent._conversation_history
    await agent.close()


@pytest.mark.asyncio
async def test_run_native_task_once_uses_native_kernel(tmp_path, monkeypatch):
    cfg = _config(tmp_path)
    runtime = SimpleNamespace(
        llm=_Gateway("一次性原生回答"),
        executor=_Executor(),
        registry=_Registry(),
        sandbox=None,
        session_workspace=str(tmp_path),
    )
    from entelechy.core import session_runtime

    monkeypatch.setattr(session_runtime, "build_native_runtime", lambda *a, **k: runtime)
    result = await run_native_task_once(cfg, task="你好", session_id="once-sess")
    assert result.answer == "一次性原生回答"
    runs = RunStore(cfg.memory.db_path).list_runs(session_id="once-sess")
    assert len(runs) == 1 and runs[0]["status"] == "succeeded"


def test_native_checkpoint_and_trace_api(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    from entelechy import api_server

    store = RunStore(tmp_path / "api.db")
    run = store.create_run(session_id="s-cp", spec={"task": "演示"})
    run_id = run["run_id"]
    claimed = store.claim_run(run_id, "w1")
    store.add_run_message(run_id, "s-cp", "user", "你好")
    store.finish_run(
        run_id, status="succeeded", fence_token=claimed["fence_token"],
        result={"answer": "ok"}, assistant_message={"content": "ok"},
        extra_events=[{"type": "model.response", "payload": {"iteration": 1, "tool_call_count": 0}}],
    )
    monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
    with TestClient(api_server.create_app()) as client:
        api_server._api_state["run_store"] = store
        saved = client.post("/checkpoint/save", params={"session_id": "s-cp", "label": "cp1"})
        assert saved.status_code == 200, saved.text
        cp = saved.json()
        assert cp["checkpoint_id"].startswith(f"cp_{run_id}_") and cp["run_id"] == run_id
        listed = client.get("/checkpoint").json()
        assert any(item["id"] == cp["checkpoint_id"] for item in listed)
        restored = client.post("/checkpoint/restore", json={"checkpoint_id": cp["checkpoint_id"], "session_id": "s-cp"})
        assert restored.status_code == 200, restored.text
        body = restored.json()
        assert body["ok"] is True and body["session_id"] == "s-cp" and body["run_id"]
        trace = client.get("/trace").json()
        assert trace["run_id"] in {run_id, body["run_id"]} or "summary" in trace
