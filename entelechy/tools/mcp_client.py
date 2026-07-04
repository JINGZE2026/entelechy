"""MCP client for discovering and invoking external tool servers."""
from __future__ import annotations

import json
import logging
import uuid
from typing import Any

import httpx

from entelechy.tools.registry import ToolRegistry, ToolSpec

logger = logging.getLogger(__name__)


class MCPClient:
    """HTTP-based client for Model Context Protocol (MCP) servers."""

    def __init__(self, server_url: str) -> None:
        self.server_url = server_url.rstrip("/")
        self._client: httpx.AsyncClient | None = None

    async def connect(self) -> None:
        """Initialize the HTTP client."""
        self._client = httpx.AsyncClient(
            timeout=30.0,
        )

    async def list_tools(self) -> list[dict]:
        """Discover tools exposed by the MCP server."""
        if self._client is None:
            raise RuntimeError("MCPClient not connected. Call connect() first.")

        request_id = str(uuid.uuid4())
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/list",
            "params": {},
        }

        try:
            response = await self._client.post(f"{self.server_url}/mcp", json=payload)
            response.raise_for_status()
            data = response.json()

            if "error" in data:
                raise RuntimeError(f"MCP error: {data['error']}")

            result = data.get("result", {})
            return result.get("tools", [])
        except Exception as exc:
            logger.exception("Failed to list MCP tools: %s", exc)
            raise

    async def call_tool(self, tool_name: str, arguments: dict[str, Any]) -> dict:
        """Invoke a tool on the MCP server."""
        if self._client is None:
            raise RuntimeError("MCPClient not connected. Call connect() first.")

        request_id = str(uuid.uuid4())
        payload = {
            "jsonrpc": "2.0",
            "id": request_id,
            "method": "tools/call",
            "params": {
                "name": tool_name,
                "arguments": arguments,
            },
        }

        try:
            response = await self._client.post(f"{self.server_url}/mcp", json=payload)
            response.raise_for_status()
            data = response.json()

            if "error" in data:
                return {
                    "success": False,
                    "result": None,
                    "error": f"MCP error: {data['error']}",
                }

            return {
                "success": True,
                "result": data.get("result"),
                "error": None,
            }
        except Exception as exc:
            logger.exception("Failed to call MCP tool '%s': %s", tool_name, exc)
            return {
                "success": False,
                "result": None,
                "error": f"{type(exc).__name__}: {exc}",
            }

    async def close(self) -> None:
        """Close the HTTP client and release resources."""
        if self._client is not None:
            await self._client.aclose()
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
            )
            registry.register_spec(spec)
            logger.info("Registered MCP tool: %s", name)
