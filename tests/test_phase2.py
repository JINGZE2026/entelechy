"""Phase 2 tests for planner, executor, and ReAct agent."""
from __future__ import annotations

import json
import pytest
from unittest.mock import AsyncMock, patch

from entelechy.config import AgentConfig
from entelechy.core.result import AgentResult
from entelechy.legacy.agent import ReActAgent
from entelechy.core.executor import ExecutionResult, Executor
from entelechy.core.planner import PlanResult, Planner
from entelechy.models.llm_adapter import LLMAdapter, LLMResponse
from entelechy.tools import register_builtin_tools
from entelechy.tools.registry import ToolRegistry


# ---- Planner Tests ----

class TestPlanner:
    @pytest.mark.asyncio
    async def test_planner_generates_non_empty_steps(self):
        cfg = AgentConfig()
        adapter = LLMAdapter(cfg)
        mock_resp = LLMResponse(
            content=json.dumps({
                "steps": ["Search for info", "Analyze results", "Summarize findings"],
                "reasoning": "Logical decomposition of the task.",
            })
        )
        with patch.object(adapter, "chat", new=AsyncMock(return_value=mock_resp)):
            planner = Planner(adapter, cfg)
            result = await planner.plan("Research Python async patterns")
            assert isinstance(result, PlanResult)
            assert len(result.steps) > 0
            assert all(isinstance(s, str) for s in result.steps)
            assert result.reasoning != ""
        await adapter.close()

    @pytest.mark.asyncio
    async def test_planner_fallback_on_bad_json(self):
        cfg = AgentConfig()
        adapter = LLMAdapter(cfg)
        mock_resp = LLMResponse(content="this is not json")
        with patch.object(adapter, "chat", new=AsyncMock(return_value=mock_resp)):
            planner = Planner(adapter, cfg)
            result = await planner.plan("Do something")
            assert len(result.steps) == 1
            assert "Fallback" in result.reasoning
        await adapter.close()


# ---- Executor Tests ----

class TestExecutor:
    @pytest.mark.asyncio
    async def test_executor_runs_tool_successfully(self):
        cfg = AgentConfig()
        registry = ToolRegistry(cfg.tools)

        @registry.register(
            name="double",
            description="Double a number",
            parameters={"type": "object", "properties": {"n": {"type": "integer"}}},
        )
        async def double(n: int, context=None):
            return n * 2

        executor = Executor(registry, cfg)
        result = await executor.execute_step('{"tool": "double", "arguments": {"n": 5}}')
        assert result.success is True
        assert result.output == 10
        assert result.tool_used == "double"
        assert result.error is None

    @pytest.mark.asyncio
    async def test_executor_tool_not_found(self):
        cfg = AgentConfig()
        registry = ToolRegistry(cfg.tools)
        executor = Executor(registry, cfg)
        result = await executor.execute_step('{"tool": "missing", "arguments": {}}')
        assert result.success is False
        assert result.tool_used == "missing"
        assert "not found" in result.error

    @pytest.mark.asyncio
    async def test_executor_plain_text_step(self):
        cfg = AgentConfig()
        registry = ToolRegistry(cfg.tools)
        executor = Executor(registry, cfg)
        result = await executor.execute_step("Just a plain text step")
        assert result.success is True
        assert result.output == "Just a plain text step"
        assert result.tool_used is None


# ---- ReAct Agent Tests ----

class TestReActAgent:
    @pytest.mark.asyncio
    async def test_agent_completes_within_max_iterations(self):
        cfg = AgentConfig()
        cfg.max_react_iterations = 5
        agent = ReActAgent(cfg)

        mock_resp = LLMResponse(
            content="Thought: I know the answer.\nFinish: The answer is 42."
        )
        with patch.object(agent.llm, "chat", new=AsyncMock(return_value=mock_resp)):
            result = await agent.run("What is the meaning of life?")
            assert isinstance(result, AgentResult)
            assert result.answer == "The answer is 42."
            assert result.iterations <= cfg.max_react_iterations
            assert result.iterations == 1
        await agent.close()

    @pytest.mark.asyncio
    async def test_agent_runs_tool_and_completes(self):
        cfg = AgentConfig()
        cfg.max_react_iterations = 5
        agent = ReActAgent(cfg)

        @agent.registry.register(
            name="mock_calc",
            description="Mock calculator",
            parameters={
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                },
            },
        )
        async def mock_calc(x: int, y: int, context=None):
            return x + y

        responses = [
            LLMResponse(
                content='Thought: I need to calculate.\nAction: ```json\n{"tool": "mock_calc", "arguments": {"x": 2, "y": 3}}\n```'
            ),
            LLMResponse(
                content="Thought: I have the result.\nFinish: The result is 5."
            ),
        ]
        call_index = 0

        async def mock_chat(*args, **kwargs):
            nonlocal call_index
            resp = responses[call_index]
            call_index += 1
            return resp

        with patch.object(agent.llm, "chat", new=mock_chat):
            result = await agent.run("Calculate 2 plus 3")
            assert result.answer == "The result is 5."
            assert result.iterations == 2
            assert len(result.tool_calls) == 1
            assert result.tool_calls[0]["tool"] == "mock_calc"
        await agent.close()

    @pytest.mark.asyncio
    async def test_agent_result_contains_trace_with_expected_keys(self):
        cfg = AgentConfig()
        cfg.max_react_iterations = 3
        agent = ReActAgent(cfg)

        mock_resp = LLMResponse(
            content="Thought: Direct answer.\nFinish: Hello world."
        )
        with patch.object(agent.llm, "chat", new=AsyncMock(return_value=mock_resp)):
            result = await agent.run("Say hello")
            assert isinstance(result.trace, list)
            assert len(result.trace) > 0
            for entry in result.trace:
                assert "iteration" in entry
                assert "raw_response" in entry
                assert "thought" in entry
                assert "action_type" in entry
                assert "action_content" in entry
        await agent.close()

    @pytest.mark.asyncio
    async def test_agent_max_iterations_exceeded(self):
        cfg = AgentConfig()
        cfg.max_react_iterations = 2
        agent = ReActAgent(cfg)

        mock_resp = LLMResponse(
            content='Thought: I need to do something.\nAction: ```json\n{"tool": "web_search", "arguments": {"query": "test"}}\n```'
        )
        mock_exec = AsyncMock(return_value=ExecutionResult(
            success=True, output={"results": []}, tool_used="web_search", error=None,
        ))
        with patch.object(agent.llm, "chat", new=AsyncMock(return_value=mock_resp)), \
                patch.object(agent.executor, "execute_step", new=mock_exec):
            result = await agent.run("Endless task")
            assert result.iterations == 2
            assert "Maximum iterations" in result.answer
        await agent.close()
