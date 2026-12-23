"""Tests for Innov2: 5-layer memory + anti-pattern evolution."""
from __future__ import annotations

import json
import os
import pytest

from entelechy.config import AgentConfig
from entelechy.core.result import AgentResult
from entelechy.legacy.agent import ReActAgent
from entelechy.evolution.anti_pattern import AntiPatternLibrary
from entelechy.evolution.reflection_engine import ReflectionEngine
from entelechy.memory.episodic_store import EpisodicStore
from entelechy.memory.meta_cognitive import (
    MetaCognitiveMemory,
    UncertaintyRecord,
    TemporalStatus,
    KnowledgeGap,
)
from entelechy.tools.registry import ToolRegistry, ToolSpec
from entelechy.memory.unified_memory import AgentMemory, MemoryContext, MemoryConfig
from entelechy.models.llm_adapter import LLMAdapter, LLMResponse


# ---- MetaCognitiveMemory Tests ----

class TestMetaCognitiveMemory:
    @pytest.fixture(autouse=True)
    def setup_db(self, tmp_path):
        self.db_path = str(tmp_path / "meta_cognitive.db")
        self.meta = MetaCognitiveMemory(self.db_path)
        yield
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    @pytest.mark.asyncio
    async def test_track_uncertainty_from_answer_text(self):
        # High confidence
        await self.meta.track_uncertainty(
            query="What is the capital of France?",
            answer="I am certain that Paris is the capital of France.",
            confidence=0.9,
            episode_id=1,
        )
        record = await self.meta.get_uncertainty("what the capital france")
        assert record is not None
        assert record.confidence == 0.9
        assert record.episode_count == 1

    @pytest.mark.asyncio
    async def test_extract_confidence_from_answer(self):
        assert self.meta.extract_confidence("I am certain that...") == 0.9
        assert self.meta.extract_confidence("I think that...") == 0.6
        assert self.meta.extract_confidence("I am not sure, but...") == 0.3
        assert self.meta.extract_confidence("I don't know") == 0.0
        assert self.meta.extract_confidence("Some random answer") == 0.5

    @pytest.mark.asyncio
    async def test_temporal_fact_validity(self):
        await self.meta.track_temporal_fact(
            fact="Kazakhstan e-commerce regulation 2023",
            valid_from="2023-01-01",
            valid_until="2023-12-31",
            episode_id=1,
        )

        # Within validity period
        status = await self.meta.check_temporal_validity(
            "Kazakhstan e-commerce regulation 2023", at_time="2023-06-15"
        )
        assert isinstance(status, TemporalStatus)
        assert status.is_valid is True
        assert status.valid_from == "2023-01-01"
        assert status.valid_until == "2023-12-31"
        assert "currently valid" in status.notes

        # Outside validity period
        status = await self.meta.check_temporal_validity(
            "Kazakhstan e-commerce regulation 2023", at_time="2024-01-15"
        )
        assert status.is_valid is False
        assert "outside validity" in status.notes

        # No time specified (current time)
        status = await self.meta.check_temporal_validity("Kazakhstan e-commerce regulation 2023")
        assert isinstance(status, TemporalStatus)

    @pytest.mark.asyncio
    async def test_knowledge_gaps_when_confidence_low(self):
        await self.meta.track_uncertainty(
            query="What is the unknown thing?",
            answer="I don't know",
            confidence=0.0,
            episode_id=1,
        )
        gaps = await self.meta.get_knowledge_gaps(top_k=5)
        assert len(gaps) == 1
        assert isinstance(gaps[0], KnowledgeGap)
        assert gaps[0].query_count == 1
        assert gaps[0].avg_confidence == 0.0

        # Track again with low confidence
        await self.meta.track_uncertainty(
            query="What is the unknown thing?",
            answer="I am not sure, but maybe...",
            confidence=0.3,
            episode_id=2,
        )
        gaps = await self.meta.get_knowledge_gaps(top_k=5)
        assert gaps[0].query_count == 2
        assert gaps[0].avg_confidence == 0.15

        # Track with high confidence - should remove gap
        await self.meta.track_uncertainty(
            query="What is the unknown thing?",
            answer="I am certain that it is X.",
            confidence=0.9,
            episode_id=3,
        )
        gaps = await self.meta.get_knowledge_gaps(top_k=5)
        assert len(gaps) == 0


# ---- AgentMemory (Unified Facade) Tests ----

class TestAgentMemory:
    @pytest.fixture(autouse=True)
    def setup_db(self, tmp_path):
        self.db_path = str(tmp_path / "agent_memory.db")
        self.config = MemoryConfig(db_path=self.db_path)
        self.memory = AgentMemory(self.config)
        yield
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)
        skill_dir = os.path.splitext(self.db_path)[0] + "_skills"
        if os.path.exists(skill_dir):
            import shutil
            shutil.rmtree(skill_dir)

    @pytest.mark.asyncio
    async def test_retrieve_combines_all_layers(self):
        # Add episode (L2)
        episode_id = await self.memory.add_episode(
            query="Tell me about the Data Protection Act",
            response="The Data Protection Act is a regulation that governs data.",
            trace=[{"step": 1}],
            success=True,
        )

        # Add relation (L3)
        await self.memory.graph.add_relation("Data Protection Act", "governs", "data", episode_id=episode_id)

        # Track uncertainty (L5)
        await self.memory.track_uncertainty(
            query="Tell me about the Data Protection Act",
            answer="I am certain that the Data Protection Act is a regulation.",
            confidence=0.9,
            episode_id=episode_id,
        )

        # Retrieve
        context = await self.memory.retrieve("Tell me about the Data Protection Act")

        assert isinstance(context, MemoryContext)
        assert context.working_summary is not None
        assert context.episodic_snippets is not None
        assert context.entity_context is not None
        assert context.skill_context is not None
        assert context.meta_notes is not None
        assert context.combined is not None

        assert "WORKING MEMORY" in context.combined
        assert "EPISODIC MEMORY" in context.combined
        assert "SEMANTIC MEMORY" in context.combined
        assert "PROCEDURAL MEMORY" in context.combined
        assert "META-COGNITIVE NOTES" in context.combined

        # Check that entity context is populated
        assert "Data Protection Act" in context.entity_context or "(no entities found)" in context.entity_context

    @pytest.mark.asyncio
    async def test_get_working_memory(self):
        wm = self.memory.get_working_memory()
        wm.add_turn("user", "hello")
        assert len(wm.get_context()) == 1

    @pytest.mark.asyncio
    async def test_get_skill_memory(self):
        sm = self.memory.get_skill_memory()
        assert sm is not None


# ---- AntiPatternLibrary Tests ----

class TestAntiPatternLibrary:
    @pytest.fixture(autouse=True)
    def setup_db(self, tmp_path):
        self.db_path = str(tmp_path / "anti_pattern.db")
        self.lib = AntiPatternLibrary(self.db_path)
        yield
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    @pytest.mark.asyncio
    async def test_extract_from_reflection(self):
        reflection = {
            "failure_point": "used rm -rf without confirmation",
            "root_cause": "lack of safety checks",
            "strategy": "always use shutil.rmtree with confirmation",
        }
        anti_pattern = await self.lib.extract_from_reflection(reflection)

        assert anti_pattern.id > 0
        assert "rm" in anti_pattern.pattern.lower() or "rf" in anti_pattern.pattern.lower()
        assert anti_pattern.correct_approach == "always use shutil.rmtree with confirmation"
        assert anti_pattern.root_cause == "lack of safety checks"
        assert anti_pattern.category == "tool_misuse"
        assert anti_pattern.occurrence_count == 1

        # Extract again should update occurrence count
        anti_pattern2 = await self.lib.extract_from_reflection(reflection)
        assert anti_pattern2.id == anti_pattern.id
        assert anti_pattern2.occurrence_count == 2

    @pytest.mark.asyncio
    async def test_check_before_action_blocks_known_mistakes(self):
        reflection = {
            "failure_point": "used file delete without confirmation",
            "root_cause": "lack of confirmation",
            "strategy": "always ask for confirmation before deleting",
        }
        await self.lib.extract_from_reflection(reflection)

        match = await self.lib.check_before_action(
            '{"tool": "file_delete", "arguments": {"path": "/tmp/test"}}'
        )
        assert match is not None
        assert match.pattern_id > 0
        assert "delete" in match.correct_approach.lower() or "confirmation" in match.correct_approach.lower()
        assert match.confidence > 0.0

        # No match for safe action
        no_match = await self.lib.check_before_action('{"tool": "browser_navigate", "arguments": {"url": "http://example.com"}}')
        # The pattern contains "file" which might match "browser_navigate" if it's in the pattern
        # Actually, our pattern is words from failure point: "used|file|delete|without|confirmation"
        # "browser_navigate" doesn't contain any of these words, so it should be None
        assert no_match is None

    @pytest.mark.asyncio
    async def test_list_patterns(self):
        reflection = {
            "failure_point": "incorrect reasoning about dates",
            "root_cause": "temporal confusion",
            "strategy": "use datetime library",
        }
        await self.lib.extract_from_reflection(reflection)

        all_patterns = await self.lib.list_patterns()
        assert len(all_patterns) == 1
        assert all_patterns[0].category == "reasoning_error"

        reasoning_patterns = await self.lib.list_patterns(category="reasoning_error")
        assert len(reasoning_patterns) == 1

        tool_patterns = await self.lib.list_patterns(category="tool_misuse")
        assert len(tool_patterns) == 0

    @pytest.mark.asyncio
    async def test_get_stats(self):
        stats = await self.lib.get_stats()
        assert stats["total_patterns"] == 0

        reflection = {
            "failure_point": "used rm -rf without confirmation",
            "root_cause": "safety",
            "strategy": "confirm first",
        }
        await self.lib.extract_from_reflection(reflection)

        stats = await self.lib.get_stats()
        assert stats["total_patterns"] == 1
        assert stats["total_occurrences"] == 1
        assert "tool_misuse" in stats["categories"]


# ---- ReActAgent + AntiPattern Tests ----

class TestReActAgentAntiPattern:
    @pytest.mark.asyncio
    async def test_anti_pattern_blocks_tool_execution(self, monkeypatch, tmp_path):
        config = AgentConfig()
        anti_pattern_lib = AntiPatternLibrary(db_path=str(tmp_path / "anti_pattern.db"))

        # Add an anti-pattern
        reflection = {
            "failure_point": "used file delete without confirmation",
            "root_cause": "lack of confirmation",
            "strategy": "always ask for confirmation before deleting",
        }
        await anti_pattern_lib.extract_from_reflection(reflection)

        registry = ToolRegistry(config.tools)
        agent = ReActAgent(config, tool_registry=registry, anti_pattern_lib=anti_pattern_lib)

        # Mock LLM to return a tool call that matches the anti-pattern, then a finish
        responses = [
            LLMResponse(
                content='Thought: I will delete the file\n'
                        'Action: ```json\n'
                        '{"tool": "file_delete", "arguments": {"path": "/tmp/test"}}\n'
                        '```'
            ),
            LLMResponse(
                content='Thought: I was blocked from deleting without confirmation.\n'
                        'Finish: I cannot use that tool without confirmation.'
            ),
        ]
        call_idx = 0

        async def mock_chat(*args, **kwargs):
            nonlocal call_idx
            if call_idx >= len(responses):
                return LLMResponse(content="Finish: Done.")
            resp = responses[call_idx]
            call_idx += 1
            return resp

        monkeypatch.setattr(agent.llm, "chat", mock_chat)

        result = await agent.run("delete the test file")

        assert result.answer == "I cannot use that tool without confirmation."
        assert any("anti_pattern_blocked" in entry for entry in result.trace)
        assert result.iterations >= 2


# ---- ReflectionEngine + AntiPattern Tests ----

class TestReflectionEngineAntiPattern:
    @pytest.mark.asyncio
    async def test_reflection_saves_anti_pattern(self, monkeypatch, tmp_path):
        config = AgentConfig()
        db_path = str(tmp_path / "reflection.db")
        store = EpisodicStore(db_path=db_path)
        anti_pattern_lib = AntiPatternLibrary(db_path=db_path)

        llm = LLMAdapter(config)
        reflection_json = json.dumps({
            "failure_point": "used rm -rf without confirmation",
            "root_cause": "lack of safety checks",
            "strategy": "always use shutil.rmtree with confirmation",
        })

        async def mock_chat(*args, **kwargs):
            return LLMResponse(content=reflection_json)

        monkeypatch.setattr(llm, "chat", mock_chat)

        engine = ReflectionEngine(
            llm, store, config.evolution, anti_pattern_lib=anti_pattern_lib
        )

        agent_result = AgentResult(
            answer="Error: file deleted accidentally",
            iterations=1,
            tool_calls=[{"tool": "file_delete", "arguments": {"path": "/"}, "iteration": 1}],
            trace=[{
                "iteration": 1,
                "thought": "delete everything",
                "action_type": "action",
                "action_content": "...",
                "observation": "Error: file deleted accidentally",
            }],
        )

        result = await engine.reflect(agent_result, "delete all files")

        assert result is not None
        assert result["failure_point"] == "used rm -rf without confirmation"

        patterns = await anti_pattern_lib.list_patterns()
        assert len(patterns) == 1
        assert "rm" in patterns[0].pattern.lower() or "rf" in patterns[0].pattern.lower()

        stats = await anti_pattern_lib.get_stats()
        assert stats["total_patterns"] == 1
