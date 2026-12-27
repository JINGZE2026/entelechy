"""P2-1: MCP 连接器运行时（配置存储 + 连接管理 + 模型可见工具的后端）。

- 配置文件：``~/.config/entelechy/mcp_servers.json``（可用 ``ENTELECHY_MCP_CONFIG`` 覆盖）
- 模型工具：``mcp_list_tools`` / ``mcp_call_tool``（在 ``entelechy/tools/__init__.py`` 注册）
- 能力中心 / API：``list_servers`` / ``add_server`` / ``remove_server`` / ``refresh`` / ``call_tool``
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
from pathlib import Path
from typing import Any

from entelechy.tools.mcp_manager import MCPManager, MCPServerConfig, TransportType

logger = logging.getLogger(__name__)

_RUNTIME: "MCPRuntime | None" = None


def config_path() -> Path:
    """MCP 服务器配置文件路径。"""
    override = os.environ.get("ENTELECHY_MCP_CONFIG", "").strip()
    if override:
        return Path(override).expanduser()
    from entelechy.config import get_config_dir

    return get_config_dir() / "mcp_servers.json"


def load_configs() -> list[dict[str, Any]]:
    path = config_path()
    if not path.is_file():
        return []
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except Exception as exc:
        logger.warning("读取 MCP 配置失败：%s", exc)
        return []
    servers = data.get("servers") if isinstance(data, dict) else data
    return [s for s in (servers or []) if isinstance(s, dict) and s.get("name")]


def save_configs(servers: list[dict[str, Any]]) -> None:
    path = config_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps({"servers": servers}, ensure_ascii=False, indent=2), encoding="utf-8")


def config_from_dict(raw: dict[str, Any]) -> MCPServerConfig:
    """把 JSON 配置转成 ``MCPServerConfig``（缺省 transport 时按 url/command 推断）。"""
    transport_raw = str(raw.get("transport") or "").strip().lower()
    if not transport_raw:
        transport_raw = "stdio" if raw.get("command") else "http"
    transport = TransportType(transport_raw)
    return MCPServerConfig(
        name=str(raw["name"]).strip(),
        transport=transport,
        url=(str(raw["url"]).strip() or None) if raw.get("url") else None,
        command=(str(raw["command"]).strip() or None) if raw.get("command") else None,
        args=[str(a) for a in (raw.get("args") or [])],
        env={str(k): str(v) for k, v in (raw.get("env") or {}).items()},
        headers={str(k): str(v) for k, v in (raw.get("headers") or {}).items()},
        oauth=(raw.get("oauth") if isinstance(raw.get("oauth"), dict) else None),
        timeout=float(raw.get("timeout") or 30.0),
    )


def config_to_dict(cfg: MCPServerConfig) -> dict[str, Any]:
    data: dict[str, Any] = {"name": cfg.name, "transport": cfg.transport.value}
    if cfg.url:
        data["url"] = cfg.url
    if cfg.command:
        data["command"] = cfg.command
    if cfg.args:
        data["args"] = list(cfg.args)
    if cfg.headers:
        data["headers"] = dict(cfg.headers)
    if cfg.env:
        data["env"] = dict(cfg.env)
    if cfg.oauth:
        data["oauth"] = dict(cfg.oauth)
    if cfg.timeout and cfg.timeout != 30.0:
        data["timeout"] = cfg.timeout
    return data


class MCPRuntime:
    """进程级 MCP 连接器运行时：懒加载配置、按需连接、转发调用。"""

    def __init__(self) -> None:
        self._manager: MCPManager | None = None
        self._lock = asyncio.Lock()
        self._loaded = False

    def manager(self) -> MCPManager:
        if self._manager is None:
            self._manager = MCPManager()
        return self._manager

    async def _ensure_loaded(self) -> MCPManager:
        async with self._lock:
            mgr = self.manager()
            if not self._loaded:
                self._loaded = True
                for raw in load_configs():
                    try:
                        await mgr.add_server(config_from_dict(raw), lazy=False)
                    except Exception as exc:
                        logger.warning("MCP 服务器 '%s' 初始化失败：%s", raw.get("name"), exc)
            return mgr

    async def list_servers(self) -> list[dict[str, Any]]:
        mgr = await self._ensure_loaded()
        configured = {c["name"] for c in load_configs()}
        out: list[dict[str, Any]] = []
        for name, state in mgr.servers.items():
            out.append(
                {
                    "name": name,
                    "transport": state.config.transport.value,
                    "url": state.config.url or "",
                    "connected": bool(state.connected),
                    "tool_count": len(state.tools),
                    "configured": name in configured,
                    "tools": [
                        {
                            "name": str(t.get("name") or ""),
                            "prefixed": f"mcp_{name}_{t.get('name', '')}",
                            "description": str(t.get("description") or ""),
                        }
                        for t in state.tools
                        if t.get("name")
                    ],
                }
            )
        return out

    async def list_tools(self, server: str = "") -> list[dict[str, Any]]:
        servers = await self.list_servers()
        if server:
            servers = [s for s in servers if s["name"] == server]
        tools: list[dict[str, Any]] = []
        for s in servers:
            for t in s["tools"]:
                tools.append({**t, "server": s["name"], "connected": s["connected"]})
        return tools

    async def add_server(self, raw: dict[str, Any]) -> dict[str, Any]:
        name = str((raw or {}).get("name") or "").strip()
        if not name:
            raise ValueError("name is required")
        cfg = config_from_dict({**raw, "name": name})
        servers = [s for s in load_configs() if s.get("name") != name]
        servers.append(config_to_dict(cfg))
        save_configs(servers)
        mgr = await self._ensure_loaded()
        if name in mgr.servers:
            await mgr.remove_server(name)
        connected = await mgr.add_server(cfg, lazy=False)
        status = next((s for s in await self.list_servers() if s["name"] == name), None)
        return {"name": name, "connected": bool(connected), "server": status}

    async def remove_server(self, name: str) -> bool:
        save_configs([s for s in load_configs() if s.get("name") != name])
        mgr = await self._ensure_loaded()
        if name in mgr.servers:
            await mgr.remove_server(name)
            return True
        return False

    async def start_oauth(self, server: str, *, redirect_uri: str = "") -> dict[str, Any]:
        from entelechy.tools import mcp_oauth

        raw = next((s for s in load_configs() if s.get("name") == server), None)
        if raw is None:
            raise KeyError(f"MCP server '{server}' not configured")
        oauth = raw.get("oauth") if isinstance(raw.get("oauth"), dict) else None
        return mcp_oauth.start_flow(server, oauth or {}, redirect_uri=redirect_uri)

    async def oauth_status(self, server: str) -> dict[str, Any]:
        from entelechy.tools import mcp_oauth

        raw = next((s for s in load_configs() if s.get("name") == server), None)
        return {
            **mcp_oauth.oauth_status(server),
            "configured": raw is not None,
            "oauth_configured": bool(raw and isinstance(raw.get("oauth"), dict)),
        }

    async def complete_oauth(self, server: str, code: str, state: str) -> dict[str, Any]:
        from entelechy.tools import mcp_oauth

        stored = await mcp_oauth.exchange_code(server, code, state)
        raw = next((s for s in load_configs() if s.get("name") == server), None)
        connected = False
        if raw is not None:
            mgr = await self._ensure_loaded()
            if server in mgr.servers:
                await mgr.remove_server(server)
            try:
                connected = await mgr.add_server(config_from_dict(raw), lazy=False)
            except Exception as exc:  # noqa: BLE001
                logger.warning("MCP server '%s' reconnect after OAuth failed: %s", server, exc)
        return {
            "ok": True,
            "server": server,
            "connected": connected,
            "expires_at": stored.get("expires_at"),
            **mcp_oauth.oauth_status(server),
        }

    async def refresh_oauth(self, server: str) -> dict[str, Any]:
        from entelechy.tools import mcp_oauth

        raw = next((s for s in load_configs() if s.get("name") == server), None)
        if raw is None:
            raise KeyError(f"MCP server '{server}' not configured")
        oauth = raw.get("oauth") if isinstance(raw.get("oauth"), dict) else None
        stored = await mcp_oauth.refresh_access_token(server, oauth)
        mgr = await self._ensure_loaded()
        state = mgr.servers.get(server)
        if state is not None and state.config.oauth:
            state.config.oauth = dict(oauth or {})
            if state.client is not None:
                state.client.headers.update(
                    await mgr._headers_for(state)
                )
        return {"ok": True, "server": server, "expires_at": stored.get("expires_at"), **mcp_oauth.oauth_status(server)}

    async def refresh(self, server: str = "") -> int:
        mgr = await self._ensure_loaded()
        return await mgr.refresh_tools(server or None)

    async def call_tool(self, server: str, tool: str, arguments: dict[str, Any] | None = None) -> Any:
        mgr = await self._ensure_loaded()
        if server not in mgr.servers:
            raise KeyError(f"MCP server '{server}' not configured")
        state = mgr.servers[server]
        if not state.connected:
            raise ConnectionError(f"MCP server '{server}' not connected")
        if not state.tools:
            await mgr.refresh_tools(server)
        prefixed = tool if tool.startswith(f"mcp_{server}_") else f"mcp_{server}_{tool}"
        if prefixed not in mgr._tool_to_server:
            raise KeyError(f"MCP tool '{tool}' not found on server '{server}'")
        return await mgr.invoke_tool(prefixed, arguments or {})

    async def close(self) -> None:
        if self._manager is not None:
            await self._manager.close()
            self._manager = None
        self._loaded = False


def get_runtime() -> MCPRuntime:
    global _RUNTIME
    if _RUNTIME is None:
        _RUNTIME = MCPRuntime()
    return _RUNTIME


def reset_runtime() -> None:
    """测试用：丢弃进程级运行时（不关闭连接，调用方自行 close）。"""
    global _RUNTIME
    _RUNTIME = None
