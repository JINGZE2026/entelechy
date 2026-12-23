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
        from entelechy.legacy.agent import ReActAgent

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

    def test_folder_sets_session_workspace(self, monkeypatch, tmp_path):
        from types import SimpleNamespace

        from entelechy import api_server
        from entelechy.config import AgentConfig
        from entelechy.core import session_runtime

        # P2-8: legacy _get_agent_for_session removed; native runtime carries
        # the per-session folder workspace (Codex --folder semantics).
        captured = {}

        def _fake_build(config, *, session_id, folder="", permission_mode=None):
            captured["session_id"] = session_id
            captured["folder"] = folder
            return SimpleNamespace(session_id=session_id, session_workspace=str(tmp_path))

        monkeypatch.setattr(session_runtime, "build_native_runtime", _fake_build)
        monkeypatch.setitem(api_server._api_state, "config", AgentConfig())
        monkeypatch.setitem(api_server._api_state, "native_runtimes", {})
        runtime = api_server._get_native_runtime("sess-folder", folder=str(tmp_path))
        assert runtime.session_workspace == str(tmp_path)
        assert captured == {"session_id": "sess-folder", "folder": str(tmp_path)}
