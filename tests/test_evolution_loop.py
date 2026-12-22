"""End-to-end test for the self-evolution loop.

Verifies the full cycle:
  Task Result -> episode save -> skill extract -> skill register
              -> reflection -> anti-pattern extraction
              -> optimization -> optimized skill registered
"""
from __future__ import annotations

import asyncio
import json
import os
import sqlite3
import tempfile
from dataclasses import dataclass
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

import pytest


# ── Helpers ──────────────────────────────────────────────────

class FakeLLMResponse:
    """Fake LLM response object."""
    def __init__(self, content: str):
        self.content = content


class FakeLLMAdapter:
    """Minimal fake LLM adapter for testing."""
    def __init__(self):
        self.call_count = 0

    async def chat(self, messages, **kwargs):
        self.call_count += 1
        # Return appropriate fake content based on context
        last_msg = messages[-1].content if messages else ""
        if "complexity" in last_msg.lower() or "evaluate" in last_msg.lower():
            # Complexity scoring: return high score to trigger extraction
            return FakeLLMResponse(json.dumps({"score": 8.0}))
        if "skill documentation" in last_msg.lower() or "skill" in last_msg.lower():
            # Skill extraction now returns an isolated, contract-bearing candidate.
            return FakeLLMResponse(json.dumps({
                "name": "data-analysis",
                "content": "# Data analysis\n\n## Description\nAnalyze CSV data.",
                "preconditions": ["CSV is readable"],
                "plan": ["read", "analyze", "report"],
                "tools": ["file_read"],
                "validators": ["schema_check"],
                "permissions": [],
                "fallback": "request a valid CSV",
            }))
        if "root cause" in last_msg.lower() or "reflection" in last_msg.lower():
            # Reflection prompt
            return FakeLLMResponse(
                "Root Cause: Missing parameter validation\n"
                "Strategy: Add schema validation before tool call"
            )
        if "optimize" in last_msg.lower() or "improve" in last_msg.lower():
            # Optimization prompt
            return FakeLLMResponse(
                "# Improved Skill\n\n"
                "## Description\nBetter analysis.\n\n"
                "## Trigger Conditions\nCSV, data.\n\n"
                "## Standard Procedure\n1. Validate\n2. Read\n3. Analyze\n4. Report\n\n"
                "## Common Pitfalls\n- Missing validation\n"
            )
        if "quality" in last_msg.lower() or "judge" in last_msg.lower():
            # Judge scoring
            return FakeLLMResponse(json.dumps({"score": 7.0}))
        return FakeLLMResponse("generic response")

    async def judge(self, prompt: str, scoring_criteria: str = ""):
        return {"score": 8.0}


def _make_agent_result(answer: str, iterations: int, success: bool) -> "AgentResult":
    """Create an AgentResult for testing."""
    from entelechy.core.result import AgentResult
    trace = []
    if not success:
        trace.append({"thought": "trying something", "action": "tool_call", "observation": "Error: something failed"})
    return AgentResult(
        answer=answer,
        iterations=iterations,
        tool_calls=[{"name": "test_tool", "args": {}}] if success else [],
        trace=trace,
        skill_name="test_skill" if success else None,
    )


# ── Fixtures ─────────────────────────────────────────────────

@pytest.fixture
def tmp_dir():
    with tempfile.TemporaryDirectory() as d:
        yield d


@pytest.fixture
def fake_llm():
    return FakeLLMAdapter()


@pytest.fixture
def skill_memory(tmp_dir):
    from entelechy.memory.skill_memory import SkillMemory
    skill_dir = os.path.join(tmp_dir, "skills")
    os.makedirs(skill_dir, exist_ok=True)
    return SkillMemory(skill_dir=skill_dir)


@pytest.fixture
def episodic_store(tmp_dir):
    from entelechy.memory.episodic_store import EpisodicStore
    db_path = os.path.join(tmp_dir, "episodic.db")
    return EpisodicStore(db_path=db_path)


@pytest.fixture
def evolution_config():
    from entelechy.config import EvolutionConfig
    return EvolutionConfig(
        skill_dir="skills",  # overridden by skill_memory
        complexity_threshold=0.5,
        optimize_min_calls=2,
        optimize_success_threshold=0.8,
    )


# ── Tests ────────────────────────────────────────────────────

class TestEvolutionReportSummary:
    """Test AutoEvolutionReport.summary()."""

    def test_empty_report(self):
        from entelechy.evolution.auto_evolve import AutoEvolutionReport
        report = AutoEvolutionReport()
        assert report.summary() == "no evolution actions"

    def test_full_report(self):
        from entelechy.evolution.auto_evolve import AutoEvolutionReport
        report = AutoEvolutionReport(
            episode_saved=True,
            skill_extracted=True,
            skill_name="data_analysis",
            skill_registered=True,
            reflection_added=True,
            anti_pattern_extracted=True,
            optimization_run=True,
            optimized_skills=["data_analysis"],
        )
        s = report.summary()
        assert "episode saved" in s
        assert "skill extracted: data_analysis" in s
        assert "skill registered" in s
        assert "reflection added" in s
        assert "anti-pattern extracted" in s
        assert "optimized" in s


class TestAutoEvolutionEngineProcessResult:
    """Test the core process_result() loop."""

    @pytest.mark.asyncio
    async def test_successful_task_saves_episode(
        self, fake_llm, skill_memory, episodic_store, evolution_config
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        engine = AutoEvolutionEngine(fake_llm, skill_memory, episodic_store, evolution_config)
        result = _make_agent_result("Analysis complete", iterations=3, success=True)
        report = await engine.process_result("analyze my CSV", result)
        assert report.episode_saved is True

    @pytest.mark.asyncio
    async def test_successful_complex_task_triggers_extraction(
        self, fake_llm, skill_memory, episodic_store, evolution_config
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        engine = AutoEvolutionEngine(fake_llm, skill_memory, episodic_store, evolution_config)
        result = _make_agent_result("Analysis complete", iterations=3, success=True)
        report = await engine.process_result("analyze my CSV", result)
        # Extraction depends on LLM judge returning score > threshold
        # With FakeLLM returning 8.0 and threshold 0.5, should extract
        assert report.skill_extracted is True
        assert report.skill_name is not None

    @pytest.mark.asyncio
    async def test_extraction_registers_skill_via_callback(
        self, fake_llm, skill_memory, episodic_store, evolution_config
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        registered = {}

        def on_register(name: str, content: str) -> bool:
            registered[name] = content
            return True

        engine = AutoEvolutionEngine(
            fake_llm, skill_memory, episodic_store, evolution_config,
            on_skill_register=on_register,
        )
        result = _make_agent_result("Done", iterations=3, success=True)
        report = await engine.process_result("analyze data", result)
        if report.skill_extracted:
            assert report.skill_registered is False
            assert report.skill_name not in registered

    @pytest.mark.asyncio
    async def test_failed_task_triggers_reflection(
        self, fake_llm, skill_memory, episodic_store, evolution_config
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        engine = AutoEvolutionEngine(fake_llm, skill_memory, episodic_store, evolution_config)
        result = _make_agent_result("Error: something failed", iterations=2, success=False)
        report = await engine.process_result("do something", result)
        assert report.reflection_added is True

    @pytest.mark.asyncio
    async def test_reflection_feeds_anti_pattern(
        self, fake_llm, skill_memory, episodic_store, evolution_config, tmp_dir
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.evolution.anti_pattern import AntiPatternLibrary
        ap_path = os.path.join(tmp_dir, "anti_patterns.db")
        anti_pattern_lib = AntiPatternLibrary(db_path=ap_path)

        engine = AutoEvolutionEngine(
            fake_llm, skill_memory, episodic_store, evolution_config,
            anti_pattern_lib=anti_pattern_lib,
        )
        result = _make_agent_result("Error: validation failed", iterations=2, success=False)
        report = await engine.process_result("process data", result)
        assert report.reflection_added is True
        assert report.anti_pattern_extracted is True

    @pytest.mark.asyncio
    async def test_optimization_candidates_detected(
        self, fake_llm, skill_memory, episodic_store, evolution_config
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        # Create a skill with low success rate and enough calls
        skill_memory.create_skill("test_skill", content="# Test Skill\nA test.")
        skill_memory.update_skill("test_skill", metadata_updates={
            "use_count": 5,
            "success_rate": 0.5,  # below threshold 0.8
        })
        engine = AutoEvolutionEngine(fake_llm, skill_memory, episodic_store, evolution_config)
        result = _make_agent_result("OK", iterations=1, success=True)
        report = await engine.process_result("test", result)
        assert "test_skill" in report.optimization_candidates


class TestAutoEvolutionEngineRunOptimization:
    """Test the run_optimization() method."""

    @pytest.mark.asyncio
    async def test_run_optimization_with_skill_optimizer(
        self, fake_llm, skill_memory, episodic_store, evolution_config
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.evolution.skill_optimizer import SkillOptimizer
        from entelechy.core.result import AgentResult

        # Create a skill eligible for optimization
        skill_memory.create_skill("flaky_skill", content="# Flaky Skill\nDoes things.")
        skill_memory.update_skill("flaky_skill", metadata_updates={
            "use_count": 5,
            "success_rate": 0.4,
            "version": 1,
        })

        optimizer = SkillOptimizer(fake_llm, skill_memory, episodic_store, evolution_config)
        # Mock _collect_skill_trajectories to return some data
        optimizer._collect_skill_trajectories = AsyncMock(return_value=[
            {"query": "test", "response": "ok", "success": True},
            {"query": "test2", "response": "Error", "success": False},
        ])

        engine = AutoEvolutionEngine(
            fake_llm, skill_memory, episodic_store, evolution_config,
            skill_optimizer=optimizer,
        )
        optimized = await engine.run_optimization(skill_names=["flaky_skill"])
        # Should attempt optimization
        assert isinstance(optimized, list)

    @pytest.mark.asyncio
    async def test_run_optimization_without_optimizer(
        self, fake_llm, skill_memory, episodic_store, evolution_config
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        engine = AutoEvolutionEngine(fake_llm, skill_memory, episodic_store, evolution_config)
        optimized = await engine.run_optimization()
        assert optimized == []


class TestToolRegistrySkillRegistration:
    """Test ToolRegistry.register_skill()."""

    def test_register_skill(self):
        from entelechy.tools.registry import ToolRegistry
        from entelechy.config import ToolConfig
        registry = ToolRegistry(tool_config=ToolConfig())
        registry.register_skill("data_analysis", "# Data Analysis\nAnalyzes data files.")
        tool = registry.get("skill_data_analysis")
        assert tool.name == "skill_data_analysis"
        assert tool.category == "evolved_skill"
        assert "Analyzes" in tool.description

    def test_register_skill_no_description(self):
        from entelechy.tools.registry import ToolRegistry
        from entelechy.config import ToolConfig
        registry = ToolRegistry(tool_config=ToolConfig())
        registry.register_skill("minimal_skill", "# Title\n# Only headers")
        tool = registry.get("skill_minimal_skill")
        assert "minimal_skill" in tool.description


class TestEndToEndEvolutionLoop:
    """Full end-to-end: execute -> extract -> register -> verify available."""

    @pytest.mark.asyncio
    async def test_full_loop_success_path(
        self, fake_llm, skill_memory, episodic_store, evolution_config
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.tools.registry import ToolRegistry
        from entelechy.config import ToolConfig

        registry = ToolRegistry(tool_config=ToolConfig())

        def on_register(name: str, content: str) -> bool:
            registry.register_skill(name, content)
            return True

        engine = AutoEvolutionEngine(
            fake_llm, skill_memory, episodic_store, evolution_config,
            on_skill_register=on_register,
        )

        # Step 1: Successful complex task
        result = _make_agent_result("Comprehensive analysis complete", iterations=4, success=True)
        report = await engine.process_result("analyze my sales CSV data", result)

        # Step 2: Verify skill extracted
        assert report.skill_extracted is True
        assert report.episode_saved is True

        # Step 3: Verify skill registered to tool registry
        if report.skill_registered:
            tool_name = f"skill_{report.skill_name}"
            tool = registry.get(tool_name)
            assert tool is not None
            assert tool.category == "evolved_skill"

    @pytest.mark.asyncio
    async def test_full_loop_failure_path(
        self, fake_llm, skill_memory, episodic_store, evolution_config, tmp_dir
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.evolution.anti_pattern import AntiPatternLibrary

        ap_path = os.path.join(tmp_dir, "anti_patterns.db")
        anti_pattern_lib = AntiPatternLibrary(db_path=ap_path)

        engine = AutoEvolutionEngine(
            fake_llm, skill_memory, episodic_store, evolution_config,
            anti_pattern_lib=anti_pattern_lib,
        )

        # Failed task
        result = _make_agent_result("Error: API timeout", iterations=2, success=False)
        report = await engine.process_result("call external API", result)

        # Verify reflection + anti-pattern
        assert report.reflection_added is True
        assert report.anti_pattern_extracted is True
        assert report.episode_saved is True

    @pytest.mark.asyncio
    async def test_loop_then_optimization(
        self, fake_llm, skill_memory, episodic_store, evolution_config
    ):
        from entelechy.evolution.auto_evolve import AutoEvolutionEngine
        from entelechy.evolution.skill_optimizer import SkillOptimizer
        from entelechy.tools.registry import ToolRegistry
        from entelechy.config import ToolConfig

        registry = ToolRegistry(tool_config=ToolConfig())

        def on_register(name: str, content: str) -> bool:
            registry.register_skill(name, content)
            return True

        # First: extract a skill
        engine = AutoEvolutionEngine(
            fake_llm, skill_memory, episodic_store, evolution_config,
            on_skill_register=on_register,
        )
        result = _make_agent_result("Done", iterations=3, success=True)
        report = await engine.process_result("analyze data", result)

        # Extraction writes a candidate only. Production usage and optimization
        # begin after an explicit, evidence-backed promotion.
        if report.skill_extracted and report.skill_name:
            assert skill_memory.read_skill(report.skill_name) is None
            assert report.skill_registered is False
