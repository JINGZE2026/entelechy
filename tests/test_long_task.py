"""Long-running task engineering tests (#5).

Covers the parity work vs Codex / Claude Code long tasks:
- config knobs and their defaults (inert unless ``long_running`` enabled)
- lifted iteration cap in long-running mode
- failure-budget early stop in both the ReAct and function-calling loops
- auto-plan injection past ``planner_auto_threshold``
- unchanged default (25-iteration) behavior when long-running is off
"""
from __future__ import annotations

import pytest

from entelechy.config import AgentConfig
from entelechy.legacy.agent import ReActAgent
from entelechy.core.executor import ExecutionResult
from entelechy.core.permissions import PermissionManager, PermissionMode
from entelechy.core.planner import PlanResult
from entelechy.models.llm_adapter import LLMResponse, Message, ToolCall


def _make_config(**overrides) -> AgentConfig:
    defaults = {
        "otel_enabled": False,
        "container_isolation_level": "thread",
    }
    defaults.update(overrides)
    return AgentConfig(**defaults)


def _make_agent(config: AgentConfig, monkeypatch) -> ReActAgent:
    """Lightweight ReActAgent with all run() side effects stubbed."""
    agent = object.__new__(ReActAgent)
    agent.config = config
    agent.otel_manager = None
    agent.v2_memory = None
    agent.memory = None
    agent.anti_pattern_lib = None
    agent.harness = None
    agent._conversation_history = []
    agent._last_history_mode = ""
    agent._episodic_store = None
    agent._active_stream_messages = []
    agent._react_persona = None
    agent.session_workspace = None

    class _Registry:
        def get_tool_schemas_json(self) -> str:
            return "[]"

        def to_openai_functions(self):
            return [{"type": "function", "function": {"name": "shell_execute", "parameters": {"type": "object", "properties": {"cmd": {"type": "string"}}}}}]

    class _Compressor:
        def should_compress(self, messages) -> bool:
            return False

    class _LLM:
        def trim_messages(self, messages):
            return messages

    agent.registry = _Registry()
    agent.compressor = _Compressor()
    agent.llm = _LLM()
    agent.use_native_tools = True
    agent.permissions = PermissionManager(mode=PermissionMode.FULL_AUTO)
    agent._tool_result_cache = {}
    agent._tool_cache_ttl = 0

    class _Executor:
        def __init__(self):
            self.results: list[ExecutionResult] = []
            self.calls = 0

        async def execute_step(self, action_content, context=None, **kw):
            self.calls += 1
            if self.results:
                return self.results.pop(0)
            return ExecutionResult(success=True, output="ok", tool_used="file_write", error=None)

        async def execute_tool(self, tool_name, arguments, context=None, **kw):
            self.calls += 1
            if self.results:
                return self.results.pop(0)
            return ExecutionResult(success=True, output="ok", tool_used=tool_name, error=None)

    agent.executor = _Executor()

    async def _no_guard(*args, **kwargs):
        return False, None

    async def _noop(*args, **kwargs):
        return None

    async def _noop_episode(*args, **kwargs):
        return None

    monkeypatch.setattr(agent, "_guard_check", _no_guard)
    monkeypatch.setattr(agent, "_get_v2_think_mode", lambda *a, **k: "")
    monkeypatch.setattr(agent, "_get_v2_rag_context", _noop)
    monkeypatch.setattr(agent, "_get_v2_memory_context", lambda *a, **k: "")
    monkeypatch.setattr(agent, "_record_episode", _noop_episode)
    monkeypatch.setattr(agent, "_schedule_auto_evolution", _noop_episode)
    monkeypatch.setattr(agent, "_get_react_persona", lambda *a, **k: "test persona")
    return agent


def _stub_route(agent, responses: list[str], monkeypatch):
    """Feed canned LLM texts into the ReAct loop via _route_chat."""
    queue = list(responses)

    async def _route(self, messages, task_type, **kw):
        text = queue.pop(0) if queue else "Finish: done"
        return LLMResponse(content=text)

    monkeypatch.setattr(ReActAgent, "_route_chat", _route)


class TestLongTaskConfig:
    def test_defaults_inert(self):
        cfg = _make_config()
        assert cfg.max_react_iterations == 25
        assert cfg.long_running is False
        assert cfg.long_task_max_iterations == 60
        assert cfg.planner_auto_threshold == 6
        assert cfg.heartbeat_every == 5
        assert cfg.failure_budget == 3
        assert cfg.max_plan_steps == 12

    def test_can_enable(self):
        cfg = _make_config(long_running=True, failure_budget=5)
        assert cfg.long_running is True
        assert cfg.failure_budget == 5


class TestIterationCap:
    @pytest.mark.asyncio
    async def test_default_cap_unchanged_when_off(self, monkeypatch):
        cfg = _make_config()
        agent = _make_agent(cfg, monkeypatch)
        # Always take an action, never finish → hits the default 25-iteration cap.
        _stub_route(agent, ['Thought: t\nAction: {"tool": "file_write", "arguments": {}}'] * 30, monkeypatch)
        result = await agent.run("long task")
        assert result.iterations == 25
        assert "Maximum iterations" in result.answer

    @pytest.mark.asyncio
    async def test_cap_lifted_when_long_running(self, monkeypatch):
        cfg = _make_config(long_running=True)
        agent = _make_agent(cfg, monkeypatch)
        _stub_route(agent, ['Thought: t\nAction: {"tool": "file_write", "arguments": {}}'] * 80, monkeypatch)
        result = await agent.run("long task")
        assert result.iterations == cfg.long_task_max_iterations == 60
        assert "Maximum iterations" in result.answer


class TestFailureBudget:
    @pytest.mark.asyncio
    async def test_stops_after_consecutive_failures(self, monkeypatch):
        cfg = _make_config(long_running=True, failure_budget=3)
        agent = _make_agent(cfg, monkeypatch)
        agent.executor.results = [
            ExecutionResult(success=False, output=None, tool_used="shell_execute", error="boom 1"),
            ExecutionResult(success=False, output=None, tool_used="shell_execute", error="boom 2"),
            ExecutionResult(success=False, output=None, tool_used="shell_execute", error="boom 3"),
        ]
        _stub_route(agent, ['Thought: t\nAction: {"tool": "shell_execute", "arguments": {}}'] * 10, monkeypatch)
        result = await agent.run("long task")
        assert "任务中止" in result.answer
        assert "boom 3" in result.answer
        assert result.iterations == 3
        assert result.trace[-1]["stopped_by_failure_budget"] is True

    @pytest.mark.asyncio
    async def test_success_resets_failure_counter(self, monkeypatch):
        cfg = _make_config(long_running=True, failure_budget=2)
        agent = _make_agent(cfg, monkeypatch)
        agent.executor.results = [
            ExecutionResult(success=False, output=None, tool_used="shell_execute", error="boom"),
            ExecutionResult(success=True, output="recovered", tool_used="file_write", error=None),
        ]
        _stub_route(agent, ['Thought: t\nAction: {"tool": "shell_execute", "arguments": {}}'] * 4, monkeypatch)
        result = await agent.run("long task")
        # 2 failures never happen consecutively (success in between) → finish normally.
        assert "任务中止" not in result.answer
        assert result.answer == "done"

    @pytest.mark.asyncio
    async def test_function_calling_budget_stop(self, monkeypatch):
        cfg = _make_config(long_running=True, failure_budget=2)
        agent = _make_agent(cfg, monkeypatch)
        agent.executor.results = [
            ExecutionResult(success=False, output=None, tool_used="shell_execute", error="boom 1"),
            ExecutionResult(success=False, output=None, tool_used="shell_execute", error="boom 2"),
        ]

        tool_resp = LLMResponse(
            content="",
            finish_reason="tool_calls",
            tool_calls=[
                ToolCall(id="c1", name="shell_execute", arguments='{"cmd": "x"}'),
                ToolCall(id="c2", name="shell_execute", arguments='{"cmd": "y"}'),
            ],
        )

        calls = {"n": 0}

        async def _chat_tool(messages, **kw):
            calls["n"] += 1
            if calls["n"] == 1:
                return tool_resp
            return LLMResponse(content="Finish: done")

        agent.llm.chat = _chat_tool
        result = await agent.run_with_tools("long task")
        assert "任务中止" in result.answer
        assert result.iterations == 1  # budget hit within the first tool batch


class TestAutoPlan:
    @pytest.mark.asyncio
    async def test_plan_injected_past_threshold(self, monkeypatch):
        cfg = _make_config(long_running=True, planner_auto_threshold=2, max_plan_steps=3)
        agent = _make_agent(cfg, monkeypatch)

        async def _fake_plan(self_planner, task_description, context=None):
            return PlanResult(steps=["步骤A", "步骤B", "步骤C"], reasoning="test")

        monkeypatch.setattr("entelechy.core.planner.Planner.plan", _fake_plan)
        # Two tool actions (iterations 1-2), then finish at iteration 3.
        _stub_route(agent, [
            'Thought: t\nAction: {"tool": "file_write", "arguments": {}}',
            'Thought: t\nAction: {"tool": "file_write", "arguments": {}}',
            "Finish: 完成",
        ], monkeypatch)

        result = await agent.run("长任务")
        plan_events = [t for t in result.trace if t.get("event") == "auto_plan"]
        assert len(plan_events) == 1
        assert plan_events[0]["steps"] == ["步骤A", "步骤B", "步骤C"]
        assert plan_events[0]["iteration"] == 2
        assert result.iterations == 3

    @pytest.mark.asyncio
    async def test_no_plan_when_threshold_zero(self, monkeypatch):
        cfg = _make_config(long_running=True, planner_auto_threshold=0)
        agent = _make_agent(cfg, monkeypatch)

        async def _fake_plan(self_planner, task_description, context=None):
            raise AssertionError("planner must not be called")

        monkeypatch.setattr("entelechy.core.planner.Planner.plan", _fake_plan)
        _stub_route(agent, ['Thought: t\nAction: {"tool": "file_write", "arguments": {}}'] * 6, monkeypatch)
        result = await agent.run("长任务")
        assert not [t for t in result.trace if t.get("event") == "auto_plan"]


class TestToolCallBudget:
    @pytest.mark.asyncio
    async def test_six_tool_calls_execute_in_one_run(self, monkeypatch):
        cfg = _make_config(max_tool_calls=10)
        agent = _make_agent(cfg, monkeypatch)
        calls = {"n": 0}

        async def _chat(messages, **kwargs):
            calls["n"] += 1
            if calls["n"] == 1:
                return LLMResponse(
                    content="",
                    finish_reason="tool_calls",
                    tool_calls=[
                        ToolCall(id=f"c{i}", name="file_write", arguments='{"path": "x"}')
                        for i in range(6)
                    ],
                )
            return LLMResponse(content="done")

        agent.llm.chat = _chat
        result = await agent.run_with_tools("six tools")

        assert calls["n"] == 2
        assert len(result.tool_calls) == 6
        assert result.answer == "done"

    @pytest.mark.asyncio
    async def test_budget_exceeded_is_explicit_not_fabricated(self, monkeypatch):
        cfg = _make_config(max_tool_calls=2)
        agent = _make_agent(cfg, monkeypatch)
        calls = {"n": 0}

        async def _chat(messages, **kwargs):
            calls["n"] += 1
            return LLMResponse(
                content="",
                finish_reason="tool_calls",
                tool_calls=[
                    ToolCall(id=f"c{i}", name="file_write", arguments='{"path": "x"}')
                    for i in range(3)
                ],
            )

        agent.llm.chat = _chat
        result = await agent.run_with_tools("too many tools")

        # No second toolless LLM call is fabricated into a fake final answer.
        assert calls["n"] == 1
        assert "budget_exceeded" in result.answer
        assert result.tool_calls == []
        assert any(t.get("event") == "budget_exceeded" for t in result.trace)

    @pytest.mark.asyncio
    async def test_stream_budget_exceeded_emits_explicit_error(self, monkeypatch):
        import json
        from entelechy.models.llm_adapter import ReactStreamChunk

        cfg = _make_config(max_tool_calls=2)
        agent = _make_agent(cfg, monkeypatch)
        agent._active_stream_task = None
        agent._active_stream_checkpoint_messages = []
        calls = {"n": 0}

        async def _chat(messages, **kwargs):
            calls["n"] += 1

            async def _gen():
                yield ReactStreamChunk(
                    text="",
                    tool_calls=[
                        ToolCall(id=f"c{i}", name="file_write", arguments='{"path": "x"}')
                        for i in range(3)
                    ],
                )

            return _gen()

        agent.llm.chat = _chat
        events = [json.loads(line) async for line in agent.run_stream("too many tools")]

        assert calls["n"] == 1
        assert any(e.get("type") == "error" and e.get("code") == "budget_exceeded" for e in events)
        assert not any(e.get("type") == "phase" and e.get("phase") == "completed" for e in events)
