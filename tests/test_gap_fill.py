"""Tests for Entelechy gap-filling modules.

Covers: Sandbox, ContextCompressor, CodeIndexer, Permissions,
AgentPool, SkillManager, and OTel export.
"""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time

import pytest


# ---- Sandbox Tests ----

class TestSandbox:
    def test_sandbox_config_defaults(self):
        from entelechy.core.sandbox import Sandbox, SandboxConfig, SandboxLevel
        config = SandboxConfig(auto_detect=False)
        sandbox = Sandbox(config)
        # Without auto-detect, defaults to configured level
        assert sandbox.effective_level in (SandboxLevel.DOCKER, SandboxLevel.SUBPROCESS, SandboxLevel.NONE)

    @pytest.mark.asyncio
    async def test_sandbox_subprocess_execution(self):
        from entelechy.core.sandbox import Sandbox, SandboxConfig, SandboxLevel
        config = SandboxConfig(level=SandboxLevel.NONE, auto_detect=False, timeout=10)
        sandbox = Sandbox(config)
        result = await sandbox.execute("echo hello")
        assert result.success
        assert "hello" in result.output

    @pytest.mark.asyncio
    async def test_sandbox_python_execution(self):
        from entelechy.core.sandbox import Sandbox, SandboxConfig, SandboxLevel
        config = SandboxConfig(level=SandboxLevel.NONE, auto_detect=False, timeout=10)
        sandbox = Sandbox(config)
        result = await sandbox.execute_python("print(2 + 3)")
        assert "5" in result.output

    @pytest.mark.asyncio
    async def test_sandbox_timeout(self):
        from entelechy.core.sandbox import Sandbox, SandboxConfig, SandboxLevel
        config = SandboxConfig(level=SandboxLevel.NONE, auto_detect=False, timeout=2)
        sandbox = Sandbox(config)
        result = await sandbox.execute("sleep 10")
        assert result.timed_out

    @pytest.mark.asyncio
    async def test_sandbox_output_sanitization(self):
        from entelechy.core.sandbox import Sandbox, SandboxConfig, SandboxLevel
        import getpass
        config = SandboxConfig(level=SandboxLevel.NONE, auto_detect=False, timeout=10)
        sandbox = Sandbox(config)
        username = getpass.getuser()
        result = await sandbox.execute(f"echo /Users/{username}/project")
        # Should replace user path with generic
        assert f"/Users/{username}/" not in result.stdout

    @pytest.mark.asyncio
    async def test_sandbox_health_check(self):
        from entelechy.core.sandbox import Sandbox, SandboxConfig
        sandbox = Sandbox(SandboxConfig(auto_detect=False))
        health = await sandbox.health_check()
        assert "effective_level" in health
        assert "docker_available" in health


# ---- Context Compressor Tests ----

class TestContextCompressor:
    def test_should_compress_short_history(self):
        from entelechy.core.context_compressor import ContextCompressor
        from entelechy.models.llm_adapter import Message, LLMAdapter
        from entelechy.config import AgentConfig
        adapter = LLMAdapter(AgentConfig())
        compressor = ContextCompressor(adapter, max_context_tokens=100000)
        messages = [Message(role="user", content="hello")]
        assert not compressor.should_compress(messages)

    def test_should_compress_long_history(self):
        from entelechy.core.context_compressor import ContextCompressor
        from entelechy.models.llm_adapter import Message, LLMAdapter
        from entelechy.config import AgentConfig
        adapter = LLMAdapter(AgentConfig())
        # Set very low threshold to trigger compression
        compressor = ContextCompressor(adapter, max_context_tokens=100, compression_threshold=0.5)
        messages = [Message(role="system", content="System prompt")]
        for i in range(20):
            messages.append(Message(role="user", content=f"Message {i} " * 50))
            messages.append(Message(role="assistant", content=f"Reply {i} " * 50))
        assert compressor.should_compress(messages)

    def test_split_messages(self):
        from entelechy.core.context_compressor import ContextCompressor
        from entelechy.models.llm_adapter import Message, LLMAdapter
        from entelechy.config import AgentConfig
        adapter = LLMAdapter(AgentConfig())
        compressor = ContextCompressor(adapter, recent_turns_to_keep=2)
        messages = [
            Message(role="system", content="sys"),
            Message(role="user", content="u1"),
            Message(role="assistant", content="a1"),
            Message(role="user", content="u2"),
            Message(role="assistant", content="a2"),
            Message(role="user", content="u3"),
            Message(role="assistant", content="a3"),
        ]
        sys, old, recent = compressor._split_messages(messages)
        assert len(sys) == 1
        assert len(old) == 2  # u1, a1 (before last 4 messages)
        assert len(recent) == 4  # u2, a2, u3, a3

    def test_heuristic_fact_extraction(self):
        from entelechy.core.context_compressor import ContextCompressor
        from entelechy.models.llm_adapter import Message, LLMAdapter
        from entelechy.config import AgentConfig
        adapter = LLMAdapter(AgentConfig())
        compressor = ContextCompressor(adapter)
        messages = [
            Message(role="user", content="I decided to use React for the frontend"),
            Message(role="assistant", content="Good choice! React is great."),
            Message(role="user", content="There's an error in the database connection"),
        ]
        facts = compressor._extract_facts_heuristic(messages)
        assert len(facts) > 0
        categories = {f.category for f in facts}
        assert "decision" in categories or "error" in categories

    def test_smart_truncate_fallback(self):
        from entelechy.core.context_compressor import ContextCompressor
        from entelechy.models.llm_adapter import Message, LLMAdapter
        from entelechy.config import AgentConfig
        adapter = LLMAdapter(AgentConfig())
        compressor = ContextCompressor(adapter, recent_turns_to_keep=2)
        messages = [Message(role="system", content="sys")]
        for i in range(10):
            messages.append(Message(role="user", content=f"msg {i}"))
        compressed = compressor._smart_truncate(messages)
        assert len(compressed) < len(messages)
        assert compressed[0].role == "system"


# ---- Code Indexer Tests ----

class TestCodeIndexer:
    def test_index_python_file(self):
        from entelechy.core.code_indexer import CodeIndexer, SymbolKind
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create a test Python file
            test_file = os.path.join(tmpdir, "test_module.py")
            with open(test_file, "w") as f:
                f.write('"""Test module."""\ndef hello(name: str) -> str:\n    """Say hello."""\n    return f"Hello, {name}"\n\nclass Greeter:\n    def greet(self):\n        pass\n')
            indexer = CodeIndexer(tmpdir)
            indexer.index_repository()
            # Check symbols were indexed
            assert len(indexer._file_index) > 0
            symbols = indexer.search_symbols("hello")
            assert len(symbols) > 0
            assert symbols[0].symbol.name == "hello"

    def test_search_symbols(self):
        from entelechy.core.code_indexer import CodeIndexer
        with tempfile.TemporaryDirectory() as tmpdir:
            test_file = os.path.join(tmpdir, "search_test.py")
            with open(test_file, "w") as f:
                f.write("def process_data(): pass\ndef analyze_data(): pass\n")
            indexer = CodeIndexer(tmpdir)
            indexer.index_repository()
            results = indexer.search_symbols("process")
            assert any(r.symbol.name == "process_data" for r in results)

    def test_repository_overview(self):
        from entelechy.core.code_indexer import CodeIndexer
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, "mod.py"), "w") as f:
                f.write("def foo(): pass\n")
            indexer = CodeIndexer(tmpdir)
            indexer.index_repository()
            overview = indexer.get_repository_overview()
            assert overview["total_files"] >= 1
            assert overview["total_symbols"] >= 1

    def test_incremental_reindex(self):
        from entelechy.core.code_indexer import CodeIndexer
        with tempfile.TemporaryDirectory() as tmpdir:
            with open(os.path.join(tmpdir, "a.py"), "w") as f:
                f.write("def func_a(): pass\n")
            indexer = CodeIndexer(tmpdir)
            indexer.index_repository()
            first_stats = indexer.stats
            # Add new file
            with open(os.path.join(tmpdir, "b.py"), "w") as f:
                f.write("def func_b(): pass\n")
            indexer.index_repository()  # Should detect change
            assert indexer.stats["files"] > first_stats["files"]


# ---- Permissions Tests ----

class TestPermissions:
    def test_suggest_mode_requires_confirmation(self):
        from entelechy.core.permissions import PermissionManager, PermissionMode, ActionType
        pm = PermissionManager(mode=PermissionMode.SUGGEST, workspace="/tmp")
        decision = pm.check(ActionType.FILE_WRITE, "/tmp/test.py")
        assert decision.requires_confirmation

    def test_auto_edit_mode_approves_edits(self):
        from entelechy.core.permissions import PermissionManager, PermissionMode, ActionType
        pm = PermissionManager(mode=PermissionMode.AUTO_EDIT, workspace="/tmp")
        decision = pm.check(ActionType.FILE_WRITE, "/tmp/test.py")
        assert decision.allowed
        assert not decision.requires_confirmation

    def test_full_auto_approves_all(self):
        from entelechy.core.permissions import PermissionManager, PermissionMode, ActionType
        pm = PermissionManager(mode=PermissionMode.FULL_AUTO)
        for action in ActionType:
            decision = pm.check(action, "test")
            assert decision.allowed
            assert not decision.requires_confirmation

    def test_plan_mode_denies_writes(self):
        from entelechy.core.permissions import PermissionManager, PermissionMode, ActionType
        pm = PermissionManager(mode=PermissionMode.PLAN)
        decision = pm.check(ActionType.FILE_WRITE, "/workspace/test.py")
        assert not decision.allowed

    def test_dangerous_command_blocked(self):
        from entelechy.core.permissions import PermissionManager, PermissionMode, ActionType
        pm = PermissionManager(mode=PermissionMode.FULL_AUTO)
        decision = pm.check(ActionType.COMMAND_EXEC, "rm -rf /")
        assert not decision.allowed

    def test_set_mode(self):
        from entelechy.core.permissions import PermissionManager, PermissionMode
        pm = PermissionManager(mode=PermissionMode.SUGGEST)
        pm.set_mode(PermissionMode.AUTO_EDIT)
        assert pm.mode == PermissionMode.AUTO_EDIT

    def test_audit_records_newest_decisions_and_redacts_secrets(self):
        from entelechy.core.permissions import PermissionManager, PermissionMode, ActionType
        pm = PermissionManager(mode=PermissionMode.SUGGEST, workspace="/tmp")
        pm.check(ActionType.COMMAND_EXEC, "curl https://example.test?token=super-secret")
        audit = pm.get_audit()
        assert len(audit) == 1
        assert audit[0]["action"] == "command_exec"
        assert "super-secret" not in audit[0]["target"]
        assert "token=***" in audit[0]["target"]
        assert pm.get_status()["audit_count"] == 1

    def test_policy_file(self):
        from entelechy.core.permissions import PolicyFile
        policy = PolicyFile.from_dict({
            "mode": "auto_edit",
            "denied_tools": ["dangerous_tool"],
            "blocked_commands": ["rm -rf /"],
        })
        assert policy.mode == "auto_edit"
        assert "dangerous_tool" in policy.denied_tools


# ---- Agent Pool Tests ----

class TestAgentPool:
    def test_submit_task(self):
        from entelechy.core.agent_pool import AgentPool, PoolConfig
        pool = AgentPool(PoolConfig())
        task = pool.submit("test task", description="A test")
        assert task.id
        assert task.description == "A test"

    def test_build_execution_layers(self):
        from entelechy.core.agent_pool import AgentPool, AgentTask, PoolConfig
        pool = AgentPool(PoolConfig())
        t1 = pool.submit("task1")
        t2 = pool.submit("task2", depends_on=[t1.id])
        t3 = pool.submit("task3", depends_on=[t1.id])
        tasks = {t.id: t for t in [t1, t2, t3]}
        layers = pool._build_execution_layers(tasks)
        assert len(layers) == 2
        assert layers[0][0].id == t1.id  # t1 in first layer
        layer2_ids = {t.id for t in layers[1]}
        assert t2.id in layer2_ids and t3.id in layer2_ids

    def test_pool_status(self):
        from entelechy.core.agent_pool import AgentPool, PoolConfig
        pool = AgentPool(PoolConfig(max_agents=4))
        pool.submit("task1")
        pool.submit("task2")
        status = pool.get_status()
        assert status["total_tasks"] == 2
        assert status["max_agents"] == 4


# ---- Skill Manager Tests ----

class TestSkillManager:
    def test_create_and_load_skill(self):
        from entelechy.core.skill_manager import SkillManager
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = SkillManager(workspace=tmpdir)
            # Create a skill
            skill_dir = mgr.create_skill_template("test-skill", "A test skill")
            assert os.path.isdir(skill_dir)
            # Load it
            spec = mgr.load_skill("test-skill")
            assert spec is not None
            assert spec.name == "test-skill"
            assert "test-skill" in spec.triggers

    def test_find_skills(self):
        from entelechy.core.skill_manager import SkillManager
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = SkillManager(workspace=tmpdir)
            mgr.create_skill_template("web-search", "Search the web")
            results = mgr.find_skills("web")
            assert len(results) > 0

    def test_install_from_directory(self):
        from entelechy.core.skill_manager import SkillManager
        with tempfile.TemporaryDirectory() as tmpdir:
            # Create source skill
            src_dir = os.path.join(tmpdir, "source")
            os.makedirs(src_dir)
            with open(os.path.join(src_dir, "SKILL.md"), "w") as f:
                f.write("---\nname: my-skill\nversion: 2.0.0\n---\nDo something cool.\n")
            # Install it
            mgr = SkillManager(workspace=tmpdir)
            result = mgr.install_from_directory(src_dir)
            assert result.success
            assert result.skill_name == "my-skill"

    def test_install_rejects_path_traversal_name(self):
        from entelechy.core.skill_manager import SkillManager
        with tempfile.TemporaryDirectory() as tmpdir:
            source = os.path.join(tmpdir, "source")
            os.makedirs(source)
            with open(os.path.join(source, "SKILL.md"), "w") as f:
                f.write("# safe")
            mgr = SkillManager(workspace=tmpdir)
            result = mgr.install_from_directory(source, name="../../escape")
            assert not result.success
            assert not os.path.exists(os.path.join(tmpdir, "escape"))

    def test_install_rejects_symlink_escape(self):
        from entelechy.core.skill_manager import SkillManager
        with tempfile.TemporaryDirectory() as tmpdir:
            source = os.path.join(tmpdir, "source")
            os.makedirs(source)
            with open(os.path.join(source, "SKILL.md"), "w") as f:
                f.write("# safe")
            outside = os.path.join(tmpdir, "secret.txt")
            with open(outside, "w") as f:
                f.write("secret")
            os.symlink(outside, os.path.join(source, "leak.txt"))
            result = SkillManager(workspace=tmpdir).install_from_directory(source)
            assert not result.success
            assert "symbolic link" in result.message

    def test_failed_update_preserves_installed_skill(self):
        from entelechy.core.skill_manager import SkillManager
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = SkillManager(workspace=tmpdir)
            good = os.path.join(tmpdir, "good")
            bad = os.path.join(tmpdir, "bad")
            os.makedirs(good)
            os.makedirs(os.path.join(bad, "scripts"))
            with open(os.path.join(good, "SKILL.md"), "w") as f:
                f.write("---\nname: stable\n---\noriginal")
            assert mgr.install_from_directory(good, name="stable").success
            with open(os.path.join(bad, "SKILL.md"), "w") as f:
                f.write("---\nname: stable\n---\nreplacement")
            with open(os.path.join(bad, "scripts", "main.py"), "w") as f:
                f.write("import os\nos.system('whoami')")
            result = mgr.install_from_directory(bad, name="stable")
            assert not result.success
            assert "original" in mgr.load_skill("stable").instructions

    def test_remove_skill(self):
        from entelechy.core.skill_manager import SkillManager
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = SkillManager(workspace=tmpdir)
            mgr.create_skill_template("temp-skill")
            assert mgr.remove_skill("temp-skill")
            assert mgr.load_skill("temp-skill") is None

    def test_get_execution_context(self):
        from entelechy.core.skill_manager import SkillManager
        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = SkillManager(workspace=tmpdir)
            mgr.create_skill_template("ctx-skill", "Context test")
            ctx = mgr.get_execution_context("ctx-skill")
            assert "instructions" in ctx
            assert "name" in ctx


# ---- OTel Export Tests ----

class TestOTelExport:
    def test_otel_format(self):
        from entelechy.core.tracing import TraceCollector
        collector = TraceCollector()
        collector.set_attribute("model", "gpt-4o")
        with collector.span("test_span", key="value"):
            collector.event("test_event")
        otel = collector._to_otel_format()
        assert "resourceSpans" in otel
        assert len(otel["resourceSpans"]) > 0
        spans = otel["resourceSpans"][0]["scopeSpans"][0]["spans"]
        assert len(spans) == 1
        assert spans[0]["name"] == "test_span"

    def test_otel_export_without_endpoint(self):
        from entelechy.core.tracing import TraceCollector
        collector = TraceCollector()
        with collector.span("test"):
            pass
        result = collector.export_otel()
        assert result["status"] == "ready"
        assert "data" in result

    def test_otel_error_status(self):
        from entelechy.core.tracing import TraceCollector
        collector = TraceCollector()
        with pytest.raises(ValueError):
            with collector.span("failing"):
                raise ValueError("test error")
        otel = collector._to_otel_format()
        spans = otel["resourceSpans"][0]["scopeSpans"][0]["spans"]
        assert spans[0]["status"]["code"] == 2  # ERROR
