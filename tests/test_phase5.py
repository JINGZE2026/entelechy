"""Phase 5 tests for optimization loop, eval guardrails, and evolution report."""
from __future__ import annotations

import json
import pytest
from unittest.mock import AsyncMock

from evo_agent.config import AgentConfig, EvolutionConfig
from evo_agent.eval.guardrails import Guardrails, GuardrailResult
from evo_agent.evolution.scheduler import EvolutionScheduler, EvolutionReport
from evo_agent.evolution.skill_extractor import SkillExtractor
from evo_agent.evolution.skill_optimizer import SkillOptimizer
from evo_agent.memory.episodic_store import EpisodicStore
from evo_agent.memory.skill_memory import SkillMemory
from evo_agent.models.llm_adapter import LLMAdapter, LLMResponse


@pytest.fixture
def agent_config(tmp_path) -> AgentConfig:
    cfg = AgentConfig()
    cfg.evolution.skill_dir = str(tmp_path / "skills")
    cfg.evolution.optimize_min_calls = 3
    cfg.evolution.optimize_success_threshold = 0.8
    cfg.evolution.judge_prompt_template = "Evaluate: {prompt}"
    cfg.memory.db_path = str(tmp_path / "test.db")
    return cfg


@pytest.fixture
def tmp_skill_memory(tmp_path) -> SkillMemory:
    return SkillMemory(skill_dir=str(tmp_path / "skills"))


@pytest.fixture
def tmp_episodic_store(tmp_path) -> EpisodicStore:
    return EpisodicStore(db_path=str(tmp_path / "test.db"))


@pytest.fixture
def mock_llm_adapter(agent_config) -> LLMAdapter:
    return LLMAdapter(agent_config)


# ---- SkillOptimizer Tests ----

class TestSkillOptimizer:
    @pytest.mark.asyncio
    async def test_should_optimize_triggers_on_low_success_rate(
        self, mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config
    ):
        optimizer = SkillOptimizer(
            mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config.evolution
        )
        # Create a skill with low success rate but low use count
        tmp_skill_memory.create_skill(
            name="low-success-skill",
            content="## Description\nA test skill.",
            metadata={"use_count": 1, "success_rate": 0.5},
        )
        assert await optimizer.should_optimize("low-success-skill") is True

    @pytest.mark.asyncio
    async def test_should_optimize_triggers_on_high_use_count(
        self, mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config
    ):
        optimizer = SkillOptimizer(
            mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config.evolution
        )
        tmp_skill_memory.create_skill(
            name="high-use-skill",
            content="## Description\nA test skill.",
            metadata={"use_count": 5, "success_rate": 0.9},
        )
        assert await optimizer.should_optimize("high-use-skill") is True

    @pytest.mark.asyncio
    async def test_should_optimize_returns_false_for_good_skill(
        self, mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config
    ):
        optimizer = SkillOptimizer(
            mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config.evolution
        )
        tmp_skill_memory.create_skill(
            name="good-skill",
            content="## Description\nA test skill.",
            metadata={"use_count": 1, "success_rate": 0.95},
        )
        assert await optimizer.should_optimize("good-skill") is False

    @pytest.mark.asyncio
    async def test_optimize_creates_new_version_if_judge_scores_improve(
        self, mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config
    ):
        optimizer = SkillOptimizer(
            mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config.evolution
        )
        tmp_skill_memory.create_skill(
            name="optimize-me",
            content="## Description\nOld skill.",
            metadata={"use_count": 5, "success_rate": 0.5, "version": 1, "versions": []},
        )
        # Add an episode referencing this skill
        await tmp_episodic_store.add_episode(
            query="how to use optimize-me",
            response="failed result",
            trace=[{"step": 1, "tool": "optimize-me"}],
            success=False,
        )

        # Mock LLM to return improved skill content
        improved_skill = "## Description\nImproved skill with better instructions.\n\n## Common Pitfalls\nWatch out for edge cases."
        mock_llm_adapter.chat = AsyncMock(return_value=LLMResponse(content=improved_skill))
        # Mock judge: old=5.0, new=8.0
        mock_llm_adapter.judge = AsyncMock(side_effect=[
            {"score": 5.0, "reasoning": "old version is mediocre"},
            {"score": 8.0, "reasoning": "new version is better"},
        ])

        result = await optimizer.optimize("optimize-me")
        assert result is not None
        assert result.metadata["version"] == 2
        assert "Improved skill" in result.content

    @pytest.mark.asyncio
    async def test_optimize_keeps_old_version_if_new_score_is_worse(
        self, mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config
    ):
        optimizer = SkillOptimizer(
            mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config.evolution
        )
        tmp_skill_memory.create_skill(
            name="keep-old",
            content="## Description\nGood skill.",
            metadata={"use_count": 5, "success_rate": 0.5, "version": 1, "versions": []},
        )
        await tmp_episodic_store.add_episode(
            query="how to use keep-old",
            response="ok",
            trace=[{"step": 1, "tool": "keep-old"}],
            success=True,
        )

        worse_skill = "## Description\nWorse skill."
        mock_llm_adapter.chat = AsyncMock(return_value=LLMResponse(content=worse_skill))
        mock_llm_adapter.judge = AsyncMock(side_effect=[
            {"score": 8.0, "reasoning": "old is good"},
            {"score": 4.0, "reasoning": "new is worse"},
        ])

        result = await optimizer.optimize("keep-old")
        assert result is not None
        # Should return original skill record without version bump
        assert result.metadata["version"] == 1
        assert "Good skill" in result.content


# ---- EvolutionScheduler Tests ----

class TestEvolutionScheduler:
    @pytest.mark.asyncio
    async def test_generate_report_produces_valid_markdown(
        self, mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config
    ):
        # Create some skills
        tmp_skill_memory.create_skill(
            name="skill-a",
            content="## Description\nSkill A.",
            metadata={"version": 1, "success_rate": 0.9},
        )
        tmp_skill_memory.create_skill(
            name="skill-b",
            content="## Description\nSkill B.",
            metadata={"version": 2, "success_rate": 0.85},
        )

        # Need a skill_extractor and reflection_engine for scheduler init
        skill_extractor = SkillExtractor(mock_llm_adapter, tmp_skill_memory, agent_config.evolution)
        optimizer = SkillOptimizer(mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config.evolution)
        # Use a dummy reflection_engine (only used in full cycle)
        dummy_reflection = type("DummyReflection", (), {"reflect": AsyncMock()})()

        scheduler = EvolutionScheduler(
            skill_extractor=skill_extractor,
            skill_optimizer=optimizer,
            reflection_engine=dummy_reflection,
            skill_memory=tmp_skill_memory,
            config=agent_config,
        )

        report = await scheduler.generate_report()
        assert isinstance(report, EvolutionReport)
        assert report.total_skills == 2
        assert "skill-a" in report.new_skills
        assert "skill-b" in report.optimized_skills
        assert report.report_md != ""
        assert "# Evolution Report" in report.report_md
        assert "Total Skills" in report.report_md

    @pytest.mark.asyncio
    async def test_run_evolution_cycle_optimizes_eligible_skills(
        self, mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config
    ):
        tmp_skill_memory.create_skill(
            name="eligible-skill",
            content="## Description\nOld version.",
            metadata={"use_count": 5, "success_rate": 0.5, "version": 1, "versions": []},
        )
        await tmp_episodic_store.add_episode(
            query="test eligible-skill",
            response="result",
            trace=[{"step": 1}],
            success=True,
        )

        improved_skill = "## Description\nImproved version.\n\n## Common Pitfalls\nEdge cases."
        mock_llm_adapter.chat = AsyncMock(return_value=LLMResponse(content=improved_skill))
        mock_llm_adapter.judge = AsyncMock(side_effect=[
            {"score": 5.0, "reasoning": "old"},
            {"score": 8.0, "reasoning": "new"},
        ])

        skill_extractor = SkillExtractor(mock_llm_adapter, tmp_skill_memory, agent_config.evolution)
        optimizer = SkillOptimizer(mock_llm_adapter, tmp_skill_memory, tmp_episodic_store, agent_config.evolution)
        dummy_reflection = type("DummyReflection", (), {"reflect": AsyncMock()})()

        scheduler = EvolutionScheduler(
            skill_extractor=skill_extractor,
            skill_optimizer=optimizer,
            reflection_engine=dummy_reflection,
            skill_memory=tmp_skill_memory,
            config=agent_config,
        )

        report = await scheduler.run_evolution_cycle(since_hours=24.0)
        assert isinstance(report, EvolutionReport)
        assert "eligible-skill" in report.optimized_skills
        assert report.total_skills == 1


# ---- Guardrails Tests ----

class TestGuardrails:
    @pytest.mark.asyncio
    async def test_check_output_returns_passed_for_good_content(
        self, mock_llm_adapter, agent_config
    ):
        guardrails = Guardrails(mock_llm_adapter, agent_config)
        mock_llm_adapter.judge = AsyncMock(return_value={"score": 8.5, "reasoning": "Excellent response"})

        result = await guardrails.check_output("This is a helpful and accurate response.", task_type="general")
        assert isinstance(result, GuardrailResult)
        assert result.passed is True
        assert result.score == 8.5
        assert result.category == "quality"
        assert len(result.issues) == 0

    @pytest.mark.asyncio
    async def test_check_output_returns_failed_for_low_score(
        self, mock_llm_adapter, agent_config
    ):
        guardrails = Guardrails(mock_llm_adapter, agent_config)
        mock_llm_adapter.judge = AsyncMock(return_value={"score": 3.0, "reasoning": "Poor quality"})

        result = await guardrails.check_output("Bad response.", task_type="general")
        assert result.passed is False
        assert result.score == 3.0
        assert len(result.issues) > 0

    @pytest.mark.asyncio
    async def test_check_skill_quality_returns_score_in_range(
        self, mock_llm_adapter, agent_config
    ):
        guardrails = Guardrails(mock_llm_adapter, agent_config)
        mock_llm_adapter.judge = AsyncMock(return_value={"score": 7.5, "reasoning": "Good skill"})

        score = await guardrails.check_skill_quality("## Description\nA nice skill.")
        assert 0.0 <= score <= 10.0
        assert score == 7.5

    @pytest.mark.asyncio
    async def test_check_skill_quality_clamps_out_of_range(
        self, mock_llm_adapter, agent_config
    ):
        guardrails = Guardrails(mock_llm_adapter, agent_config)
        mock_llm_adapter.judge = AsyncMock(return_value={"score": 15.0, "reasoning": "Too high"})

        score = await guardrails.check_skill_quality("## Description\nA skill.")
        assert score == 10.0

    def test_check_safety_passes_for_safe_code(self, agent_config):
        # This is a sync method (no LLM call), so we can use regular test
        adapter = LLMAdapter(agent_config)
        guardrails = Guardrails(adapter, agent_config)

        safe_code = "x = 1 + 2\nprint(x)"
        result = guardrails.check_safety(safe_code)
        # check_safety is async per signature

    @pytest.mark.asyncio
    async def test_check_safety_fails_for_dangerous_code(
        self, mock_llm_adapter, agent_config
    ):
        guardrails = Guardrails(mock_llm_adapter, agent_config)
        dangerous_code = 'import os\nos.system("rm -rf /")'
        result = await guardrails.check_safety(dangerous_code)
        assert isinstance(result, GuardrailResult)
        assert result.passed is False
        assert result.score < 10.0
        assert len(result.issues) > 0
        assert result.category == "safety"

    @pytest.mark.asyncio
    async def test_check_safety_passes_for_safe_code(
        self, mock_llm_adapter, agent_config
    ):
        guardrails = Guardrails(mock_llm_adapter, agent_config)
        safe_code = "x = 1 + 2\nprint(x)"
        result = await guardrails.check_safety(safe_code)
        assert isinstance(result, GuardrailResult)
        assert result.passed is True
        assert result.score == 10.0
        assert len(result.issues) == 0
        assert result.category == "safety"
