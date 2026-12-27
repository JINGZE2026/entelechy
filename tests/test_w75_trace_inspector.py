"""W75 / P1-7 轨迹检查器与记分卡可观测中心。"""
from __future__ import annotations

import json
import time

import pytest
from fastapi.testclient import TestClient

from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse, ToolCall
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.trace_inspector import build_run_inspector, load_scorecards
from entelechy.memory.skill_memory import SkillMemory


class _Registry:
    def to_openai_functions(self, profile=None):
        return [{"type": "function", "function": {"name": "demo", "description": "d", "parameters": {"type": "object", "properties": {}}}}]

    def get(self, name):
        return {"name": name} if name == "demo" else None


class _Executor:
    def __init__(self):
        self.registry = _Registry()
        self.sandbox = None

    async def execute_tool(self, tool_name, arguments, context=None):
        return ExecutionResult(True, {"echo": arguments}, tool_name, None)


class _Gateway:
    def __init__(self, responses):
        self.responses = list(responses)

    async def complete(self, messages, tools=None, **kwargs):
        return self.responses.pop(0) if self.responses else ModelResponse(content="done")


@pytest.mark.asyncio
async def test_build_run_inspector_turns_prompt_tools_duration(tmp_path):
    store = RunStore(tmp_path / "runs.db")
    gateway = _Gateway([
        ModelResponse(content="先调用工具", tool_calls=[ToolCall(id="c1", name="demo", arguments=json.dumps({"q": "x"}))]),
        ModelResponse(content="最终回答"),
    ])
    runner = NativeAgentRunner(
        store=store, gateway=gateway, executor=_Executor(),
        policy=AgentRuntimePolicy(
            enable_planning=False, enable_rubric_gate=False, enable_learning_loop=False,
            max_iterations=5, max_tool_calls=10,
        ),
        context={"workspace": str(tmp_path), "session_id": "s-insp"},
    )
    result = await runner.run("检查轨迹视图", session_id="s-insp")
    assert result.status == "succeeded"

    view = build_run_inspector(
        store, result.run_id, include_messages=True,
        tools_schema=[{"type": "function", "function": {"name": "demo", "description": "d", "parameters": {}}}],
    )
    assert view["run_id"] == result.run_id and view["status"] == "succeeded"
    assert view["summary"]["turn_count"] == 2
    assert view["summary"]["tool_call_count"] == 1
    assert view["summary"]["tool_error_count"] == 0
    assert view["summary"]["event_counts"]["model.response"] == 2
    assert view["summary"]["event_counts"]["message.appended"] >= 3
    assert view["schema"]["tool_count"] == 1 and view["schema"]["tool_names"] == ["demo"]

    first = view["turns"][0]
    assert first["tool_call_count"] == 1
    prompt = first["prompt"]
    assert prompt["message_count"] >= 2
    assert any(m["role"] == "user" and "检查轨迹视图" in m["content_preview"] for m in prompt["messages"])
    assert len(first["tools"]) == 1
    tool = first["tools"][0]
    assert tool["tool_name"] == "demo"
    assert tool["status"] in {"succeeded", "completed"}
    assert tool["duration_ms"] is not None and tool["duration_ms"] >= 0
    assert '"q": "x"' in tool["arguments_preview"]
    assert "echo" in tool["result_preview"]

    # include_messages=False keeps turns but omits prompt reconstruction
    light = build_run_inspector(store, result.run_id, include_messages=False)
    assert light["turns"][0]["prompt"] == {}


def test_load_scorecards_from_repo():
    data = load_scorecards()
    assert data["count"] >= 4
    labels = {c["label"]: c for c in data["scorecards"]}
    assert "1.3.0" in labels
    card = labels["1.3.0"]
    assert card["overall_score"] == 0.927
    assert len(card["tasks"]) == 5
    assert any(t["id"] == "paper_rag" and t["status"] == "succeeded" for t in card["tasks"])


def test_inspector_scorecards_plugins_curate_api(tmp_path, monkeypatch):
    from entelechy import api_server

    store = RunStore(tmp_path / "api.db")
    run = store.create_run(session_id="s-api", spec={"task": "演示"})
    run_id = run["run_id"]
    claimed = store.claim_run(run_id, "w1")
    fence = claimed["fence_token"]
    store.add_run_message(run_id, "s-api", "user", "你好")
    store.finish_run(
        run_id, status="succeeded", fence_token=fence,
        result={"answer": "ok", "quality_report": {"passed": True}},
        assistant_message={"content": "ok"},
        extra_events=[{"type": "model.response", "payload": {"iteration": 1, "tool_call_count": 0, "model_info": {"profile": "core"}}}],
    )
    skills_dir = tmp_path / "skills"
    mem = SkillMemory(skill_dir=str(skills_dir))
    mem.create_skill("old_skill", "old", metadata={"created_at": "2020-01-01T00:00:00+00:00"})

    monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
    with TestClient(api_server.create_app()) as client:
        api_server._api_state["run_store"] = store
        resp = client.get(f"/runs/{run_id}/inspector", params={"include_schema": "true"})
        assert resp.status_code == 200, resp.text
        body = resp.json()
        assert body["run_id"] == run_id
        assert body["summary"]["quality_passed"] is True
        assert body["turns"] and body["turns"][0]["prompt"]["message_count"] >= 1
        assert any(m["role"] == "user" and "你好" in m["content_preview"] for m in body["turns"][0]["prompt"]["messages"])
        # P0 工具收敛后内置工具 81 个（113 → 81）
        assert body["schema"]["tool_count"] >= 80
        assert client.get("/runs/missing-run/inspector").status_code == 404

        cards = client.get("/benchmarks/scorecards")
        assert cards.status_code == 200 and cards.json()["count"] >= 4
        assert any(c["label"] == "1.3.0" for c in cards.json()["scorecards"])

        plugins = client.get("/plugins")
        assert plugins.status_code == 200 and isinstance(plugins.json()["plugins"], list)

        curated = client.post("/skills/curate", json={"skill_dir": str(skills_dir), "archive_unused_days": 30})
        assert curated.status_code == 200, curated.text
        assert curated.json()["archived"] == ["old_skill"]
