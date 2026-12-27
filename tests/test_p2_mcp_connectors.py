"""P2-1: MCP 连接器守卫测试（配置存储 / 运行时 / 模型工具 / API）。"""
from __future__ import annotations

import json

import pytest

from entelechy.config import AgentConfig
from entelechy.tools import register_builtin_tools
from entelechy.tools.mcp_manager import MCPServerConfig, TransportType
from entelechy.tools.mcp_runtime import (
    MCPRuntime,
    config_from_dict,
    load_configs,
    save_configs,
)
from entelechy.tools.registry import ToolRegistry


def _registry() -> ToolRegistry:
    cfg = AgentConfig()
    reg = ToolRegistry(cfg.tools)
    register_builtin_tools(reg)
    return reg


class FakeManager:
    """假 MCPManager：只验证运行时的路由与错误处理。"""

    def __init__(self, servers: dict | None = None) -> None:
        self.servers = servers or {}
        self._tool_to_server = {
            f"mcp_{name}_{t['name']}": name for name, state in self.servers.items() for t in state.tools
        }
        self.invocations: list[tuple] = []
        self.refreshed: list[str | None] = []
        self.removed: list[str] = []

    async def add_server(self, config, lazy: bool = False) -> bool:
        return True

    async def remove_server(self, name: str) -> None:
        self.removed.append(name)
        self.servers.pop(name, None)

    async def refresh_tools(self, server_name: str | None = None) -> int:
        self.refreshed.append(server_name)
        return sum(len(s.tools) for s in self.servers.values())

    async def invoke_tool(self, tool_name: str, arguments: dict, use_cache: bool = True):
        self.invocations.append((tool_name, arguments))
        return {"echo": arguments}

    async def close(self) -> None:
        self.servers.clear()


def _state(name: str, tools: list[dict], *, connected: bool = True):
    from entelechy.tools.mcp_manager import MCPServerState

    return MCPServerState(
        config=MCPServerConfig(name=name, transport=TransportType.HTTP, url=f"https://{name}.example/mcp"),
        connected=connected,
        tools=tools,
    )


@pytest.fixture
def runtime(monkeypatch, tmp_path) -> MCPRuntime:
    monkeypatch.setenv("ENTELECHY_MCP_CONFIG", str(tmp_path / "mcp_servers.json"))
    save_configs([{"name": "demo", "transport": "http", "url": "https://demo.example/mcp"}])
    rt = MCPRuntime()
    rt._manager = FakeManager({"demo": _state("demo", [{"name": "echo", "description": "回声"}])})
    rt._loaded = True
    monkeypatch.setattr("entelechy.tools.mcp_runtime._RUNTIME", rt)
    return rt


class TestConfigStore:
    def test_roundtrip_and_transport_inference(self, monkeypatch, tmp_path):
        monkeypatch.setenv("ENTELECHY_MCP_CONFIG", str(tmp_path / "mcp.json"))
        assert load_configs() == []
        save_configs([{"name": "local", "command": "npx", "args": ["-y", "demo-mcp"]}])
        loaded = load_configs()
        assert loaded[0]["name"] == "local"
        cfg = config_from_dict(loaded[0])
        assert cfg.transport == TransportType.STDIO and cfg.command == "npx"
        cfg_http = config_from_dict({"name": "remote", "url": "https://x.example/mcp"})
        assert cfg_http.transport == TransportType.HTTP and cfg_http.url == "https://x.example/mcp"
        assert json.loads((tmp_path / "mcp.json").read_text(encoding="utf-8"))["servers"][0]["name"] == "local"


class TestRuntime:
    @pytest.mark.asyncio
    async def test_list_and_call_tool(self, runtime: MCPRuntime):
        servers = await runtime.list_servers()
        assert servers[0]["name"] == "demo" and servers[0]["tool_count"] == 1
        assert servers[0]["tools"][0]["prefixed"] == "mcp_demo_echo"

        result = await runtime.call_tool("demo", "echo", {"text": "hi"})
        assert result == {"echo": {"text": "hi"}}
        assert runtime._manager.invocations == [("mcp_demo_echo", {"text": "hi"})]

    @pytest.mark.asyncio
    async def test_errors_are_explicit(self, runtime: MCPRuntime):
        with pytest.raises(KeyError):
            await runtime.call_tool("missing", "echo", {})
        with pytest.raises(KeyError):
            await runtime.call_tool("demo", "nope", {})

    @pytest.mark.asyncio
    async def test_remove_server_updates_config(self, runtime: MCPRuntime, tmp_path):
        assert await runtime.remove_server("demo") is True
        assert load_configs() == []
        assert runtime._manager.removed == ["demo"]


class TestModelTools:
    def test_mcp_tools_registered_in_core(self):
        reg = _registry()
        core = {t.name for t in reg.list_tools(profile="core")}
        assert {"mcp_list_tools", "mcp_call_tool"} <= core
        assert reg.get("mcp_list_tools").read_only is True
        assert reg.get("mcp_call_tool").read_only is False
        assert reg.get("mcp_call_tool").metadata_complete is True

    @pytest.mark.asyncio
    async def test_list_tools_tool(self, runtime: MCPRuntime):
        reg = _registry()
        out = await reg.execute("mcp_list_tools", {})
        assert out["success"] is True
        result = out["result"]
        assert result["success"] is True
        assert result["servers"] == [
            {"name": "demo", "transport": "http", "connected": True, "tool_count": 1}
        ]
        assert result["tools"] == [{"server": "demo", "tool": "echo", "description": "回声"}]

    @pytest.mark.asyncio
    async def test_call_tool_tool_success_and_error(self, runtime: MCPRuntime):
        reg = _registry()
        ok = await reg.execute("mcp_call_tool", {"server": "demo", "tool": "echo", "arguments": {"n": 1}})
        assert ok["result"]["success"] is True
        assert ok["result"]["result"] == {"echo": {"n": 1}}

        bad = await reg.execute("mcp_call_tool", {"server": "demo", "tool": "nope"})
        assert bad["result"]["success"] is False and "nope" in bad["result"]["error"]

        missing = await reg.execute("mcp_call_tool", {"server": "", "tool": ""})
        assert missing["result"]["success"] is False


class TestApi:
    def test_mcp_endpoints(self, runtime: MCPRuntime):
        from fastapi.testclient import TestClient

        from entelechy import api_server

        previous = api_server._api_state.get("config")
        api_server._api_state["config"] = AgentConfig()
        try:
            client = TestClient(api_server.create_app())
            resp = client.get("/mcp/servers")
            assert resp.status_code == 200
            assert resp.json()["servers"][0]["name"] == "demo"

            called = client.post("/mcp/call", json={"server": "demo", "tool": "echo", "arguments": {"a": 1}})
            assert called.status_code == 200 and called.json()["result"] == {"echo": {"a": 1}}

            assert client.post("/mcp/call", json={"server": "demo"}).status_code == 400
            assert client.post("/mcp/call", json={"server": "x", "tool": "y"}).status_code == 404
        finally:
            if previous is None:
                api_server._api_state.pop("config", None)
            else:
                api_server._api_state["config"] = previous


class TestHttpIntegration:
    """真实 HTTP JSON-RPC MCP 服务器（本地线程）→ 运行时 → 工具 全链路。"""

    @pytest.mark.asyncio
    async def test_add_list_and_call_over_http(self, monkeypatch, tmp_path):
        import threading
        from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args):  # noqa: D401 - 静默日志
                return

            def do_POST(self):  # noqa: N802
                length = int(self.headers.get("Content-Length") or 0)
                req = json.loads(self.rfile.read(length) or b"{}")
                method = req.get("method", "")
                params = req.get("params") or {}
                if method == "initialize":
                    result = {"protocolVersion": "2024-11-05", "capabilities": {}, "serverInfo": {"name": "fake"}}
                elif method == "tools/list":
                    result = {
                        "tools": [
                            {
                                "name": "add",
                                "description": "add two numbers",
                                "inputSchema": {
                                    "type": "object",
                                    "properties": {"a": {"type": "number"}, "b": {"type": "number"}},
                                },
                            }
                        ]
                    }
                elif method == "tools/call":
                    args = params.get("arguments") or {}
                    result = {"content": [{"type": "text", "text": str(args.get("a", 0) + args.get("b", 0))}]}
                else:
                    result = {}
                body = json.dumps({"jsonrpc": "2.0", "id": req.get("id"), "result": result}).encode("utf-8")
                self.send_response(200)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(body)))
                self.end_headers()
                self.wfile.write(body)

        server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        monkeypatch.setenv("ENTELECHY_MCP_CONFIG", str(tmp_path / "mcp.json"))
        rt = MCPRuntime()
        try:
            added = await rt.add_server(
                {"name": "local-http", "transport": "http", "url": f"http://127.0.0.1:{server.server_port}"}
            )
            assert added["connected"] is True
            servers = await rt.list_servers()
            assert servers[0]["name"] == "local-http"
            assert servers[0]["tool_count"] == 1
            assert servers[0]["tools"][0]["prefixed"] == "mcp_local-http_add"

            result = await rt.call_tool("local-http", "add", {"a": 2, "b": 3})
            assert result["content"][0]["text"] == "5"
            assert load_configs()[0]["name"] == "local-http"
        finally:
            await rt.close()
            server.shutdown()
            server.server_close()
