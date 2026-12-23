"""Tests for Gap 5 (Sub-Agent Architecture) and Gap 6 (Three-Level Skill Loading)."""
from __future__ import annotations

import os
import pytest
import shutil
import tempfile
from unittest.mock import AsyncMock, patch

from entelechy.config import AgentConfig
from entelechy.legacy.agent import ReActAgent
from entelechy.core.subagent import SubAgent, SubAgentResult
from entelechy.memory.skill_memory import SkillMemory, SkillRecord
from entelechy.models.llm_adapter import LLMResponse
from entelechy.tools.registry import ToolRegistry


class TestSubAgent:
    @pytest.mark.asyncio
    async def test_subagent_with_restricted_tools(self):
        cfg = AgentConfig()
        cfg.max_react_iterations = 5
        parent = ReActAgent(cfg)

        @parent.registry.register(
            name="mock_calc",
            description="Mock calculator",
            parameters={
                "type": "object",
                "properties": {
                    "x": {"type": "integer"},
                    "y": {"type": "integer"},
                },
                "required": ["x", "y"],
            },
        )
        async def mock_calc(x: int, y: int, context=None):
            return x + y

        @parent.registry.register(
            name="mock_echo",
            description="Mock echo",
            parameters={
                "type": "object",
                "properties": {"msg": {"type": "string"}},
                "required": ["msg"],
            },
        )
        async def mock_echo(msg: str, context=None):
            return msg

        subagent = await parent.create_subagent("math", "Math subagent", ["mock_calc"])

        # Subagent registry should only have mock_calc
        subagent_tools = subagent.registry.list_tools()
        assert len(subagent_tools) == 1
        assert subagent_tools[0].name == "mock_calc"

        # Parent should still have both tools
        parent_tool_names = {t.name for t in parent.registry.list_tools()}
        assert "mock_calc" in parent_tool_names
        assert "mock_echo" in parent_tool_names

        await parent.close()

    @pytest.mark.asyncio
    async def test_subagent_run_completes_within_max_iterations(self):
        cfg = AgentConfig()
        cfg.max_react_iterations = 5
        parent = ReActAgent(cfg)

        subagent = await parent.create_subagent("test", "Test subagent", [])

        mock_resp = LLMResponse(
            content="Thought: I know the answer.\nFinish: The answer is 42."
        )
        with patch.object(subagent.agent.llm, "chat", new=AsyncMock(return_value=mock_resp)):
            result = await subagent.run("What is the answer?")
            assert isinstance(result, SubAgentResult)
            assert result.answer == "The answer is 42."
            assert result.iterations <= subagent.max_iterations
            assert result.iterations == 1
            assert result.tool_calls == []
            assert isinstance(result.trace, list)

        await parent.close()

    @pytest.mark.asyncio
    async def test_subagent_as_tool_via_parent_registry(self):
        cfg = AgentConfig()
        cfg.max_react_iterations = 5
        parent = ReActAgent(cfg)

        subagent = await parent.create_subagent("research", "Research subagent", [])

        # Check that subagent is registered as a tool
        tool_spec = parent.registry.get("subagent_research")
        assert tool_spec is not None
        assert "research" in tool_spec.description.lower()

        # Mock the subagent run via registry execute
        mock_resp = LLMResponse(
            content="Thought: I know.\nFinish: Research result."
        )
        with patch.object(subagent.agent.llm, "chat", new=AsyncMock(return_value=mock_resp)):
            result = await parent.registry.execute(
                "subagent_research",
                {"sub_task": "do research"},
            )
            assert result["success"] is True
            assert "Research result" in str(result["result"])

        await parent.close()


class TestSkillMemoryTiered:
    @pytest.fixture(autouse=True)
    def setup_skills(self, tmp_path):
        self.skill_dir = str(tmp_path / "skills")
        self.memory = SkillMemory(self.skill_dir)
        yield
        if os.path.exists(self.skill_dir):
            shutil.rmtree(self.skill_dir)

    def test_get_skill_level_returns_correct_level(self):
        self.memory.create_skill(
            name="test_skill",
            content={
                "level_1": "Brief summary of skill.",
                "level_2": "Detailed procedure with steps.",
                "level_3": "Full examples and edge cases.",
            },
        )
        level1 = self.memory.get_skill_level("test_skill", 1)
        assert "Brief summary" in level1
        assert "Detailed procedure" not in level1
        assert "Full examples" not in level1

        level2 = self.memory.get_skill_level("test_skill", 2)
        assert "Detailed procedure" in level2
        assert "Brief summary" not in level2
        assert "Full examples" not in level2

        level3 = self.memory.get_skill_level("test_skill", 3)
        assert "Full examples" in level3
        assert "Brief summary" not in level3
        assert "Detailed procedure" not in level3

    def test_get_skill_level_missing_level(self):
        self.memory.create_skill(
            name="partial_skill",
            content={
                "level_1": "Only level 1 content.",
            },
        )
        level2 = self.memory.get_skill_level("partial_skill", 2)
        assert level2 == ""
        level3 = self.memory.get_skill_level("partial_skill", 3)
        assert level3 == ""

    def test_get_skill_level_nonexistent_skill(self):
        assert self.memory.get_skill_level("missing", 1) == ""

    def test_get_skill_context_tiered_respects_max_tokens(self):
        # Create several skills with multi-level content
        for i in range(5):
            self.memory.create_skill(
                name=f"skill_{i}",
                content={
                    "level_1": f"Level 1 for skill {i}.",
                    "level_2": f"Level 2 for skill {i} with more detail here.",
                    "level_3": f"Level 3 for skill {i} with extensive examples and edge cases and lots of content.",
                },
            )

        # With very small budget, should only get level 1 content
        ctx = self.memory.get_skill_context_tiered("skill", max_tokens=80)
        # Approximate: 80 tokens * 4 chars/token = 320 chars
        assert len(ctx) <= 400  # Allow some margin

        # Should include all skill names
        for i in range(5):
            assert f"skill_{i}" in ctx

        # With larger budget, should include level 2
        ctx2 = self.memory.get_skill_context_tiered("skill", max_tokens=300)
        for i in range(5):
            assert f"skill_{i}" in ctx2
        # At least one level 2 should be present if budget permits
        assert "## Level 2" in ctx2 or len(ctx2) <= 400

    def test_skill_creation_with_3_level_dict(self):
        record = self.memory.create_skill(
            name="dict_skill",
            content={
                "level_1": "Summary.",
                "level_2": "Details.",
                "level_3": "Examples.",
            },
        )
        assert "## Level 1" in record.content
        assert "## Level 2" in record.content
        assert "## Level 3" in record.content
        assert "Summary." in record.content
        assert "Details." in record.content
        assert "Examples." in record.content

        read = self.memory.read_skill("dict_skill")
        assert read is not None
        assert read.content == record.content

    def test_get_skill_context_tiered_empty_search(self):
        ctx = self.memory.get_skill_context_tiered("nonexistent_query", max_tokens=1000)
        assert ctx == ""
