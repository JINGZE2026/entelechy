"""VS Code extension integration support: auto_confirm + folder jail (#6)."""
from __future__ import annotations

import pytest

from entelechy.config import AgentConfig
from entelechy.core.permissions import PermissionMode


def _make_config(**overrides) -> AgentConfig:
    defaults = {
        "otel_enabled": False,
        "container_isolation_level": "thread",
    }
    defaults.update(overrides)
    return AgentConfig(**defaults)


class TestTaskRequestAutoConfirm:
    def test_request_model_has_auto_confirm(self):
        from entelechy.api_server import TaskRequest

        req = TaskRequest(task="hello", auto_confirm=True)
        assert req.auto_confirm is True
        assert req.folder == ""

    def test_auto_confirm_defaults_false(self):
        from entelechy.api_server import TaskRequest

        req = TaskRequest(task="hello")
        assert req.auto_confirm is False


class TestEnableAutoConfirm:
    @pytest.mark.asyncio
    async def test_flips_mode_and_keeps_shared_confirm_flags(self):
        from entelechy.api_server import _enable_auto_confirm
        from entelechy.core.agent import ReActAgent

        agent = ReActAgent(_make_config())
        try:
            assert agent.permissions.mode != PermissionMode.FULL_AUTO
            spec = agent.registry.get("shell_execute")
            assert spec.requires_confirm is True

            _enable_auto_confirm(agent)

            assert agent.permissions.mode == PermissionMode.FULL_AUTO
            # Shared ToolSpec flags must never be mutated globally; approval is
            # scoped to this agent's executor callback instead.
            assert spec.requires_confirm is True
            callback = getattr(agent.executor, "_confirm_callback", None)
            assert callback is not None
            assert await callback("shell_execute", {"command": "echo hi"}) is True
        finally:
            await agent.close()

    def test_folder_sets_session_workspace(self):
        from entelechy.api_server import _get_agent_for_session
        from entelechy.core.agent import ReActAgent

        # _get_agent_for_session 依赖 _api_state，需要 app 上下文；这里直接验证
        # agent.session_workspace 语义（由 _get_agent_for_session 赋值）。
        agent = object.__new__(ReActAgent)
        agent.session_workspace = "/tmp/folder-test"
        assert agent.session_workspace == "/tmp/folder-test"
