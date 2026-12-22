"""W62 / C6 模型路由接主路径 + fallback + 轻任务路由契约测试（无网络）。"""
from __future__ import annotations

import json
import types

import pytest

from entelechy.config import AgentConfig
from entelechy.core.model_gateway import (
    FallbackModelGateway,
    ModelCallError,
    ModelResponse,
)
from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.core.task_planner import generate_plan
from entelechy.models.llm_adapter import ToolCall


class _Gateway:
    def __init__(self, responses=None, name="gw"):
        self.responses = list(responses or [])
        self.calls = 0
        self.tools_seen = []
        self.name = name

    async def complete(self, messages, tools=None, **kwargs):
        self.tools_seen.append(tools)
        response = self.responses[min(self.calls, len(self.responses) - 1)]
        self.calls += 1
        if isinstance(response, Exception):
            raise response
        if callable(response):
            return await response(messages, tools)
        return response

    async def light_complete(self, messages, tools=None, **kwargs):
        return await self.complete(messages, tools, **kwargs)


class _Adapter:
    """Minimal adapter exposing chat(); wrapped by AdapterModelGateway."""

    def __init__(self, content="from adapter", fail=False):
        self.content = content
        self.fail = fail
        self.calls = 0
        self.cfg = types.SimpleNamespace(temperature=0.7, max_tokens=1024, reasoning_effort=None)

    async def chat(self, messages, tools=None, **kwargs):
        self.calls += 1
        if self.fail:
            raise ConnectionError("adapter down")
        return {"content": self.content, "tool_calls": [], "usage": {}, "model": "adapter-model"}


@pytest.mark.asyncio
async def test_fallback_gateway_switches_on_primary_failure():
    primary = _Gateway([ModelCallError("primary down")])
    fallback = _Gateway([ModelResponse(content="fallback answer", model="fb-model")])
    events = []

    def _on_fb(payload):
        events.append(payload)

    gw = FallbackModelGateway(primary, [fallback], on_fallback=_on_fb, primary_name="main",
                              fallback_names=["backup"])
    resp = await gw.complete([])
    assert resp.content == "fallback answer"
    assert resp.fallback_from == "main"
    assert resp.fallback_model == "backup"
    assert gw.fallback_count == 1
    assert events and events[0]["from"] == "main" and events[0]["to"] == "backup"


@pytest.mark.asyncio
async def test_fallback_gateway_skips_when_primary_ok():
    primary = _Gateway([ModelResponse(content="ok", model="main-model")])
    fallback = _Gateway([ModelResponse(content="unused")])
    gw = FallbackModelGateway(primary, [fallback])
    resp = await gw.complete([])
    assert resp.content == "ok"
    assert resp.fallback_from is None
    assert fallback.calls == 0
    assert gw.fallback_count == 0


@pytest.mark.asyncio
async def test_fallback_gateway_all_failed_raises():
    gw = FallbackModelGateway(
        _Gateway([ModelCallError("p down")]),
        [_Gateway([RuntimeError("f down")])],
    )
    with pytest.raises(ModelCallError):
        await gw.complete([])


@pytest.mark.asyncio
async def test_fallback_gateway_does_not_mask_truncation():
    primary = _Gateway([ModelCallError("truncated", retryable=True, truncated=True)])
    fallback = _Gateway([ModelResponse(content="should not be used")])
    gw = FallbackModelGateway(primary, [fallback])
    with pytest.raises(ModelCallError) as exc:
        await gw.complete([])
    assert exc.value.truncated is True
    assert fallback.calls == 0


@pytest.mark.asyncio
async def test_light_complete_prefers_light_model_and_falls_back():
    primary = _Gateway([ModelResponse(content="from primary")])
    light = _Gateway([ModelResponse(content="from light")])
    gw = FallbackModelGateway(primary, [], light=light)
    resp = await gw.light_complete([])
    assert resp.content == "from light"
    assert gw.light_calls == 1 and primary.calls == 0

    light_broken = _Gateway([RuntimeError("light down")])
    gw2 = FallbackModelGateway(primary, [], light=light_broken)
    resp2 = await gw2.light_complete([])
    assert resp2.content == "from primary"


@pytest.mark.asyncio
async def test_planner_uses_light_complete_when_available():
    plan_json = json.dumps({
        "task_type": "research", "goal": "g",
        "milestones": [{"id": "m1", "title": "t", "acceptance": ["ok"]}],
    }, ensure_ascii=False)
    primary = _Gateway([ModelResponse(content="main shouldn't be used")])
    light = _Gateway([ModelResponse(content=plan_json)])
    gw = FallbackModelGateway(primary, [], light=light)
    plan = await generate_plan(gw, "深度调研某个领域近两年的进展并写报告")
    assert plan is not None and plan.task_type == "research"
    assert light.calls == 1 and primary.calls == 0


@pytest.mark.asyncio
async def test_fallback_gateway_wraps_adapters():
    primary = _Adapter(fail=True)
    backup = _Adapter(content="backup adapter answer")
    gw = FallbackModelGateway(primary, [backup], fallback_names=["backup"])
    resp = await gw.complete([])
    assert resp.content == "backup adapter answer"
    assert resp.fallback_from == "primary" and resp.fallback_model == "backup"
    assert backup.calls >= 1


class _Registry:
    def to_openai_functions(self, profile=None):
        return [{"type": "function", "function": {
            "name": "web_search", "description": "s", "parameters": {"type": "object", "properties": {}},
        }}]

    def get(self, name):
        return None


class _Executor:
    registry = _Registry()

    async def execute_tool(self, tool_name, arguments, context=None):
        from entelechy.core.executor import ExecutionResult

        return ExecutionResult(True, {"ok": True}, tool_name, None)


@pytest.mark.asyncio
async def test_runner_records_fallback_trace_and_continues(tmp_path):
    # First call fails on primary → fallback answers final → run succeeds.
    primary = _Gateway([ModelCallError("primary down")])
    fallback = _Gateway([ModelResponse(content="备选模型完成", model="fb-model")])
    gw = FallbackModelGateway(primary, [fallback], primary_name="main", fallback_names=["backup"])
    store = RunStore(tmp_path / "runs.db")
    runner = NativeAgentRunner(
        store=store, gateway=gw, executor=_Executor(),
        policy=AgentRuntimePolicy(enable_planning=False, enable_rubric_gate=False),
        context={"workspace": str(tmp_path)},
    )
    result = await runner.run("帮我完成一个需要调用工具的短任务", session_id="s1")
    assert result.status == "succeeded"
    assert result.answer == "备选模型完成"
    events = store.get_events(result.run_id, limit=500)
    types = [e["type"] for e in events]
    assert "run.model_fallback" in types
    fb_event = [e for e in events if e["type"] == "run.model_fallback"][0]
    assert fb_event["payload"]["from"] == "main"
    assert fb_event["payload"]["to"] == "backup"
    progress = [e for e in events if e["type"] == "run.progress"][-1]
    assert progress["payload"].get("fallback_from") == "main"
    final_resp = [e for e in events if e["type"] == "model.response"][-1]
    assert final_resp["payload"]["model_info"].get("fallback_from") == "main"


@pytest.mark.asyncio
async def test_runner_summarizer_uses_light_complete(tmp_path):
    light = _Gateway([ModelResponse(content="摘要")])
    primary = _Gateway([ModelResponse(content="主模型")])
    gw = FallbackModelGateway(primary, [], light=light)
    store = RunStore(tmp_path / "runs.db")
    runner = NativeAgentRunner(store=store, gateway=gw, executor=_Executor())
    resp = await runner._summarize_complete([])
    assert resp.content == "摘要"
    assert light.calls == 1 and primary.calls == 0


def test_select_runner_gateway_builds_fallback_and_light(monkeypatch):
    from entelechy import api_server
    from entelechy.models.model_router import TaskType

    default_llm = _Adapter(content="default")
    backup = _Adapter(content="backup")
    light = _Adapter(content="light")

    class FakeRouter:
        def __init__(self):
            self._profiles = {
                "default": types.SimpleNamespace(name="default", adapter=default_llm),
                "backup": types.SimpleNamespace(name="backup", adapter=backup),
                "cheap": types.SimpleNamespace(name="cheap", adapter=light),
            }

        def route(self, messages, task_type=TaskType.CHAT, **kwargs):
            profile = types.SimpleNamespace(name="default", adapter=default_llm)
            return types.SimpleNamespace(profile=profile, fallback_chain=["backup"])

    routing = types.SimpleNamespace(enabled=True, auto_fallback=True, light_profile="cheap")
    agent = types.SimpleNamespace(
        llm=default_llm, model_router=FakeRouter(),
        config=types.SimpleNamespace(routing=routing),
    )
    gateway, name = api_server._select_runner_gateway(agent, "写一段摘要")
    assert isinstance(gateway, FallbackModelGateway)
    assert name == "default"
    assert getattr(gateway.light, "adapter", None) is light
    assert [n for n, _ in gateway.fallbacks][:1] == ["backup"]
    assert getattr(gateway.fallbacks[0][1], "adapter", None) is backup

    # routing disabled but auto_fallback still wraps the default LLM with backups
    routing_off = types.SimpleNamespace(enabled=False, auto_fallback=True, light_profile="")
    agent_off = types.SimpleNamespace(
        llm=default_llm, model_router=FakeRouter(),
        config=types.SimpleNamespace(routing=routing_off),
    )
    gw2, nm2 = api_server._select_runner_gateway(agent_off, "普通任务")
    assert isinstance(gw2, FallbackModelGateway) and nm2 == "default"
    assert gw2.light is None


def test_routing_config_new_fields():
    cfg = AgentConfig()
    assert cfg.routing.auto_fallback is True
    assert cfg.routing.light_profile == ""
