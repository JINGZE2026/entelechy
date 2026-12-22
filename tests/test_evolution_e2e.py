"""P0-C: End-to-end integration test for the self-evolution pipeline.

Tests the full loop: Agent task → result → AutoEvolutionEngine.process_result()
→ skill extraction / reflection / anti-pattern → registry update.

All external calls (LLM, DB) are mocked so the test runs without config.
"""
from __future__ import annotations

import asyncio
import os
import sys
import tempfile
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _make_config():
    """Create a minimal AgentConfig for testing."""
    from entelechy.config import AgentConfig, LLMConfig, MemoryConfig, EvolutionConfig
    tmp = tempfile.mkdtemp()
    return AgentConfig(
        llm=LLMConfig(api_key="test-key", provider="openai", model="gpt-4o-mini"),
        memory=MemoryConfig(db_path=os.path.join(tmp, "test.db")),
        evolution=EvolutionConfig(
            skill_dir=os.path.join(tmp, "skills"),
            optimize_min_calls=3,
            optimize_success_threshold=0.6,
        ),
    )


def _make_result(answer="Test answer", iterations=3, trace=None, skill_name=None):
    """Create a minimal AgentResult."""
    from entelechy.core.result import AgentResult
    return AgentResult(
        answer=answer,
        iterations=iterations,
        tool_calls=[{"tool": "test_tool", "args": {}}],
        trace=trace or [{"thought": "test", "action": "test_tool()", "observation": "ok"}],
        skill_name=skill_name,
    )


# ---------------------------------------------------------------------------
# Test: AutoEvolutionEngine.process_result — success path
# ---------------------------------------------------------------------------

class TestAutoEvolutionSuccessPath:
    """Test the evolution pipeline when the task succeeds."""

    @pytest.mark.asyncio
    async def test_episode_saved_on_success(self):
        """Episode should be saved for both success and failure results."""
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.memory.skill_memory import SkillMemory
        from entelechy.memory.episodic_store import EpisodicStore
        from entelechy.config import EvolutionConfig

        config = _make_config()
        skill_mem = SkillMemory(skill_dir=config.evolution.skill_dir)
        store = EpisodicStore(db_path=config.memory.db_path)

        mock_llm = MagicMock()
        mock_llm.chat = AsyncMock(return_value=MagicMock(content="Root Cause: test\nStrategy: retry"))

        engine = AutoEvolutionEngine(mock_llm, skill_mem, store, config.evolution)
        result = _make_result(answer="Success result", iterations=2)

        report = await engine.process_result("test query", result)
        assert report.episode_saved is True
        assert not report.reflection_added  # No errors, no reflection

    @pytest.mark.asyncio
    async def test_skill_extraction_on_complex_success(self):
        """Complex successful tasks should trigger skill extraction."""
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.evolution.skill_extractor import SkillExtractor
        from entelechy.memory.skill_memory import SkillMemory
        from entelechy.memory.episodic_store import EpisodicStore

        config = _make_config()
        skill_mem = SkillMemory(skill_dir=config.evolution.skill_dir)
        store = EpisodicStore(db_path=config.memory.db_path)

        mock_llm = MagicMock()
        mock_llm.chat = AsyncMock(return_value=MagicMock(content="Root Cause: test\nStrategy: retry"))

        engine = AutoEvolutionEngine(mock_llm, skill_mem, store, config.evolution)
        result = _make_result(answer="Complex task done", iterations=5)

        with patch.object(engine.extractor, 'should_extract', new_callable=AsyncMock, return_value=True):
            with patch.object(engine.extractor, 'extract', new_callable=AsyncMock) as mock_extract:
                mock_skill = MagicMock()
                mock_skill.name = "extracted_skill"
                mock_skill.content = "skill content"
                mock_extract.return_value = mock_skill

                report = await engine.process_result("complex query", result)
                assert report.skill_extracted is True
                assert report.skill_name == "extracted_skill"

    @pytest.mark.asyncio
    async def test_extraction_does_not_register_unverified_skill(self):
        """Extraction alone must not bypass the promotion gate."""
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.memory.skill_memory import SkillMemory
        from entelechy.memory.episodic_store import EpisodicStore

        config = _make_config()
        skill_mem = SkillMemory(skill_dir=config.evolution.skill_dir)
        store = EpisodicStore(db_path=config.memory.db_path)

        mock_llm = MagicMock()
        mock_llm.chat = AsyncMock(return_value=MagicMock(content="Root Cause: test\nStrategy: retry"))

        registered_skills = []

        def on_register(name, content):
            registered_skills.append((name, content))
            return True

        engine = AutoEvolutionEngine(
            mock_llm, skill_mem, store, config.evolution,
            on_skill_register=on_register,
        )
        result = _make_result(answer="Done", iterations=3)

        with patch.object(engine.extractor, 'should_extract', new_callable=AsyncMock, return_value=True):
            with patch.object(engine.extractor, 'extract', new_callable=AsyncMock) as mock_extract:
                mock_skill = MagicMock()
                mock_skill.name = "auto_skill_1"
                mock_skill.content = "def auto_skill_1(): pass"
                mock_extract.return_value = mock_skill

                report = await engine.process_result("test", result)
                assert report.skill_registered is False
                assert registered_skills == []


# ---------------------------------------------------------------------------
# Test: AutoEvolutionEngine.process_result — failure path
# ---------------------------------------------------------------------------

class TestAutoEvolutionFailurePath:
    """Test the evolution pipeline when the task fails."""

    @pytest.mark.asyncio
    async def test_reflection_on_error_result(self):
        """Failed tasks should trigger reflection."""
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.memory.skill_memory import SkillMemory
        from entelechy.memory.episodic_store import EpisodicStore

        config = _make_config()
        skill_mem = SkillMemory(skill_dir=config.evolution.skill_dir)
        store = EpisodicStore(db_path=config.memory.db_path)

        mock_llm = MagicMock()
        mock_llm.chat = AsyncMock(return_value=MagicMock(
            content="Root Cause: missing parameter\nStrategy: validate input before calling"
        ))

        engine = AutoEvolutionEngine(mock_llm, skill_mem, store, config.evolution)
        result = _make_result(
            answer="Error: API call failed due to missing parameter",
            iterations=2,
            trace=[{"thought": "call API", "action": "api_call()", "observation": "Error: missing parameter"}],
        )

        report = await engine.process_result("failing task", result)
        assert report.episode_saved is True
        assert report.reflection_added is True

    @pytest.mark.asyncio
    async def test_anti_pattern_from_reflection(self):
        """Reflections should feed into anti-pattern library when available."""
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.memory.skill_memory import SkillMemory
        from entelechy.memory.episodic_store import EpisodicStore

        config = _make_config()
        skill_mem = SkillMemory(skill_dir=config.evolution.skill_dir)
        store = EpisodicStore(db_path=config.memory.db_path)

        mock_llm = MagicMock()
        mock_llm.chat = AsyncMock(return_value=MagicMock(
            content="Root Cause: timeout\nStrategy: add retry logic"
        ))

        mock_anti_pattern = MagicMock()
        mock_anti_pattern.extract_from_reflection = AsyncMock()

        engine = AutoEvolutionEngine(
            mock_llm, skill_mem, store, config.evolution,
            anti_pattern_lib=mock_anti_pattern,
        )
        result = _make_result(
            answer="Error: connection timeout",
            iterations=1,
        )

        report = await engine.process_result("timeout task", result)
        assert report.reflection_added is True
        assert report.anti_pattern_extracted is True
        mock_anti_pattern.extract_from_reflection.assert_called_once()


# ---------------------------------------------------------------------------
# Test: AutoEvolutionEngine.run_optimization
# ---------------------------------------------------------------------------

class TestAutoEvolutionOptimization:
    """Test the periodic skill optimization cycle."""

    @pytest.mark.asyncio
    async def test_optimization_with_skill_optimizer(self):
        """SkillOptimizer should be invoked for eligible skills."""
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.memory.skill_memory import SkillMemory
        from entelechy.memory.episodic_store import EpisodicStore

        config = _make_config()
        skill_mem = SkillMemory(skill_dir=config.evolution.skill_dir)
        store = EpisodicStore(db_path=config.memory.db_path)

        mock_llm = MagicMock()
        mock_optimizer = MagicMock()
        mock_optimizer.should_optimize = AsyncMock(return_value=True)
        mock_optimizer.optimize = AsyncMock(return_value=MagicMock(spec=['name', 'content'], name="optimized_skill", content="improved"))
        # Fix: set name as a real string attribute, not MagicMock proxy
        opt_result = MagicMock()
        opt_result.name = "optimized_skill"
        opt_result.content = "improved"
        mock_optimizer.optimize = AsyncMock(return_value=opt_result)

        registered = []
        engine = AutoEvolutionEngine(
            mock_llm, skill_mem, store, config.evolution,
            skill_optimizer=mock_optimizer,
            on_skill_register=lambda n, c: registered.append(n) or True,
        )

        with patch.object(engine, '_find_optimization_candidates', return_value=["skill_a"]):
            optimized = await engine.run_optimization()
            assert "skill_a" in optimized  # original name returned in optimized list
            assert "optimized_skill" in registered  # new skill name registered via callback

    @pytest.mark.asyncio
    async def test_optimization_skipped_when_no_optimizer(self):
        """Without SkillOptimizer, run_optimization should return empty."""
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.memory.skill_memory import SkillMemory
        from entelechy.memory.episodic_store import EpisodicStore

        config = _make_config()
        skill_mem = SkillMemory(skill_dir=config.evolution.skill_dir)
        store = EpisodicStore(db_path=config.memory.db_path)

        mock_llm = MagicMock()
        engine = AutoEvolutionEngine(mock_llm, skill_mem, store, config.evolution)

        optimized = await engine.run_optimization()
        assert optimized == []


# ---------------------------------------------------------------------------
# Test: Evolution report formatting
# ---------------------------------------------------------------------------

class TestEvolutionReportFormat:
    """Test AutoEvolutionReport.summary() output."""

    def test_report_summary_with_actions(self):
        """Report with multiple actions should list them all."""
        from entelechy.evolution.auto_evolve import AutoEvolutionReport

        report = AutoEvolutionReport(
            episode_saved=True,
            skill_extracted=True,
            skill_name="data_analysis_v2",
            skill_registered=True,
        )
        summary = report.summary()
        assert "episode saved" in summary
        assert "data_analysis_v2" in summary
        assert "skill registered" in summary

    def test_report_summary_empty(self):
        """Report with no actions should say so."""
        from entelechy.evolution.auto_evolve import AutoEvolutionReport

        empty_report = AutoEvolutionReport()
        assert empty_report.summary() == "no evolution actions"

    def test_report_summary_reflection(self):
        """Report with reflection should mention it."""
        from entelechy.evolution.auto_evolve import AutoEvolutionReport

        report = AutoEvolutionReport(
            episode_saved=True,
            reflection_added=True,
            anti_pattern_extracted=True,
        )
        summary = report.summary()
        assert "reflection added" in summary
        assert "anti-pattern extracted" in summary

    def test_report_summary_optimization(self):
        """Report with optimization should list optimized skills."""
        from entelechy.evolution.auto_evolve import AutoEvolutionReport

        report = AutoEvolutionReport(
            optimization_run=True,
            optimized_skills=["skill_a", "skill_b"],
            optimization_candidates=["skill_c"],
        )
        summary = report.summary()
        assert "optimized" in summary
        assert "skill_a" in summary
