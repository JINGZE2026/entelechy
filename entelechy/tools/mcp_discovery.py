"""Auto-discovery helpers for MCP servers.

Reads MCP server URLs from environment variables or config files,
creates MCPClient instances, and provides lifecycle management
(connect/disconnect/register/unregister).
"""
from __future__ import annotations

import json
import logging
import os
from pathlib import Path
from typing import Any

from entelechy.tools.mcp_client import MCPClient

logger = logging.getLogger(__name__)


class MCPDiscovery:
    """Auto-discover and manage MCP servers.

    Supports multiple discovery sources:
    1. MCP_SERVER_URLS env var (comma-separated URLs)
    2. mcp_servers.json config file
    3. Manual registration

    Provides lifecycle management:
    - connect_all(): Connect to all discovered servers
    - register_all(): Register all tools into ToolRegistry
    - disconnect_all(): Clean shutdown
    """

    def __init__(self) -> None:
        self._clients: list[MCPClient] = []
        self._connected: list[MCPClient] = []

    @property
    def clients(self) -> list[MCPClient]:
        return list(self._clients)

    @property
    def connected_clients(self) -> list[MCPClient]:
        return list(self._connected)

    @staticmethod
    def from_env() -> list[MCPClient]:
        """Read MCP_SERVER_URLS environment variable and return list of clients.

        Format: "url1,url2,url3" or "name1=url1,name2=url2"

        Returns:
            List of MCPClient instances (not yet connected).
        """
        urls = os.getenv("MCP_SERVER_URLS", "")
        if not urls:
            return []

        clients: list[MCPClient] = []
        for raw in urls.split(","):
            raw = raw.strip()
            if not raw:
                continue
            # Support name=url format
            if "=" in raw:
                name, url = raw.split("=", 1)
                clients.append(MCPClient(url.strip(), server_name=name.strip()))
            else:
                clients.append(MCPClient(raw))
        return clients

    @staticmethod
    def from_config(config_path: str | Path) -> MCPDiscovery:
        """Load MCP server definitions from a JSON config file.

        Format:
        {
          "servers": [
            {"name": "weather", "url": "http://localhost:3001"},
            {"name": "database", "url": "http://localhost:3002", "headers": {...}}
          ]
        }
        """
        discovery = MCPDiscovery()
        try:
            with open(config_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            for server in data.get("servers", []):
                name = server.get("name", "")
                url = server.get("url", "")
                if url:
                    discovery.add_server(url, name)
        except Exception as exc:
            logger.warning("Failed to load MCP config from %s: %s", config_path, exc)
        return discovery

    def add_server(self, url: str, name: str | None = None) -> MCPClient:
        """Manually add an MCP server."""
        client = MCPClient(url, server_name=name)
        self._clients.append(client)
        logger.debug("Added MCP server: %s (%s)", name or url, url)
        return client

    async def connect_all(self, timeout: float = 10.0) -> list[str]:
        """Connect to all registered servers.

        Returns list of successfully connected server names.
        """
        connected_names = []
        for client in self._clients:
            try:
                success = await client.connect(timeout=timeout)
                if success:
                    self._connected.append(client)
                    connected_names.append(client.server_name)
                else:
                    logger.warning("Failed to connect to MCP server: %s", client.server_name)
            except Exception as exc:
                logger.warning("MCP connection error (%s): %s", client.server_name, exc)
        return connected_names

    async def register_all(self, registry) -> list[str]:
        """Register all connected servers' tools into the given ToolRegistry.

        Returns list of all registered tool names.
        """
        all_registered = []
        for client in self._connected:
            try:
                names = await client.register_tools(registry)
                all_registered.extend(names)
            except Exception as exc:
                logger.warning("Failed to register tools from %s: %s", client.server_name, exc)
        if all_registered:
            logger.debug("Registered %d MCP tools from %d servers", len(all_registered), len(self._connected))
        return all_registered

    async def disconnect_all(self, registry=None) -> None:
        """Disconnect all servers and optionally unregister their tools."""
        for client in self._connected:
            try:
                if registry is not None:
                    await client.unregister_tools(registry)
                await client.close()
            except Exception as exc:
                logger.warning("Error disconnecting MCP server %s: %s", client.server_name, exc)
        self._connected.clear()

    async def health_check(self) -> dict[str, bool]:
        """Check connectivity of all registered servers.

        Returns dict mapping server_name → connected (bool).
        """
        results = {}
        for client in self._clients:
            results[client.server_name] = client.is_connected
        return results
