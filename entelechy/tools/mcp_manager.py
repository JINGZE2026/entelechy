"""MCP Manager - Multi-server MCP protocol orchestration.

Manages multiple MCP server connections with different transports (HTTP, SSE, stdio),
auto-reconnection, tool caching, and lifecycle management. Provides a unified
interface for discovering and invoking tools across all connected servers.
"""
from __future__ import annotations

import asyncio
import json
import logging
import subprocess
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable

import httpx

from entelechy.tools import mcp_oauth
from entelechy.tools.registry import ToolRegistry, ToolSpec

logger = logging.getLogger(__name__)


class TransportType(str, Enum):
    """Supported MCP transport types."""
    HTTP = "http"
    SSE = "sse"
    STDIO = "stdio"


@dataclass
class MCPServerConfig:
    """Configuration for a single MCP server."""
    name: str
    transport: TransportType
    url: str | None = None  # For HTTP/SSE
    command: str | None = None  # For stdio
    args: list[str] = field(default_factory=list)  # For stdio
    env: dict[str, str] = field(default_factory=dict)
    headers: dict[str, str] = field(default_factory=dict)
    oauth: dict[str, Any] | None = None
    timeout: float = 30.0
    max_retries: int = 3
    retry_delay: float = 5.0
    auto_reconnect: bool = True

    @classmethod
    def from_oauth(
        cls,
        name: str,
        url: str,
        *,
        token: str = "",
        token_env: str = "",
        transport: "TransportType" = TransportType.HTTP,
        extra_headers: dict[str, str] | None = None,
        timeout: float = 30.0,
    ) -> "MCPServerConfig":
        """Build a config for an OAuth-protected MCP server (Bearer header).

        P1-5: fail-closed — if no token is available (arg or env var) raise
        instead of connecting without credentials.
        """
        import os

        resolved = str(token or "").strip()
        if not resolved and token_env:
            resolved = str(os.environ.get(token_env) or "").strip()
        if not resolved:
            raise ValueError(
                f"OAuth token required for MCP server '{name}' (pass token or set {token_env or 'token_env'})"
            )
        headers = dict(extra_headers or {})
        headers["Authorization"] = f"Bearer {resolved}"
        return cls(
            name=name,
            transport=transport,
            url=url,
            headers=headers,
            timeout=timeout,
        )


@dataclass
class MCPServerState:
    """Runtime state of an MCP server connection."""
    config: MCPServerConfig
    connected: bool = False
    tools: list[dict] = field(default_factory=list)
    last_ping: float = 0.0
    failure_count: int = 0
    last_failure: float = 0.0
    process: subprocess.Popen | None = None  # For stdio transport
    client: httpx.AsyncClient | None = None  # For HTTP/SSE transport
    # P1-5: on-demand tool loading (skip discovery until first invoke/refresh)
    lazy_tools: bool = False


class MCPToolCache:
    """LRU cache for MCP tool invocation results."""

    def __init__(self, max_size: int = 256, ttl: float = 300.0) -> None:
        self._max_size = max_size
        self._ttl = ttl
        self._cache: dict[str, tuple[Any, float]] = {}

    def get(self, server: str, tool: str, args: dict) -> Any | None:
        key = f"{server}:{tool}:{json.dumps(args, sort_keys=True, default=str)}"
        if key in self._cache:
            value, ts = self._cache[key]
            if time.time() - ts < self._ttl:
                return value
            del self._cache[key]
        return None

    def set(self, server: str, tool: str, args: dict, result: Any) -> None:
        key = f"{server}:{tool}:{json.dumps(args, sort_keys=True, default=str)}"
        if len(self._cache) >= self._max_size:
            oldest = min(self._cache, key=lambda k: self._cache[k][1])
            del self._cache[oldest]
        self._cache[key] = (result, time.time())

    def invalidate(self, server: str | None = None) -> None:
        if server is None:
            self._cache.clear()
        else:
            keys_to_del = [k for k in self._cache if k.startswith(f"{server}:")]
            for k in keys_to_del:
                del self._cache[k]

    @property
    def size(self) -> int:
        return len(self._cache)


class MCPManager:
    """Multi-server MCP protocol manager.

    Features:
    - Connect to multiple MCP servers with different transports
    - Auto-discover and register tools into ToolRegistry
    - Stdio transport: launch subprocess MCP servers
    - SSE transport: Server-Sent Events for streaming responses
    - HTTP transport: standard JSON-RPC over HTTP
    - Auto-reconnection with exponential backoff
    - Tool result caching with TTL
    - Health monitoring and ping
    - Graceful shutdown of all connections
    """

    def __init__(
        self,
        tool_registry: ToolRegistry | None = None,
        cache_ttl: float = 300.0,
        cache_max: int = 256,
    ) -> None:
        self._servers: dict[str, MCPServerState] = {}
        self._registry = tool_registry
        self._cache = MCPToolCache(max_size=cache_max, ttl=cache_ttl)
        self._tool_to_server: dict[str, str] = {}  # tool_name -> server_name
        self._lock = asyncio.Lock()
        self._shutdown = False

    # ------------------------------------------------------------------
    # Server management
    # ------------------------------------------------------------------

    async def add_server(self, config: MCPServerConfig, *, lazy: bool = False) -> bool:
        """Add and connect to an MCP server. Returns True on success.

        ``lazy=True`` defers tool discovery until first invoke/refresh (P1-5).
        """
        if config.name in self._servers:
            logger.warning("MCP server '%s' already exists", config.name)
            return False

        state = MCPServerState(config=config, lazy_tools=bool(lazy))
        self._servers[config.name] = state

        connected = await self._connect_server(state)
        if connected:
            logger.info("MCP server '%s' connected (%s)", config.name, config.transport.value)
        else:
            logger.warning("MCP server '%s' connection failed", config.name)
        return connected

    async def remove_server(self, name: str) -> None:
        """Disconnect and remove an MCP server."""
        state = self._servers.pop(name, None)
        if state is None:
            return
        await self._disconnect_server(state)
        # Remove registered tools
        tools_to_remove = [
            t for t, s in self._tool_to_server.items() if s == name
        ]
        for tool_name in tools_to_remove:
            del self._tool_to_server[tool_name]
            if self._registry:
                try:
                    self._registry.unregister(tool_name)
                except Exception:
                    pass
        self._cache.invalidate(server=name)
        logger.info("MCP server '%s' removed", name)

    async def _connect_server(self, state: MCPServerState) -> bool:
        """Connect to a server based on its transport type."""
        try:
            if state.config.transport == TransportType.STDIO:
                return await self._connect_stdio(state)
            elif state.config.transport == TransportType.SSE:
                return await self._connect_sse(state)
            else:
                return await self._connect_http(state)
        except Exception as e:
            logger.error("Connection error for '%s': %s", state.config.name, e)
            state.failure_count += 1
            state.last_failure = time.time()
            return False

    async def _headers_for(
        self, state: MCPServerState, extra: dict[str, str] | None = None
    ) -> dict[str, str]:
        headers = dict(state.config.headers)
        if state.config.oauth:
            headers = await mcp_oauth.auth_headers(
                state.config.name, headers, state.config.oauth
            )
        if extra:
            headers.update(extra)
        return headers

    async def _connect_http(self, state: MCPServerState) -> bool:
        """Connect via HTTP JSON-RPC."""
        if not state.config.url:
            raise ValueError(f"HTTP transport requires url for '{state.config.name}'")
        state.client = httpx.AsyncClient(
            base_url=state.config.url,
            timeout=state.config.timeout,
            headers=await self._headers_for(state),
        )
        result = await self._jsonrpc_call(state, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "entelechy-mcp", "version": "2.0.0"},
        })
        if result is not None:
            state.connected = True
            state.last_ping = time.time()
            if not getattr(state, "lazy_tools", False):
                await self._discover_tools(state)
            return True
        return False

    async def _connect_sse(self, state: MCPServerState) -> bool:
        """Connect via Server-Sent Events.

        SSE transport uses HTTP POST for requests and receives
        responses via SSE stream. We establish the client and
        verify with initialize, similar to HTTP.
        """
        if not state.config.url:
            raise ValueError(f"SSE transport requires url for '{state.config.name}'")
        state.client = httpx.AsyncClient(
            base_url=state.config.url,
            timeout=state.config.timeout,
            headers=await self._headers_for(state, {"Accept": "text/event-stream"}),
        )
        result = await self._jsonrpc_call(state, "initialize", {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {"name": "entelechy-mcp", "version": "2.0.0"},
        })
        if result is not None:
            state.connected = True
            state.last_ping = time.time()
            if not getattr(state, "lazy_tools", False):
                await self._discover_tools(state)
            return True
        return False

    async def _connect_stdio(self, state: MCPServerState) -> bool:
        """Connect via stdio subprocess.

        Launches the MCP server as a subprocess and communicates
        via stdin/stdout using JSON-RPC.
        """
        if not state.config.command:
            raise ValueError(f"Stdio transport requires command for '{state.config.name}'")

        import os
        env = {**os.environ, **state.config.env}
        try:
            state.process = subprocess.Popen(
                [state.config.command, *state.config.args],
                stdin=subprocess.PIPE,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                env=env,
            )
            result = await self._stdio_call(state, "initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "entelechy-mcp", "version": "2.0.0"},
            })
            if result is not None:
                state.connected = True
                state.last_ping = time.time()
                if not getattr(state, "lazy_tools", False):
                    await self._discover_tools(state)
                return True
        except Exception as e:
            logger.error("Stdio connect failed for '%s': %s", state.config.name, e)
            if state.process:
                state.process.kill()
                state.process = None
        return False

    async def _disconnect_server(self, state: MCPServerState) -> None:
        """Gracefully disconnect from a server."""
        state.connected = False
        if state.process is not None:
            try:
                state.process.terminate()
                state.process.wait(timeout=5)
            except Exception:
                state.process.kill()
            state.process = None
        if state.client is not None:
            try:
                await state.client.aclose()
            except Exception:
                pass
            state.client = None

    # ------------------------------------------------------------------
    # JSON-RPC communication
    # ------------------------------------------------------------------

    async def _jsonrpc_call(
        self, state: MCPServerState, method: str, params: dict | None = None
    ) -> Any:
        """Make a JSON-RPC 2.0 call over HTTP/SSE."""
        if state.client is None:
            return None
        request_id = id(state) ^ int(time.time() * 1000) % (2**31)
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params or {},
        }
        for attempt in range(state.config.max_retries):
            try:
                resp = await state.client.post("/jsonrpc", json=payload)
                resp.raise_for_status()
                data = resp.json()
                if "error" in data:
                    logger.warning(
                        "JSON-RPC error from '%s': %s",
                        state.config.name, data["error"]
                    )
                    return None
                return data.get("result")
            except Exception as e:
                if attempt < state.config.max_retries - 1:
                    delay = state.config.retry_delay * (2 ** attempt)
                    logger.warning(
                        "Retry %d/%d for '%s.%s': %s",
                        attempt + 1, state.config.max_retries,
                        state.config.name, method, e,
                    )
                    await asyncio.sleep(delay)
                else:
                    logger.error(
                        "All retries exhausted for '%s.%s'",
                        state.config.name, method,
                    )
        return None

    async def _stdio_call(
        self, state: MCPServerState, method: str, params: dict | None = None
    ) -> Any:
        """Make a JSON-RPC 2.0 call over stdio."""
        if state.process is None or state.process.stdin is None:
            return None
        request_id = id(state) ^ int(time.time() * 1000) % (2**31)
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params or {},
        }
        try:
            msg = json.dumps(payload) + "\n"
            state.process.stdin.write(msg.encode())
            state.process.stdin.flush()
            # Read response with timeout
            loop = asyncio.get_event_loop()
            response_line = await asyncio.wait_for(
                loop.run_in_executor(None, state.process.stdout.readline),
                timeout=state.config.timeout,
            )
            if not response_line:
                return None
            data = json.loads(response_line)
            if "error" in data:
                logger.warning("Stdio RPC error from '%s': %s", state.config.name, data["error"])
                return None
            return data.get("result")
        except asyncio.TimeoutError:
            logger.warning("Stdio call timeout for '%s.%s'", state.config.name, method)
            return None
        except Exception as e:
            logger.error("Stdio call error for '%s.%s': %s", state.config.name, method, e)
            return None

    # ------------------------------------------------------------------
    # Tool discovery and invocation
    # ------------------------------------------------------------------

    async def _discover_tools(self, state: MCPServerState) -> None:
        """Discover tools from a connected server and register them."""
        if state.config.transport == TransportType.STDIO:
            result = await self._stdio_call(state, "tools/list", {})
        else:
            result = await self._jsonrpc_call(state, "tools/list", {})
        if result is None:
            return
        tools = result.get("tools", [])
        state.tools = tools
        # P2-1：无论是否挂 ToolRegistry 都要维护 tool -> server 映射
        # （mcp_call_tool 走 invoke_tool 时需要它来路由）。
        for tool_def in tools:
            tool_name = tool_def.get("name", "")
            if not tool_name:
                continue
            prefixed_name = f"mcp_{state.config.name}_{tool_name}"
            self._tool_to_server[prefixed_name] = state.config.name
            if not self._registry:
                continue

            async def _handler(_tool: str = prefixed_name, **kwargs: Any) -> Any:
                kwargs.pop("context", None)
                return await self.invoke_tool(_tool, kwargs)

            spec = ToolSpec(
                name=prefixed_name,
                description=tool_def.get("description", ""),
                parameters=tool_def.get("inputSchema", {}),
                handler=_handler,
                source="mcp",
                category="mcp",
            )
            try:
                self._registry.register_spec(spec)
            except Exception as e:
                logger.warning("Failed to register MCP tool '%s': %s", prefixed_name, e)
        logger.info(
            "Discovered %d tools from '%s'",
            len(tools), state.config.name,
        )

    async def refresh_tools(self, server_name: str | None = None) -> int:
        """Refresh tool list from one or all servers. Returns total tools found."""
        total = 0
        targets = (
            {server_name: self._servers[server_name]}
            if server_name and server_name in self._servers
            else self._servers
        )
        for name, state in targets.items():
            if state.connected:
                await self._discover_tools(state)
                total += len(state.tools)
        return total

    async def invoke_tool(
        self,
        tool_name: str,
        arguments: dict[str, Any],
        use_cache: bool = True,
    ) -> Any:
        """Invoke an MCP tool by name.

        Looks up which server owns the tool, routes the call,
        and optionally caches the result.
        """
        # P1-5 on-demand loading: discover lazy servers only when needed.
        server_name = self._tool_to_server.get(tool_name)
        if not server_name:
            for lazy_state in self._servers.values():
                if lazy_state.connected and lazy_state.lazy_tools and not lazy_state.tools:
                    await self._discover_tools(lazy_state)
            server_name = self._tool_to_server.get(tool_name)

        # Check cache
        if use_cache and server_name:
            cached = self._cache.get(server_name, tool_name, arguments)
            if cached is not None:
                logger.debug("Cache hit for tool '%s'", tool_name)
                return cached

        # Find server
        if not server_name or server_name not in self._servers:
            raise KeyError(f"Tool '{tool_name}' not found in any MCP server")
        state = self._servers[server_name]
        if not state.connected:
            # Try reconnect
            reconnected = await self._try_reconnect(state)
            if not reconnected:
                raise ConnectionError(f"MCP server '{server_name}' not connected")

        # Refresh OAuth headers (auto-refresh near expiry) before each call.
        if state.config.oauth and state.client is not None:
            try:
                state.client.headers.update(await self._headers_for(state))
            except mcp_oauth.MCPOAuthError:
                raise
            except Exception as exc:  # noqa: BLE001
                logger.warning("MCP OAuth header refresh failed for '%s': %s", server_name, exc)

        # Strip prefix to get original tool name
        original_name = tool_name.removeprefix(f"mcp_{server_name}_")
        params = {"name": original_name, "arguments": arguments}

        # Call
        if state.config.transport == TransportType.STDIO:
            result = await self._stdio_call(state, "tools/call", params)
        else:
            result = await self._jsonrpc_call(state, "tools/call", params)

        # Cache result
        if use_cache and result is not None:
            self._cache.set(server_name, tool_name, arguments, result)

        return result

    # ------------------------------------------------------------------
    # Health and reconnection
    # ------------------------------------------------------------------

    async def _try_reconnect(self, state: MCPServerState) -> bool:
        """Attempt to reconnect a failed server with backoff."""
        if not state.config.auto_reconnect:
            return False
        now = time.time()
        backoff = min(
            state.config.retry_delay * (2 ** state.failure_count),
            60.0,
        )
        if now - state.last_failure < backoff:
            return False  # Still in cooldown
        logger.info("Attempting reconnect for '%s'...", state.config.name)
        await self._disconnect_server(state)
        connected = await self._connect_server(state)
        if connected:
            state.failure_count = 0
        return connected

    async def ping(self, server_name: str | None = None) -> dict[str, bool]:
        """Ping one or all servers. Returns {name: alive}."""
        results = {}
        targets = (
            {server_name: self._servers[server_name]}
            if server_name and server_name in self._servers
            else self._servers
        )
        for name, state in targets.items():
            if not state.connected:
                results[name] = False
                continue
            try:
                if state.config.transport == TransportType.STDIO:
                    r = await self._stdio_call(state, "ping", {})
                else:
                    r = await self._jsonrpc_call(state, "ping", {})
                alive = r is not None
                state.last_ping = time.time() if alive else state.last_ping
                results[name] = alive
                if not alive:
                    state.failure_count += 1
                    state.last_failure = time.time()
            except Exception:
                results[name] = False
                state.failure_count += 1
                state.last_failure = time.time()
        return results

    # ------------------------------------------------------------------
    # Status and info
    # ------------------------------------------------------------------

    @property
    def servers(self) -> dict[str, MCPServerState]:
        return dict(self._servers)

    @property
    def connected_servers(self) -> list[str]:
        return [n for n, s in self._servers.items() if s.connected]

    @property
    def all_tools(self) -> dict[str, list[dict]]:
        """Returns {server_name: [tool_defs]}."""
        return {n: s.tools for n, s in self._servers.items() if s.connected}

    def get_status(self) -> dict[str, Any]:
        """Get manager status summary."""
        return {
            "total_servers": len(self._servers),
            "connected_servers": len(self.connected_servers),
            "total_tools": sum(len(s.tools) for s in self._servers.values()),
            "cache_size": self._cache.size,
            "servers": {
                n: {
                    "transport": s.config.transport.value,
                    "connected": s.connected,
                    "tool_count": len(s.tools),
                    "failures": s.failure_count,
                    "last_ping": s.last_ping,
                }
                for n, s in self._servers.items()
            },
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------

    async def close(self) -> None:
        """Gracefully close all server connections."""
        self._shutdown = True
        for state in self._servers.values():
            await self._disconnect_server(state)
        self._servers.clear()
        self._tool_to_server.clear()
        self._cache.invalidate()
        logger.info("MCPManager closed")
