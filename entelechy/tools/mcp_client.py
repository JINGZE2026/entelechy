"""MCP client for discovering and invoking external tool servers.

Supports JSON-RPC over HTTP transport for Model Context Protocol (MCP).
Can auto-register discovered tools into the Entelechy ToolRegistry.
"""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import httpx

from entelechy.tools.registry import ToolRegistry, ToolSpec

logger = logging.getLogger(__name__)


class MCPClient:
    """HTTP-based client for Model Context Protocol (MCP) servers.

    Features:
    - Auto-discover tools from MCP server via tools/list
    - Auto-register discovered tools into ToolRegistry
    - Health check / ping
    - Connection lifecycle management
    - Retry with exponential backoff
    """

    def __init__(self, server_url: str, server_name: str | None = None) -> None:
        self.server_url = server_url.rstrip("/")
        self.server_name = server_name or self.server_url.split("//")[-1].split("/")[0]
        self._client: httpx.AsyncClient | None = None
        self._connected: bool = False
        self._registered_tools: list[str] = []  # Track which tools we registered
        self._tools_cache: list[dict] = []  # Cache of discovered tools
        self._max_retries: int = 2

    async def connect(self, timeout: float = 10.0) -> bool:
        """Initialize the HTTP client and verify server is reachable.

        Returns True if connection succeeded, False otherwise.
        """
        try:
            self._client = httpx.AsyncClient(
                base_url=self.server_url,
                timeout=timeout,
            )
            # Try a lightweight ping via initialize
            result = await self._request("initialize", {
                "protocolVersion": "2024-11-05",
                "capabilities": {},
                "clientInfo": {"name": "entelechy", "version": "0.1.0"},
            })
            if result is not None:
                self._connected = True
                logger.info("MCP server connected: %s", self.server_name)
                # Cache available tools
                await self.refresh_tools()
                return True
            return False
        except Exception as exc:
            logger.warning("MCP server connection failed (%s): %s", self.server_name, exc)
            self._connected = False
            return False

    @property
    def is_connected(self) -> bool:
        return self._connected and self._client is not None

    async def refresh_tools(self) -> list[dict]:
        """Refresh the cached list of tools from the MCP server."""
        try:
            tools = await self.list_tools()
            self._tools_cache = tools
            return tools
        except Exception as exc:
            logger.warning("Failed to refresh MCP tools: %s", exc)
            return self._tools_cache

    async def list_tools(self) -> list[dict]:
        """Discover tools exposed by the MCP server."""
        if self._client is None:
            raise RuntimeError("MCPClient not connected. Call connect() first.")

        result = await self._request("tools/list", {})
        if result is None:
            return []
        return result.get("tools", [])

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict:
        """Invoke a tool on the MCP server."""
        if self._client is None:
            raise RuntimeError("MCPClient not connected. Call connect() first.")

        result = await self._request("tools/call", {
            "name": tool_name,
            "arguments": arguments,
        })
        if result is None:
            return {
                "success": False,
                "result": None,
                "error": "MCP request failed (no response)",
            }

        # Check for MCP-level errors
        if isinstance(result, dict) and "error" in result:
            return {
                "success": False,
                "result": None,
                "error": f"MCP error: {result['error']}",
            }

        # Extract content from MCP response format
        content = result.get("content", result)
        is_error = result.get("isError", False)

        if is_error:
            error_text = ""
            if isinstance(content, list):
                for item in content:
                    if isinstance(item, dict) and item.get("type") == "text":
                        error_text += item.get("text", "")
            return {
                "success": False,
                "result": None,
                "error": error_text or "MCP tool returned error",
            }

        return {
            "success": True,
            "result": content,
            "error": None,
        }

    async def register_tools(self, registry: ToolRegistry) -> list[str]:
        """Discover tools from MCP server and register them in the ToolRegistry.

        Returns list of registered tool names.
        """
        if not self.is_connected:
            logger.warning("Cannot register MCP tools: not connected to %s", self.server_name)
            return []

        tools = await self.refresh_tools()
        registered = []

        for tool_def in tools:
            try:
                name = tool_def.get("name", "")
                description = tool_def.get("description", f"MCP tool: {name}")
                input_schema = tool_def.get("inputSchema", {"type": "object", "properties": {}})

                # Create a closure to capture the tool name
                mcp_client = self

                async def _make_handler(t_name: str):
                    async def _handler(**kwargs):
                        ctx = kwargs.pop("context", None)
                        return await mcp_client.call_tool(t_name, kwargs)
                    return _handler

                handler = await _make_handler(name)

                spec = ToolSpec(
                    name=f"mcp_{name}",  # Prefix to avoid collisions
                    description=description,
                    parameters=input_schema,
                    handler=handler,
                    category=f"mcp:{self.server_name}",
                    source="mcp",
                )
                registry.register_spec(spec)
                self._registered_tools.append(f"mcp_{name}")
                registered.append(f"mcp_{name}")
                logger.debug("Registered MCP tool: mcp_%s (from %s)", name, self.server_name)
            except Exception as exc:
                logger.warning("Failed to register MCP tool %s: %s", tool_def.get("name", "?"), exc)

        return registered

    async def unregister_tools(self, registry: ToolRegistry) -> None:
        """Remove all MCP-registered tools from the registry."""
        for tool_name in self._registered_tools:
            try:
                if tool_name in registry._tools:
                    del registry._tools[tool_name]
                    logger.debug("Unregistered MCP tool: %s", tool_name)
            except Exception as exc:
                logger.warning("Failed to unregister MCP tool %s: %s", tool_name, exc)
        self._registered_tools.clear()

    async def _request(self, method: str, params: dict, retries: int | None = None) -> dict | None:
        """Send a JSON-RPC request with retry logic."""
        if self._client is None:
            return None

        max_attempts = (retries or self._max_retries) + 1
        request_id = str(uuid.uuid4())
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": method,
            "params": params,
        }

        last_error: Exception | None = None
        for attempt in range(max_attempts):
            try:
                response = await self._client.post("/mcp", json=payload)
                response.raise_for_status()
                data = response.json()

                if "error" in data:
                    error = data["error"]
                    logger.warning("MCP RPC error on %s: %s", method, error)
                    return {"error": error}

                return data.get("result")
            except Exception as exc:
                last_error = exc
                if attempt < max_attempts - 1:
                    import asyncio
                    await asyncio.sleep(2 ** attempt)
                    logger.debug("MCP request retry %d for %s", attempt + 1, method)

        logger.error("MCP request %s failed after %d attempts: %s", method, max_attempts, last_error)
        return None

    async def close(self) -> None:
        """Close the HTTP client and release resources."""
        self._connected = False
        if self._client is not None:
            await self._client.aclose()
            self._client = None
            self._client = None


class MCPAdapter:
    """Adapts MCP server tools into the Entelechy ToolRegistry."""

    def __init__(self, mcp_client: MCPClient) -> None:
        self.mcp_client = mcp_client

    async def register_mcp_tools(self, registry: ToolRegistry) -> None:
        """Fetch tools from the MCP server and register them locally."""
        tools = await self.mcp_client.list_tools()

        for tool in tools:
            name = tool.get("name")
            description = tool.get("description", "")
            input_schema = tool.get("inputSchema", {})

            if not name:
                logger.warning("Skipping MCP tool without a name")
                continue

            async def make_handler(tool_name: str):
                async def handler(**kwargs: Any) -> Any:
                    kwargs.pop("context", None)
                    result = await self.mcp_client.call_tool(tool_name, kwargs)
                    if isinstance(result, dict) and result.get("success"):
                        return result.get("result")
                    return result
                return handler

            handler = await make_handler(name)

            spec = ToolSpec(
                name=name,
                description=description,
                parameters=input_schema,
                handler=handler,
                category="mcp",
                source="mcp",
            )
            registry.register_spec(spec)
            logger.debug("Registered MCP tool: %s", name)
