"""W73 / P1-5 插件 manifest、MCP OAuth/按需加载、ACP server、轻量 SDK、agentskills 兼容。"""
from __future__ import annotations

import json
from types import SimpleNamespace

import pytest

from entelechy.config import AgentConfig
from entelechy.core.executor import ExecutionResult
from entelechy.core.model_gateway import ModelResponse
from entelechy.core.plugin_system import PluginError, PluginManager, version_satisfies
from entelechy.core.skill_manager import SkillManager
from entelechy.tools.mcp_manager import MCPManager, MCPServerConfig, TransportType
from entelechy.tools.registry import ToolRegistry


def _write_plugin(root, name="demo", engines=">=1.0.0", *, with_entry=True, enabled=True):
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "plugin.json").write_text(json.dumps({
        "name": name, "version": "1.2.0", "description": "demo plugin",
        "engines": {"entelechy": engines}, "entry": "plugin.py", "enabled": enabled,
        "tools": ["plugin_echo"], "permissions": ["tools:register"],
    }), encoding="utf-8")
    if with_entry:
        (folder / "plugin.py").write_text(
            "def register(registry):\n"
            "    @registry.register(name='plugin_echo', description='echo back',\n"
            "        parameters={'type': 'object', 'properties': {'text': {'type': 'string'}}},\n"
            "        source='plugin:demo', category='utility')\n"
            "    async def _echo(**kwargs):\n"
            "        return {'echo': kwargs.get('text')}\n"
            "    return None\n",
            encoding="utf-8",
        )
    return folder


class TestPlugins:
    def test_version_constraints(self):
        assert version_satisfies("1.6.0", ">=1.5.0") is True
        assert version_satisfies("1.4.9", ">=1.5.0") is False
        assert version_satisfies("1.9.0", "^1.5.0") is True
        assert version_satisfies("2.0.0", "^1.5.0") is False
        assert version_satisfies("1.6.0", ">=1.5,<2.0") is True
        assert version_satisfies("1.6.0", "*") is True

    def test_install_discover_load_and_enable_toggle(self, tmp_path):
        manager = PluginManager(tmp_path / "plugins", app_version="1.6.0")
        src = _write_plugin(tmp_path / "src")
        installed = manager.install_from_directory(src)
        assert installed["name"] == "demo" and installed["compatible"] is True
        found = manager.discover()
        assert len(found) == 1 and found[0]["engines"]["entelechy"] == ">=1.0.0"

        registry = ToolRegistry(AgentConfig().tools)
        result = manager.load_into(registry)
        assert result["loaded"] == ["demo"] and result["tools"] == ["plugin_echo"]
        spec = registry.get("plugin_echo")
        assert spec is not None and spec.source == "plugin:demo"
        import asyncio
        assert asyncio.run(spec.handler(text="hi")) == {"echo": "hi"}

        manager.set_enabled("demo", False)
        registry2 = ToolRegistry(AgentConfig().tools)
        assert manager.load_into(registry2)["loaded"] == []
        assert "plugin_echo" not in [t.name for t in registry2.list_tools()]
        with pytest.raises(PluginError):
            manager.install_from_directory(src)  # already installed

    def test_incompatible_plugin_rejected_and_flagged(self, tmp_path):
        manager = PluginManager(tmp_path / "plugins", app_version="1.6.0")
        bad_src = _write_plugin(tmp_path / "src", name="future", engines=">=99.0.0")
        with pytest.raises(PluginError, match="incompatible"):
            manager.install_from_directory(bad_src)
        # copy manually to simulate pre-existing incompatible plugin
        import shutil
        shutil.copytree(bad_src, manager.plugins_dir / "future")
        entries = manager.discover()
        assert entries[0]["name"] == "future" and entries[0]["compatible"] is False
        assert "requires entelechy" in entries[0]["reason"]
        registry = ToolRegistry(AgentConfig().tools)
        loaded = manager.load_into(registry)
        assert loaded["loaded"] == [] and "future" in loaded["errors"]


class TestMCPBoundary:
    def test_oauth_config_fail_closed_and_header(self, monkeypatch):
        with pytest.raises(ValueError):
            MCPServerConfig.from_oauth("srv", "https://mcp.example.com", token_env="MISSING_TOKEN")
        monkeypatch.setenv("MCP_TOKEN", "tok-123")
        cfg = MCPServerConfig.from_oauth("srv", "https://mcp.example.com", token_env="MCP_TOKEN")
        assert cfg.headers["Authorization"] == "Bearer tok-123"
        assert cfg.transport == TransportType.HTTP

    @pytest.mark.asyncio
    async def test_lazy_tool_discovery_on_demand(self, monkeypatch):
        manager = MCPManager()
        discovered = []

        async def fake_connect(state):
            state.connected = True
            return True

        async def fake_discover(state):
            discovered.append(state.config.name)
            state.tools = [{"name": "echo", "description": "e"}]
            manager._tool_to_server["mcp_srv_echo"] = "srv"

        async def fake_call(state, method, params):
            return {"content": [{"type": "text", "text": "pong"}]}

        monkeypatch.setattr(manager, "_connect_http", fake_connect)
        monkeypatch.setattr(manager, "_discover_tools", fake_discover)
        monkeypatch.setattr(manager, "_jsonrpc_call", fake_call)
        cfg = MCPServerConfig(name="srv", transport=TransportType.HTTP, url="https://mcp.example.com")
        assert await manager.add_server(cfg, lazy=True) is True
        assert discovered == []  # lazy: no eager discovery
        assert manager.servers["srv"].tools == []
        result = await manager.invoke_tool("mcp_srv_echo", {"x": 1}, use_cache=False)
        assert discovered == ["srv"]
        assert result["content"][0]["text"] == "pong"


class TestACPAndSDK:
    @pytest.mark.asyncio
    async def test_acp_protocol_flow(self):
        from entelechy.protocol.acp_server import ACPServer

        async def runner_fn(text: str, session_id: str):
            return {"answer": f"echo:{text}", "run_id": "r1"}

        server = ACPServer(runner_fn=runner_fn, agent_version="1.6.0")
        init = await server.handle_request({"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}})
        assert init["result"]["protocolVersion"] == 1
        assert init["result"]["agentInfo"]["name"] == "entelechy"
        new = await server.handle_request({"jsonrpc": "2.0", "id": 2, "method": "session/new", "params": {"cwd": "/tmp"}})
        sid = new["result"]["sessionId"]
        prompt = await server.handle_request({
            "jsonrpc": "2.0", "id": 3, "method": "session/prompt",
            "params": {"sessionId": sid, "prompt": [{"type": "text", "text": "你好"}]},
        })
        assert prompt["result"]["stopReason"] == "end_turn"
        assert prompt["result"]["answer"] == "echo:你好"
        assert prompt["result"]["metadata"]["run_id"] == "r1"
        unknown_session = await server.handle_request({
            "jsonrpc": "2.0", "id": 4, "method": "session/prompt",
            "params": {"sessionId": "nope", "prompt": [{"type": "text", "text": "x"}]},
        })
        assert unknown_session["error"]["code"] == -32002
        unknown_method = await server.handle_request({"jsonrpc": "2.0", "id": 5, "method": "foo/bar", "params": {}})
        assert unknown_method["error"]["code"] == -32601
        empty_prompt = await server.handle_request({
            "jsonrpc": "2.0", "id": 6, "method": "session/prompt",
            "params": {"sessionId": sid, "prompt": []},
        })
        assert empty_prompt["error"]["code"] == -32602

    def test_sdk_against_api(self, tmp_path, monkeypatch):
        from fastapi.testclient import TestClient

        from entelechy import api_server
        from entelechy.core.run_store import RunStore
        from entelechy.core.session_runtime import NativeSessionRuntime
        from entelechy.sdk import EntelechyClient

        class Registry:
            def to_openai_functions(self, profile=None):
                return []

            def get(self, name):
                return None

        class Executor:
            registry = Registry()
            sandbox = None

            async def execute_tool(self, tool_name, arguments, context=None):
                return ExecutionResult(True, {}, tool_name, None)

        class Gateway:
            async def complete(self, messages, tools=None, **kwargs):
                return ModelResponse(content="sdk-answer")

        cfg = AgentConfig()
        cfg.enable_task_planning = False
        cfg.enable_quality_rubric = False
        runtime = NativeSessionRuntime(
            session_id="sdk", config=cfg, llm=Gateway(), executor=Executor(),
            registry=Registry(), session_workspace=str(tmp_path),
        )
        monkeypatch.setattr(api_server, "_is_loopback_client", lambda r: True)
        monkeypatch.setattr(api_server, "_get_native_runtime", lambda sid, folder="": runtime)
        with TestClient(api_server.create_app()) as client:
            api_server._api_state["run_store"] = RunStore(tmp_path / "sdk.db")
            sdk = EntelechyClient(client=client)
            health = sdk.health()
            assert "status" in health
            version = sdk.version()
            assert version["app"] == "entelechy"
            result = sdk.run_task("通过 SDK 运行", session_id="sdk-sess")
            assert result["answer"] == "sdk-answer"
            cards = sdk.scorecards()
            assert cards["count"] >= 2


class TestAgentskillsCompat:
    def test_install_parse_export_roundtrip(self, tmp_path):
        src = tmp_path / "pkg" / "my-skill"
        src.mkdir(parents=True)
        (src / "SKILL.md").write_text(
            "---\n"
            "name: my-skill\n"
            "description: A test skill for agentskills.io\n"
            "version: 2.0.0\n"
            "license: MIT\n"
            "allowed-tools: file_read, web_search\n"
            "triggers: [report, summary]\n"
            "---\n\n"
            "# Instructions\nDo the thing.\n",
            encoding="utf-8",
        )
        manager = SkillManager(workspace=str(tmp_path / "ws"))
        result = manager.install_agentskills(str(src))
        assert result.success is True, result.message
        spec = manager.load_skill("my-skill")
        assert spec is not None
        assert spec.description == "A test skill for agentskills.io"
        assert spec.version == "2.0.0"
        assert spec.metadata["license"] == "MIT"
        assert "file_read" in spec.tools_required and "web_search" in spec.tools_required

        export_dir = tmp_path / "exported" / "my-skill"
        manager.export_agentskills("my-skill", str(export_dir))
        exported_md = (export_dir / "SKILL.md").read_text(encoding="utf-8")
        assert "license: MIT" in exported_md
        assert "allowed-tools: file_read, web_search" in exported_md
        assert "description: A test skill for agentskills.io" in exported_md

        second = SkillManager(workspace=str(tmp_path / "ws2"))
        assert second.install_agentskills(str(export_dir)).success is True
        assert second.load_skill("my-skill").version == "2.0.0"

    def test_install_agentskills_requires_description(self, tmp_path):
        src = tmp_path / "bad" / "bad-skill"
        src.mkdir(parents=True)
        (src / "SKILL.md").write_text("---\nname: bad-skill\nversion: 1.0.0\n---\nbody\n", encoding="utf-8")
        manager = SkillManager(workspace=str(tmp_path / "ws"))
        result = manager.install_agentskills(str(src))
        assert result.success is False and "description" in result.message
