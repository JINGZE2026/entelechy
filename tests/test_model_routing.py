"""ModelRouter enablement tests.

Covers:
- Config parsing (disabled by default; enabled via env / config file).
- Router selection + automatic fallback on provider failure.
- Agent wiring helpers (_infer_task_type, _route_chat) without spinning up a
  full ReActAgent.
"""
import json

import pytest

from entelechy.config import AgentConfig
from entelechy.legacy.agent import ReActAgent
from entelechy.models.llm_adapter import Message
from entelechy.models.model_router import ModelProfile, ModelRouter, TaskType


class _StubAdapter:
    """Minimal adapter stand-in for router tests."""

    def __init__(self, out="stub-response"):
        self.out = out

    async def chat(self, messages, **kwargs):
        return self.out

    async def close(self):
        pass


class _RaisingAdapter:
    """Adapter that always fails, for fallback tests."""

    async def chat(self, messages, **kwargs):
        raise RuntimeError("provider down")

    async def close(self):
        pass


# ---------------------------------------------------------------------------
# Config
# ---------------------------------------------------------------------------

def test_routing_disabled_by_default():
    cfg = AgentConfig()
    assert cfg.routing.enabled is False
    assert cfg.routing.profiles == []


def test_routing_from_env(monkeypatch):
    monkeypatch.setenv("ENTELECHY_ROUTER_ENABLED", "1")
    monkeypatch.setenv(
        "ENTELECHY_ROUTER_PROFILES",
        json.dumps([
            {
                "name": "deepseek-flash",
                "provider": "deepseek",
                "model": "deepseek-v4-flash",
                "task_types": ["reasoning", "code"],
                "reasoning_model": True,
            }
        ]),
    )
    monkeypatch.setenv("ENTELECHY_ROUTING", json.dumps({"reasoning": "deepseek-flash"}))
    cfg = AgentConfig.from_env()
    assert cfg.routing.enabled is True
    assert cfg.routing.profiles[0].name == "deepseek-flash"
    assert cfg.routing.profiles[0].provider == "deepseek"
    assert cfg.routing.routing == {"reasoning": "deepseek-flash"}


def test_routing_from_file(tmp_path):
    path = tmp_path / "config.json"
    path.write_text(
        json.dumps({
            "routing": {
                "enabled": True,
                "profiles": [
                    {"name": "glm-flagship", "provider": "glm", "model": "glm-5", "priority": 5}
                ],
                "routing": {"code": "glm-flagship"},
            }
        }),
        encoding="utf-8",
    )
    cfg = AgentConfig.from_file(str(path))
    assert cfg.routing.enabled is True
    assert cfg.routing.profiles[0].name == "glm-flagship"
    assert cfg.routing.routing == {"code": "glm-flagship"}


# ---------------------------------------------------------------------------
# Router: selection + fallback
# ---------------------------------------------------------------------------

def test_route_task_type_selection():
    router = ModelRouter()
    router.add_profile(ModelProfile(name="cheap", provider="x", adapter=_StubAdapter(), priority=1))
    router.add_profile(
        ModelProfile(name="reasoner", provider="y", adapter=_StubAdapter(), priority=10,
                     reasoning_model=True)
    )
    router.set_task_routing(TaskType.REASONING, ["reasoner"])
    decision = router.route([Message(role="user", content="deep math")], task_type=TaskType.REASONING)
    assert decision is not None
    assert decision.profile.name == "reasoner"


def test_route_prefer_cheap():
    router = ModelRouter()
    router.add_profile(
        ModelProfile(name="flagship", provider="x", adapter=_StubAdapter(),
                     cost_per_1k_input=10.0, priority=10)
    )
    router.add_profile(
        ModelProfile(name="budget", provider="y", adapter=_StubAdapter(),
                     cost_per_1k_input=0.1, priority=1)
    )
    decision = router.route(
        [Message(role="user", content="hi")], task_type=TaskType.CHAT, prefer_cheap=True
    )
    assert decision is not None
    assert decision.profile.name == "budget"


@pytest.mark.asyncio
async def test_router_fallback_on_failure():
    router = ModelRouter()
    router.add_profile(ModelProfile(name="primary", provider="x", adapter=_RaisingAdapter()))
    router.add_profile(ModelProfile(name="backup", provider="y", adapter=_StubAdapter("ok")))
    router.set_task_routing(TaskType.CHAT, ["primary", "backup"])
    resp = await router.chat([Message(role="user", content="hi")], task_type=TaskType.CHAT)
    assert resp == "ok"
    summary = router.get_usage_summary()
    assert summary["primary"]["failures"] >= 1
    assert summary["backup"]["requests"] >= 1


# ---------------------------------------------------------------------------
# Agent wiring helpers
# ---------------------------------------------------------------------------

def test_infer_task_type_mapping():
    agent = object.__new__(ReActAgent)
    assert ReActAgent._infer_task_type(agent, "帮我写一个排序函数", "") == TaskType.CODE
    assert ReActAgent._infer_task_type(agent, "修复这个 bug", "") == TaskType.CODE
    assert ReActAgent._infer_task_type(agent, "深度数学证明", "deep_think") == TaskType.REASONING
    assert ReActAgent._infer_task_type(agent, "深度数学证明", "plan_exec") == TaskType.REASONING
    assert ReActAgent._infer_task_type(agent, "今天天气怎么样", "") == TaskType.CHAT


@pytest.mark.asyncio
async def test_route_chat_uses_plain_llm_when_disabled():
    """Routing disabled → _route_chat must behave exactly like self.llm.chat."""
    agent = object.__new__(ReActAgent)
    agent.model_router = None
    agent.config = AgentConfig()  # routing.enabled = False

    class _FakeLLM:
        async def chat(self, messages, **kwargs):
            return "plain-llm"

    agent.llm = _FakeLLM()
    resp = await ReActAgent._route_chat(agent, [Message(role="user", content="hi")], TaskType.CHAT)
    assert resp == "plain-llm"


@pytest.mark.asyncio
async def test_route_chat_uses_router_when_enabled():
    """Routing enabled + healthy router → _route_chat goes through the router."""
    agent = object.__new__(ReActAgent)
    cfg = AgentConfig()
    cfg.routing.enabled = True
    agent.config = cfg

    router = ModelRouter()
    router.add_profile(ModelProfile(name="default", provider="x", adapter=_StubAdapter("routed")))
    agent.model_router = router

    class _FakeLLM:
        async def chat(self, messages, **kwargs):
            return "plain-llm"

    agent.llm = _FakeLLM()
    resp = await ReActAgent._route_chat(agent, [Message(role="user", content="hi")], TaskType.CHAT)
    assert resp == "routed"


@pytest.mark.asyncio
async def test_route_chat_falls_back_when_router_fails():
    """Router failure must degrade to the primary LLM, never crash the agent."""
    agent = object.__new__(ReActAgent)
    cfg = AgentConfig()
    cfg.routing.enabled = True
    agent.config = cfg

    router = ModelRouter()
    router.add_profile(ModelProfile(name="default", provider="x", adapter=_RaisingAdapter()))
    agent.model_router = router

    class _FakeLLM:
        async def chat(self, messages, **kwargs):
            return "fallback-llm"

    agent.llm = _FakeLLM()
    resp = await ReActAgent._route_chat(agent, [Message(role="user", content="hi")], TaskType.CHAT)
    assert resp == "fallback-llm"
