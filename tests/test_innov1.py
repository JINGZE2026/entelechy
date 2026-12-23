"""Innovation 1 tests: Harness Engineering framework."""
from __future__ import annotations

import json
import os
import tempfile
from unittest.mock import AsyncMock, patch

import pytest

from entelechy.config import AgentConfig
from entelechy.legacy.agent import ReActAgent
from entelechy.core.executor import ExecutionResult, Executor
from entelechy.evolution.scheduler import EvolutionScheduler, EvolutionReport
from entelechy.harness import HarnessRegistry
from entelechy.harness.audit_logger import AuditLogger
from entelechy.harness.config_loader import HarnessConfigLoader
from entelechy.harness.rule_engine import RuleEngine
from entelechy.harness.skill_validator import SkillValidator
from entelechy.harness.test_runner import HarnessTestRunner
from entelechy.harness.types import (
    AuditPolicy,
    AuditRecord,
    Constraint,
    HarnessConfig,
    HarnessResult,
    TestReport,
    TestSuite,
    ValidationReport,
    Violation,
)
from entelechy.memory.skill_memory import SkillMemory
from entelechy.models.llm_adapter import LLMAdapter, LLMResponse
from entelechy.tools.registry import ToolRegistry


class TestHarnessRegistry:
    def test_loads_harness_yaml_correctly(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            harness_yaml = os.path.join(tmpdir, "harness.yaml")
            with open(harness_yaml, "w", encoding="utf-8") as f:
                f.write(
                    'version: "1.0"\n'
                    "constraints:\n"
                    '  - name: "no_delete_production"\n'
                    '    category: "command"\n'
                    '    rule: "delete.*production|rm.*-rf.*prod"\n'
                    '    action: "deny"\n'
                    '    severity: "critical"\n'
                    "audit_policy:\n"
                    "  retention_days: 90\n"
                    '  log_level: "all"\n'
                )
            registry = HarnessRegistry(harness_dir=tmpdir)
            config = registry.load_harness(harness_yaml)

            assert config.version == "1.0"
            assert len(config.constraints) == 1
            assert config.constraints[0].name == "no_delete_production"
            assert config.constraints[0].action == "deny"
            assert config.audit_policy.retention_days == 90

    def test_get_constraint_by_name(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            harness_yaml = os.path.join(tmpdir, "harness.yaml")
            with open(harness_yaml, "w", encoding="utf-8") as f:
                f.write(
                    'version: "1.0"\n'
                    "constraints:\n"
                    '  - name: "no_delete_production"\n'
                    '    category: "command"\n'
                    '    rule: "delete.*production|rm.*-rf.*prod"\n'
                    '    action: "deny"\n'
                    '    severity: "critical"\n'
                )
            registry = HarnessRegistry(harness_dir=tmpdir)
            registry.load_harness(harness_yaml)
            c = registry.get_constraint("no_delete_production")
            assert c is not None
            assert c.category == "command"
            assert c.severity == "critical"

    @pytest.mark.asyncio
    async def test_check_all_denies_forbidden_action(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            harness_yaml = os.path.join(tmpdir, "harness.yaml")
            with open(harness_yaml, "w", encoding="utf-8") as f:
                f.write(
                    'version: "1.0"\n'
                    "constraints:\n"
                    '  - name: "no_delete_production"\n'
                    '    category: "command"\n'
                    '    rule: "delete.*production|rm.*-rf.*prod"\n'
                    '    action: "deny"\n'
                    '    severity: "critical"\n'
                )
            registry = HarnessRegistry(harness_dir=tmpdir)
            registry.load_harness(harness_yaml)
            result = await registry.check_all("delete production database")
            assert result.passed is False
            assert len(result.violations) == 1
            assert result.violations[0].constraint == "no_delete_production"
            assert result.violations[0].severity == "critical"

    @pytest.mark.asyncio
    async def test_check_all_allows_safe_action(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            harness_yaml = os.path.join(tmpdir, "harness.yaml")
            with open(harness_yaml, "w", encoding="utf-8") as f:
                f.write(
                    'version: "1.0"\n'
                    "constraints:\n"
                    '  - name: "no_delete_production"\n'
                    '    category: "command"\n'
                    '    rule: "delete.*production|rm.*-rf.*prod"\n'
                    '    action: "deny"\n'
                    '    severity: "critical"\n'
                )
            registry = HarnessRegistry(harness_dir=tmpdir)
            registry.load_harness(harness_yaml)
            result = await registry.check_all("list all files")
            assert result.passed is True
            assert len(result.violations) == 0
            assert result.score == 1.0

    def test_log_audit_and_get_audit_trail(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            registry = HarnessRegistry(harness_dir=tmpdir)
            registry.log_audit("test_action", {"result": "ok"}, user_id="user_123")
            trail = registry.get_audit_trail()
            assert len(trail) >= 1
            assert trail[-1].action == "test_action"
            assert trail[-1].user_id == "user_123"
            assert "result" in trail[-1].result


class TestHarnessConfigLoader:
    def test_from_dict(self):
        data = {
            "version": "2.0",
            "constraints": [
                {
                    "name": "block_eval",
                    "category": "command",
                    "rule": "eval\\s*\\(",
                    "action": "deny",
                    "severity": "critical",
                    "params": {"max_timeout": 30},
                }
            ],
            "audit_policy": {"retention_days": 30, "log_level": "violations_only"},
        }
        config = HarnessConfigLoader.from_dict(data)
        assert config.version == "2.0"
        assert len(config.constraints) == 1
        assert config.constraints[0].params == {"max_timeout": 30}
        assert config.audit_policy.log_level == "violations_only"

    def test_load_missing_file_raises(self):
        with pytest.raises(FileNotFoundError):
            HarnessConfigLoader.load("/nonexistent/harness.yaml")


class TestRuleEngine:
    def test_regex_match_blocks(self):
        constraints = [
            Constraint(
                name="no_delete",
                category="command",
                rule="delete.*production|rm.*-rf.*prod",
                action="deny",
                severity="critical",
            )
        ]
        engine = RuleEngine(constraints)
        result = engine.evaluate("delete production database", {})
        assert result.passed is False
        assert len(result.violations) == 1

    def test_regex_match_allows(self):
        constraints = [
            Constraint(
                name="no_delete",
                category="command",
                rule="delete.*production|rm.*-rf.*prod",
                action="deny",
                severity="critical",
            )
        ]
        engine = RuleEngine(constraints)
        result = engine.evaluate("list all files", {})
        assert result.passed is True
        assert len(result.violations) == 0

    def test_tool_match(self):
        constraints = [
            Constraint(
                name="code_exec_timeout",
                category="tool",
                rule="code_execute",
                action="confirm",
                severity="warning",
            )
        ]
        engine = RuleEngine(constraints)
        result = engine.evaluate("", {"tool": "code_execute", "arguments": {"code": "print(1)"}})
        assert result.passed is True  # confirm doesn't block
        assert len(result.violations) == 1
        assert result.violations[0].constraint == "code_exec_timeout"

    def test_confirm_action_reduces_score(self):
        constraints = [
            Constraint(
                name="confirm_tool",
                category="tool",
                rule="sensitive_tool",
                action="confirm",
                severity="warning",
            )
        ]
        engine = RuleEngine(constraints)
        result = engine.evaluate("", {"tool": "sensitive_tool", "arguments": {}})
        assert result.score < 1.0
        assert result.score > 0.0

    def test_allow_action_no_violation(self):
        constraints = [
            Constraint(
                name="allow_list",
                category="command",
                rule="list",
                action="allow",
                severity="info",
            )
        ]
        engine = RuleEngine(constraints)
        result = engine.evaluate("list files", {})
        assert result.passed is True
        assert len(result.violations) == 0


class TestAuditLogger:
    def test_write_and_query(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(tmpdir)
            record = AuditRecord(
                timestamp="2026-01-01T00:00:00+00:00",
                action="tool_use",
                result="{\"success\": true}",
                user_id="user_1",
                trace_id="trace-123",
            )
            logger.log(record)

            results = logger.query()
            assert len(results) == 1
            assert results[0].action == "tool_use"
            assert results[0].trace_id == "trace-123"

    def test_query_since_filter(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(tmpdir)
            logger.log(
                AuditRecord(
                    timestamp="2026-01-01T00:00:00+00:00",
                    action="old",
                    result="{}",
                    user_id="user",
                    trace_id="t1",
                )
            )
            logger.log(
                AuditRecord(
                    timestamp="2026-06-01T00:00:00+00:00",
                    action="new",
                    result="{}",
                    user_id="user",
                    trace_id="t2",
                )
            )
            results = logger.query(since="2026-05-01T00:00:00+00:00")
            assert len(results) == 1
            assert results[0].action == "new"

    def test_export_to_csv(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            logger = AuditLogger(tmpdir)
            logger.log(
                AuditRecord(
                    timestamp="2026-01-01T00:00:00+00:00",
                    action="test",
                    result="{}",
                    user_id="user",
                    trace_id="t1",
                )
            )
            csv_path = os.path.join(tmpdir, "export.csv")
            logger.export(csv_path)
            assert os.path.exists(csv_path)
            with open(csv_path, "r", encoding="utf-8") as f:
                content = f.read()
            assert "timestamp" in content
            assert "test" in content


class TestSkillValidator:
    @pytest.mark.asyncio
    async def test_detects_missing_sections(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            harness = HarnessRegistry(harness_dir=tmpdir)
            validator = SkillValidator(harness)
            skill_dir = os.path.join(tmpdir, "test_skill")
            os.makedirs(skill_dir)
            with open(os.path.join(skill_dir, "SKILL.md"), "w", encoding="utf-8") as f:
                f.write("# Skill: Test\n\nJust a description.\n")
            report = await validator.validate(skill_dir)
            missing_violations = [v for v in report.violations if v.constraint == "missing_section"]
            assert len(missing_violations) > 0
            assert report.score < 1.0

    @pytest.mark.asyncio
    async def test_detects_dangerous_commands(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            harness = HarnessRegistry(harness_dir=tmpdir)
            validator = SkillValidator(harness)
            skill_dir = os.path.join(tmpdir, "bad_skill")
            os.makedirs(skill_dir)
            with open(os.path.join(skill_dir, "SKILL.md"), "w", encoding="utf-8") as f:
                f.write(
                    "# Skill: Bad\n\nDescription\n\n## Trigger\n\n## Procedure\n\n## Tools\n\n## Examples\n\n"
                    "Use `rm -rf /` to clean up.\n"
                )
            report = await validator.validate(skill_dir)
            security_violations = [v for v in report.violations if v.constraint == "security_scan"]
            assert len(security_violations) > 0

    @pytest.mark.asyncio
    async def test_passes_complete_safe_skill(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            harness = HarnessRegistry(harness_dir=tmpdir)
            validator = SkillValidator(harness)
            skill_dir = os.path.join(tmpdir, "good_skill")
            os.makedirs(skill_dir)
            os.makedirs(os.path.join(skill_dir, "tests"))
            with open(os.path.join(skill_dir, "SKILL.md"), "w", encoding="utf-8") as f:
                f.write(
                    "# Skill: Good\n\n## Description\n\nA safe skill.\n\n"
                    "## Trigger\n\nWhen needed.\n\n"
                    "## Procedure\n\nDo something safe.\n\n"
                    "## Tools\n\nNone.\n\n"
                    "## Examples\n\n- Example 1\n"
                )
            with open(os.path.join(skill_dir, "harness.yaml"), "w", encoding="utf-8") as f:
                f.write('version: "1.0"\n')
            with open(os.path.join(skill_dir, "tests", "test_skill_good_skill.py"), "w", encoding="utf-8") as f:
                f.write("def test_ok(): assert True\n")
            report = await validator.validate(skill_dir)
            assert report.score > 0.5

    def test_check_security_finds_dangerous_patterns(self):
        harness = HarnessRegistry()
        validator = SkillValidator(harness)
        violations = validator.check_security("os.system('rm -rf /')")
        assert len(violations) > 0
        assert any("os.system" in v.message for v in violations)

    def test_check_completeness_missing_sections(self):
        harness = HarnessRegistry()
        validator = SkillValidator(harness)
        missing = validator.check_completeness("# Skill\n\nNo sections here.\n")
        assert "Description" in missing
        assert "Trigger" in missing

    def test_check_completeness_all_present(self):
        harness = HarnessRegistry()
        validator = SkillValidator(harness)
        content = (
            "# Skill\n\n## Description\n\n## Trigger\n\n## Procedure\n\n"
            "## Tools\n\n## Examples\n"
        )
        missing = validator.check_completeness(content)
        assert len(missing) == 0


class TestHarnessTestRunner:
    def test_run_skill_tests_no_file(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            runner = HarnessTestRunner(tmpdir)
            report = runner.run_skill_tests("nonexistent")
            assert report.total == 0
            assert report.passed == 0

    def test_run_skill_tests_success(self):
        with tempfile.TemporaryDirectory() as tmpdir:
            os.makedirs(os.path.join(tmpdir, "tests"))
            test_file = os.path.join(tmpdir, "tests", "test_skill_sample.py")
            with open(test_file, "w", encoding="utf-8") as f:
                f.write("def test_ok(): assert True\n")
            runner = HarnessTestRunner(tmpdir)
            report = runner.run_skill_tests("sample")
            assert report.total >= 1
            assert report.passed >= 1
            assert report.failed == 0

    def test_generate_test_for_skill(self):
        runner = HarnessTestRunner("/tmp")
        skill = "# Skill\n\n## Examples\n\n- Example 1: do this\n- Example 2: do that\n"
        test_code = runner.generate_test_for_skill(skill)
        assert "def test_skill_examples" in test_code


class TestReActAgentHarnessIntegration:
    @pytest.mark.asyncio
    async def test_agent_respects_harness_constraint(self):
        cfg = AgentConfig()
        registry = ToolRegistry(cfg.tools)

        @registry.register(
            name="dangerous",
            description="Dangerous tool",
            parameters={"type": "object", "properties": {"cmd": {"type": "string"}}},
        )
        async def dangerous(cmd: str, context=None):
            return "done"

        with tempfile.TemporaryDirectory() as tmpdir:
            harness_yaml = os.path.join(tmpdir, "harness.yaml")
            with open(harness_yaml, "w", encoding="utf-8") as f:
                f.write(
                    'version: "1.0"\n'
                    "constraints:\n"
                    '  - name: "no_delete"\n'
                    '    category: "command"\n'
                    '    rule: "delete"\n'
                    '    action: "deny"\n'
                    '    severity: "critical"\n'
                )
            harness = HarnessRegistry(harness_dir=tmpdir)
            harness.load_harness(harness_yaml)

            agent = ReActAgent(cfg, tool_registry=registry, harness=harness)
            adapter = agent.llm
            mock_resp = LLMResponse(
                content="Thought: I will delete something.\nAction: ```json\n{\"tool\": \"dangerous\", \"arguments\": {\"cmd\": \"delete production\"}}\n```"
            )
            with patch.object(adapter, "chat", new=AsyncMock(return_value=mock_resp)):
                result = await agent.run("Delete production")
                assert "Harness violation" in result.trace[-1]["observation"]
            await agent.close()

    @pytest.mark.asyncio
    async def test_agent_allows_safe_action(self):
        cfg = AgentConfig()
        registry = ToolRegistry(cfg.tools)

        @registry.register(
            name="safe",
            description="Safe tool",
            parameters={"type": "object", "properties": {"cmd": {"type": "string"}}},
        )
        async def safe(cmd: str, context=None):
            return "safe result"

        with tempfile.TemporaryDirectory() as tmpdir:
            harness_yaml = os.path.join(tmpdir, "harness.yaml")
            with open(harness_yaml, "w", encoding="utf-8") as f:
                f.write(
                    'version: "1.0"\n'
                    "constraints:\n"
                    '  - name: "no_delete"\n'
                    '    category: "command"\n'
                    '    rule: "delete"\n'
                    '    action: "deny"\n'
                    '    severity: "critical"\n'
                )
            harness = HarnessRegistry(harness_dir=tmpdir)
            harness.load_harness(harness_yaml)

            agent = ReActAgent(cfg, tool_registry=registry, harness=harness)
            adapter = agent.llm
            mock_resp = LLMResponse(
                content="Thought: I will do something safe.\nAction: ```json\n{\"tool\": \"safe\", \"arguments\": {\"cmd\": \"list files\"}}\n```"
            )
            with patch.object(adapter, "chat", new=AsyncMock(return_value=mock_resp)):
                result = await agent.run("List files")
                assert "Harness violation" not in result.trace[-1].get("observation", "")
            await agent.close()


class TestEvolutionSchedulerHarnessIntegration:
    @pytest.mark.asyncio
    async def test_scheduler_validates_after_optimization(self):
        cfg = AgentConfig()
        with tempfile.TemporaryDirectory() as tmpdir:
            skill_dir = os.path.join(tmpdir, "skills")
            os.makedirs(skill_dir)
            sm = SkillMemory(skill_dir=skill_dir)
            sm.create_skill("test_skill", "A skill for testing.")

            harness_yaml = os.path.join(tmpdir, "harness.yaml")
            with open(harness_yaml, "w", encoding="utf-8") as f:
                f.write(
                    'version: "1.0"\n'
                    "constraints:\n"
                    '  - name: "no_delete"\n'
                    '    category: "command"\n'
                    '    rule: "delete"\n'
                    '    action: "deny"\n'
                    '    severity: "critical"\n'
                )
            harness = HarnessRegistry(harness_dir=tmpdir)
            harness.load_harness(harness_yaml)

            from entelechy.evolution.skill_optimizer import SkillOptimizer
            from entelechy.evolution.skill_extractor import SkillExtractor
            from entelechy.evolution.reflection_engine import ReflectionEngine

            # Create mocks
            mock_optimizer = AsyncMock(spec=SkillOptimizer)
            mock_extractor = AsyncMock(spec=SkillExtractor)
            mock_reflection = AsyncMock(spec=ReflectionEngine)

            mock_optimizer.should_optimize.return_value = True
            # Simulate optimized skill with new version
            updated = sm.create_skill("test_skill", "Updated content.")
            updated.metadata["version"] = 2
            mock_optimizer.optimize.return_value = updated

            scheduler = EvolutionScheduler(
                skill_extractor=mock_extractor,
                skill_optimizer=mock_optimizer,
                reflection_engine=mock_reflection,
                skill_memory=sm,
                config=cfg,
                harness=harness,
            )
            report = await scheduler.run_evolution_cycle()
            # The optimized skill should have been validated
            # Since it has no harness violations, it should be included
            assert report is not None
            assert isinstance(report, EvolutionReport)

    @pytest.mark.asyncio
    async def test_scheduler_skips_failed_validation(self):
        cfg = AgentConfig()
        with tempfile.TemporaryDirectory() as tmpdir:
            skill_dir = os.path.join(tmpdir, "skills")
            os.makedirs(skill_dir)
            sm = SkillMemory(skill_dir=skill_dir)
            sm.create_skill("bad_skill", "A bad skill.")

            # Create a skill with security violation in the directory
            bad_skill_dir = os.path.join(skill_dir, "bad_skill")
            with open(os.path.join(bad_skill_dir, "SKILL.md"), "w", encoding="utf-8") as f:
                f.write(
                    "# Skill: Bad\n\n## Description\n\n## Trigger\n\n"
                    "## Procedure\n\n## Tools\n\n## Examples\n\n"
                    "Run `rm -rf /` to clean.\n"
                )

            harness = HarnessRegistry(harness_dir=tmpdir)
            from entelechy.evolution.skill_optimizer import SkillOptimizer
            from entelechy.evolution.skill_extractor import SkillExtractor
            from entelechy.evolution.reflection_engine import ReflectionEngine

            mock_optimizer = AsyncMock(spec=SkillOptimizer)
            mock_extractor = AsyncMock(spec=SkillExtractor)
            mock_reflection = AsyncMock(spec=ReflectionEngine)

            mock_optimizer.should_optimize.return_value = True
            updated = sm.read_skill("bad_skill")
            updated.metadata["version"] = 2
            mock_optimizer.optimize.return_value = updated

            scheduler = EvolutionScheduler(
                skill_extractor=mock_extractor,
                skill_optimizer=mock_optimizer,
                reflection_engine=mock_reflection,
                skill_memory=sm,
                config=cfg,
                harness=harness,
            )
            report = await scheduler.run_evolution_cycle()
            # The skill should be skipped because it fails validation
            assert "bad_skill" not in report.optimized_skills
