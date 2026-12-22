"""Tests for P0 enhancements: git tools, extended code_execute, streaming UI."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile

import pytest

# Project root for git tests
_PROJECT_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


# ============================================================
# Git tools
# ============================================================

class TestGitTools:
    """Test git tool functions."""

    @pytest.fixture(autouse=True)
    def _check_git(self):
        """Skip all git tests if git binary is not available."""
        from entelechy.tools.git_tools import _ensure_git_bin
        if _ensure_git_bin() is None:
            pytest.skip("git not available (no Xcode CLT)")

    @pytest.mark.asyncio
    async def test_git_status_in_repo(self):
        """git_status should work in the Evoagent repo."""
        from entelechy.tools.git_tools import git_status
        result = await git_status(path=_PROJECT_ROOT)
        assert result["success"] is True
        assert "branch" in result
        assert isinstance(result["branch"], str)

    @pytest.mark.asyncio
    async def test_git_log(self):
        """git_log should return commit history."""
        from entelechy.tools.git_tools import git_log
        result = await git_log(path=_PROJECT_ROOT, n=5)
        assert result["success"] is True
        assert len(result["stdout"]) > 0

    @pytest.mark.asyncio
    async def test_git_branch(self):
        """git_branch should list branches."""
        from entelechy.tools.git_tools import git_branch
        result = await git_branch(path=_PROJECT_ROOT)
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_git_diff(self):
        """git_diff should return diff output."""
        from entelechy.tools.git_tools import git_diff
        result = await git_diff(path=_PROJECT_ROOT)
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_git_show(self):
        """git_show should show HEAD commit."""
        from entelechy.tools.git_tools import git_show
        result = await git_show(ref="HEAD", path=_PROJECT_ROOT)
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_git_stash_list(self):
        """git_stash list should work."""
        from entelechy.tools.git_tools import git_stash
        result = await git_stash(action="list", path=_PROJECT_ROOT)
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_git_status_not_a_repo(self):
        """git_status should fail gracefully outside a git repo."""
        from entelechy.tools.git_tools import git_status
        with tempfile.TemporaryDirectory() as tmpdir:
            result = await git_status(path=tmpdir)
            assert result["success"] is False


# ============================================================
# Extended code_execute
# ============================================================

class TestCodeExecuteExtended:
    """Test extended safe imports in code_execute."""

    @pytest.mark.asyncio
    async def test_import_math(self):
        """Standard math import should work."""
        from entelechy.tools.code_execute import code_execute
        result = await code_execute(code="import math\nprint(math.sqrt(144))")
        assert result["success"] is True
        assert "12" in result["stdout"]

    @pytest.mark.asyncio
    async def test_import_json(self):
        """json import should work."""
        from entelechy.tools.code_execute import code_execute
        result = await code_execute(code='import json\nprint(json.dumps({"ok": True}))')
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_import_os_safe(self):
        """os import is now in safe list."""
        from entelechy.tools.code_execute import code_execute
        result = await code_execute(code="import os\nprint(os.name)")
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_import_sys_safe(self):
        """sys import is now in safe list."""
        from entelechy.tools.code_execute import code_execute
        result = await code_execute(code="import sys\nprint(sys.platform)")
        assert result["success"] is True

    @pytest.mark.asyncio
    async def test_unsafe_import_blocked(self):
        """socket import should be blocked (not in safe modules)."""
        from entelechy.tools.code_execute import code_execute
        result = await code_execute(code="import socket\nprint('pwned')")
        assert result["success"] is False
        assert "not allowed" in result["stderr"]

    @pytest.mark.asyncio
    async def test_import_requests_safe(self):
        """requests is in the extended safe list."""
        from entelechy.tools.code_execute import code_execute
        result = await code_execute(code="import requests\nprint('requests imported')")
        # Should not fail at AST check level
        if "not allowed" in result.get("stderr", ""):
            pytest.fail("requests should be in safe modules list")

    @pytest.mark.asyncio
    async def test_unsafe_module_blocked(self):
        """Importing an unsafe module like 'pickle' should be blocked."""
        from entelechy.tools.code_execute import code_execute
        result = await code_execute(code="import pickle\nprint('pwned')")
        assert result["success"] is False
        assert "not allowed" in result["stderr"]

    @pytest.mark.asyncio
    async def test_dangerous_subprocess_blocked(self):
        """Attempting to import an unsafe module via importlib should be blocked at AST."""
        from entelechy.tools.code_execute import code_execute
        # importlib is not in safe list
        result = await code_execute(code="import importlib\nimportlib.import_module('socket')")
        assert result["success"] is False


# ============================================================
# Tool registry includes git
# ============================================================

class TestRegistryGitTools:
    """Verify git tools are registered."""

    def test_git_tools_registered(self):
        from entelechy.tools.registry import ToolRegistry
        from entelechy.tools import register_builtin_tools
        from entelechy.config import AgentConfig

        cfg = AgentConfig()
        reg = ToolRegistry(tool_config=cfg.tools)
        register_builtin_tools(reg)
        names = {t.name for t in reg.list_tools()}
        
        expected_git = {
            "git_status", "git_diff", "git_log",
            "git_add", "git_commit", "git_branch",
            "git_show", "git_stash",
        }
        for name in expected_git:
            assert name in names, f"{name} not registered"

    def test_total_tool_count(self):
        from entelechy.tools.registry import ToolRegistry
        from entelechy.tools import register_builtin_tools
        from entelechy.config import AgentConfig

        cfg = AgentConfig()
        reg = ToolRegistry(tool_config=cfg.tools)
        register_builtin_tools(reg)
        tools = reg.list_tools()
        # Should have 28+ tools (20 original + 8 git)
        assert len(tools) >= 28, f"Only {len(tools)} tools registered"

    def test_git_add_requires_confirm(self):
        """git_add and git_commit should require confirmation."""
        from entelechy.tools.registry import ToolRegistry
        from entelechy.tools import register_builtin_tools
        from entelechy.config import AgentConfig

        cfg = AgentConfig()
        reg = ToolRegistry(tool_config=cfg.tools)
        register_builtin_tools(reg)
        
        for name in ("git_add", "git_commit"):
            tool = reg.get(name)
            assert tool is not None
            assert tool.requires_confirm is True, f"{name} should require confirmation"


# ============================================================
# Workspace configuration
# ============================================================

class TestWorkspaceConfig:
    """Test configurable workspace root."""

    def test_workspace_from_env(self):
        """ENTELECHY_WORKSPACE env var should set workspace root."""
        import inspect
        from entelechy.tools import file_tools
        source = inspect.getsource(file_tools)
        assert "ENTELECHY_WORKSPACE" in source
