"""Phase 4 tests for evolution engine: skill extractor + reflection engine."""
from __future__ import annotations

import json
import pytest
from unittest.mock import AsyncMock

from entelechy.config import EvolutionConfig
from entelechy.core.result import AgentResult
from entelechy.evolution.skill_extractor import SkillExtractor
from entelechy.evolution.reflection_engine import ReflectionEngine
from entelechy.evolution.promotion_gate import SkillCandidate
from entelechy.memory.episodic_store import EpisodicStore
from entelechy.memory.skill_memory import SkillMemory
from entelechy.models.llm_adapter import LLMAdapter, LLMResponse


@pytest.fixture
def evolution_config() -> EvolutionConfig:
    return EvolutionConfig(
        skill_dir="skills",
        complexity_threshold=0.6,
        optimize_min_calls=3,
        optimize_success_threshold=0.8,
        judge_prompt_template="Evaluate: {prompt}",
    )


@pytest.fixture
def tmp_skill_memory(tmp_path) -> SkillMemory:
    return SkillMemory(skill_dir=str(tmp_path / "skills"))


@pytest.fixture
def tmp_episodic_store(tmp_path) -> EpisodicStore:
    db_path = str(tmp_path / "test_episodes.db")
    return EpisodicStore(db_path=db_path)


@pytest.fixture
def mock_llm_adapter(evolution_config) -> LLMAdapter:
    # Create a minimal AgentConfig just for the adapter
    from entelechy.config import AgentConfig
    cfg = AgentConfig()
    return LLMAdapter(cfg)


# ---- SkillExtractor Tests ----

class TestSkillExtractor:
    @pytest.mark.asyncio
    async def test_should_extract_returns_true_for_complex_successful_task(
        self, mock_llm_adapter, tmp_skill_memory, evolution_config
    ):
        extractor = SkillExtractor(mock_llm_adapter, tmp_skill_memory, evolution_config)

        # Mock judge to return high complexity
        mock_llm_adapter.judge = AsyncMock(return_value={"score": 8.0, "reasoning": "Complex multi-step task"})

        result = AgentResult(
            answer="Success result",
            iterations=5,
            tool_calls=[{"tool": "web_search"}, {"tool": "file_read"}],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "t1", "action_type": "action", "action_content": "...", "observation": "Observation: ok"},
                {"iteration": 2, "raw_response": "...", "thought": "t2", "action_type": "finish", "action_content": "Success result"},
            ],
        )

        assert await extractor.should_extract(result) is True

    @pytest.mark.asyncio
    async def test_should_extract_returns_false_for_simple_task(
        self, mock_llm_adapter, tmp_skill_memory, evolution_config
    ):
        extractor = SkillExtractor(mock_llm_adapter, tmp_skill_memory, evolution_config)

        # Mock judge to return low complexity
        mock_llm_adapter.judge = AsyncMock(return_value={"score": 4.0, "reasoning": "Simple task"})

        result = AgentResult(
            answer="Simple answer",
            iterations=1,
            tool_calls=[],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "t1", "action_type": "finish", "action_content": "Simple answer"},
            ],
        )

        assert await extractor.should_extract(result) is False

    @pytest.mark.asyncio
    async def test_should_extract_returns_false_when_trace_has_error(
        self, mock_llm_adapter, tmp_skill_memory, evolution_config
    ):
        extractor = SkillExtractor(mock_llm_adapter, tmp_skill_memory, evolution_config)

        result = AgentResult(
            answer="Success after retry",
            iterations=3,
            tool_calls=[],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "t1", "action_type": "action", "action_content": "...", "observation": "Error: something went wrong"},
                {"iteration": 2, "raw_response": "...", "thought": "t2", "action_type": "finish", "action_content": "Success after retry"},
            ],
        )

        # Even if judge would say high complexity, errors should disqualify
        mock_llm_adapter.judge = AsyncMock(return_value={"score": 9.0, "reasoning": "Complex"})
        assert await extractor.should_extract(result) is False

    @pytest.mark.asyncio
    async def test_extract_creates_valid_skill_record(
        self, mock_llm_adapter, tmp_skill_memory, evolution_config
    ):
        extractor = SkillExtractor(mock_llm_adapter, tmp_skill_memory, evolution_config)

        skill_md = (
            "## Description\n"
            "A test skill for web research.\n\n"
            "## Trigger Conditions\n"
            "When the user asks for research.\n\n"
            "## Standard Procedure\n"
            "1. Search the web\n"
            "2. Summarize\n\n"
            "## Required Tools\n"
            "- web_search\n\n"
            "## Example Input/Output\n"
            "Input: Research Python\nOutput: Python is a language."
        )
        mock_llm_adapter.chat = AsyncMock(return_value=LLMResponse(content=skill_md))

        result = AgentResult(
            answer="Research complete",
            iterations=2,
            tool_calls=[{"tool": "web_search"}],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "search", "action_type": "action", "action_content": "...", "observation": "Observation: results"},
                {"iteration": 2, "raw_response": "...", "thought": "done", "action_type": "finish", "action_content": "Research complete"},
            ],
        )

        record = await extractor.extract(result, original_query="Research Python async patterns")
        assert record is not None
        assert record.name == "research-python-async-patterns"
        assert "Description" in record.content
        assert isinstance(record, SkillCandidate)
        assert "web_search" in record.tools

        # Legacy Markdown extraction is isolated: it must not become an
        # active skill before passing the promotion gate.
        read = tmp_skill_memory.read_skill(record.name)
        assert read is None

    @pytest.mark.asyncio
    async def test_extract_handles_code_fences(
        self, mock_llm_adapter, tmp_skill_memory, evolution_config
    ):
        extractor = SkillExtractor(mock_llm_adapter, tmp_skill_memory, evolution_config)

        skill_md = (
            "```markdown\n"
            "## Description\n"
            "Fenced skill content.\n"
            "```"
        )
        mock_llm_adapter.chat = AsyncMock(return_value=LLMResponse(content=skill_md))

        result = AgentResult(
            answer="Done",
            iterations=1,
            tool_calls=[],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "t", "action_type": "finish", "action_content": "Done"},
            ],
        )

        record = await extractor.extract(result, original_query="Simple task")
        assert record is not None
        assert "```markdown" not in record.content
        assert "Fenced skill content" in record.content


# ---- ReflectionEngine Tests ----

class TestReflectionEngine:
    @pytest.mark.asyncio
    async def test_should_reflect_returns_true_for_failed_task(
        self, mock_llm_adapter, tmp_episodic_store, evolution_config
    ):
        engine = ReflectionEngine(mock_llm_adapter, tmp_episodic_store, evolution_config)

        result = AgentResult(
            answer="Error: tool not found",
            iterations=2,
            tool_calls=[{"tool": "bad_tool"}],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "t1", "action_type": "action", "action_content": "...", "observation": "Error: tool not found"},
            ],
        )

        assert await engine.should_reflect(result) is True

    @pytest.mark.asyncio
    async def test_should_reflect_returns_true_for_failed_in_answer(
        self, mock_llm_adapter, tmp_episodic_store, evolution_config
    ):
        engine = ReflectionEngine(mock_llm_adapter, tmp_episodic_store, evolution_config)

        result = AgentResult(
            answer="The operation failed due to timeout",
            iterations=1,
            tool_calls=[],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "t1", "action_type": "finish", "action_content": "The operation failed due to timeout"},
            ],
        )

        assert await engine.should_reflect(result) is True

    @pytest.mark.asyncio
    async def test_should_reflect_returns_false_for_successful_task(
        self, mock_llm_adapter, tmp_episodic_store, evolution_config
    ):
        engine = ReflectionEngine(mock_llm_adapter, tmp_episodic_store, evolution_config)

        result = AgentResult(
            answer="All good",
            iterations=1,
            tool_calls=[],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "t1", "action_type": "finish", "action_content": "All good"},
            ],
        )

        assert await engine.should_reflect(result) is False

    @pytest.mark.asyncio
    async def test_reflect_saves_reflection_to_episodic_store(
        self, mock_llm_adapter, tmp_episodic_store, evolution_config
    ):
        engine = ReflectionEngine(mock_llm_adapter, tmp_episodic_store, evolution_config)

        reflection_json = json.dumps({
            "failure_point": "Iteration 1: tool execution",
            "root_cause": "Tool name was misspelled",
            "strategy": "Validate tool names against registry before calling",
        })
        mock_llm_adapter.chat = AsyncMock(return_value=LLMResponse(content=reflection_json))

        result = AgentResult(
            answer="Error: tool not found",
            iterations=1,
            tool_calls=[{"tool": "misspelled_tool"}],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "t1", "action_type": "action", "action_content": "...", "observation": "Error: tool not found"},
            ],
        )

        reflection = await engine.reflect(result, original_query="Call the misspelled tool")
        assert reflection is not None
        assert reflection["failure_point"] == "Iteration 1: tool execution"
        assert reflection["root_cause"] == "Tool name was misspelled"
        assert reflection["strategy"] == "Validate tool names against registry before calling"
        assert reflection["episode_id"] > 0

        # Verify reflection was persisted
        refs = await tmp_episodic_store.get_reflections("misspelled", top_k=5)
        assert len(refs) == 1
        assert refs[0].root_cause == "Tool name was misspelled"

    @pytest.mark.asyncio
    async def test_reflect_handles_markdown_fences(
        self, mock_llm_adapter, tmp_episodic_store, evolution_config
    ):
        engine = ReflectionEngine(mock_llm_adapter, tmp_episodic_store, evolution_config)

        content = (
            "```json\n"
            + json.dumps({
                "failure_point": "Iteration 2",
                "root_cause": "Timeout",
                "strategy": "Increase timeout",
            })
            + "\n```"
        )
        mock_llm_adapter.chat = AsyncMock(return_value=LLMResponse(content=content))

        result = AgentResult(
            answer="Error: timeout",
            iterations=2,
            tool_calls=[],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "t1", "action_type": "action", "action_content": "...", "observation": "Error: timeout"},
            ],
        )

        reflection = await engine.reflect(result, original_query="Slow operation")
        assert reflection is not None
        assert reflection["failure_point"] == "Iteration 2"

    @pytest.mark.asyncio
    async def test_reflect_returns_none_on_invalid_json(
        self, mock_llm_adapter, tmp_episodic_store, evolution_config
    ):
        engine = ReflectionEngine(mock_llm_adapter, tmp_episodic_store, evolution_config)

        mock_llm_adapter.chat = AsyncMock(return_value=LLMResponse(content="not valid json"))

        result = AgentResult(
            answer="Error: something",
            iterations=1,
            tool_calls=[],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "t1", "action_type": "action", "action_content": "...", "observation": "Error: something"},
            ],
        )

        reflection = await engine.reflect(result, original_query="Bad task")
        assert reflection is None

        # Episode should still be saved even if reflection parsing fails
        episodes = await tmp_episodic_store.search("Bad task", top_k=5)
        assert len(episodes) == 1
        assert episodes[0].success is False


# ---- Integration Tests ----

class TestIntegration:
    @pytest.mark.asyncio
    async def test_failed_agent_trace_produces_reflection_record(
        self, mock_llm_adapter, tmp_episodic_store, evolution_config
    ):
        """End-to-end: a failed agent result should produce a reflection record in the store."""
        engine = ReflectionEngine(mock_llm_adapter, tmp_episodic_store, evolution_config)

        reflection_json = json.dumps({
            "failure_point": "Iteration 1: web_search",
            "root_cause": "Network unreachable",
            "strategy": "Add offline fallback cache",
        })
        mock_llm_adapter.chat = AsyncMock(return_value=LLMResponse(content=reflection_json))

        failed_result = AgentResult(
            answer="Error: network unreachable",
            iterations=1,
            tool_calls=[{"tool": "web_search", "arguments": {"query": "test"}}],
            trace=[
                {
                    "iteration": 1,
                    "raw_response": 'Thought: search\nAction: ```json\n{"tool": "web_search", "arguments": {"query": "test"}}\n```',
                    "thought": "search",
                    "action_type": "action",
                    "action_content": '{"tool": "web_search", "arguments": {"query": "test"}}',
                    "observation": "Error: network unreachable",
                },
            ],
        )

        assert await engine.should_reflect(failed_result) is True

        reflection = await engine.reflect(failed_result, original_query="Search the web for test")
        assert reflection is not None
        assert reflection["episode_id"] > 0

        # Verify the reflection is retrievable
        refs = await tmp_episodic_store.get_reflections("network", top_k=5)
        assert len(refs) >= 1
        assert any(r.root_cause == "Network unreachable" for r in refs)

    @pytest.mark.asyncio
    async def test_successful_complex_task_produces_skill_record(
        self, mock_llm_adapter, tmp_skill_memory, evolution_config
    ):
        """End-to-end: a successful complex task should produce a skill record."""
        extractor = SkillExtractor(mock_llm_adapter, tmp_skill_memory, evolution_config)

        mock_llm_adapter.judge = AsyncMock(return_value={"score": 9.0, "reasoning": "Very complex"})

        skill_md = (
            "## Description\n"
            "Multi-step web research and summarization.\n\n"
            "## Trigger Conditions\n"
            "User asks for research.\n\n"
            "## Standard Procedure\n"
            "1. Search web\n2. Read files\n3. Summarize\n\n"
            "## Required Tools\n"
            "- web_search\n- file_read\n\n"
            "## Example Input/Output\n"
            "Input: Research AI\nOutput: AI is ..."
        )
        mock_llm_adapter.chat = AsyncMock(return_value=LLMResponse(content=skill_md))

        success_result = AgentResult(
            answer="Research complete: AI is advancing rapidly.",
            iterations=3,
            tool_calls=[
                {"tool": "web_search", "arguments": {"query": "AI trends"}},
                {"tool": "file_read", "arguments": {"path": "notes.md"}},
            ],
            trace=[
                {"iteration": 1, "raw_response": "...", "thought": "search", "action_type": "action", "action_content": "...", "observation": "Observation: results"},
                {"iteration": 2, "raw_response": "...", "thought": "read", "action_type": "action", "action_content": "...", "observation": "Observation: file content"},
                {"iteration": 3, "raw_response": "...", "thought": "summarize", "action_type": "finish", "action_content": "Research complete: AI is advancing rapidly."},
            ],
        )

        assert await extractor.should_extract(success_result) is True

        record = await extractor.extract(success_result, original_query="Research AI trends and summarize")
        assert record is not None
        assert "web_search" in record.content
        assert "file_read" in record.content
        assert isinstance(record, SkillCandidate)

        # Legacy Markdown extraction stays isolated until evidence-backed
        # promotion; it must not appear as an active skill.
        skills = tmp_skill_memory.list_skills()
        assert all(s.name != record.name for s in skills)
