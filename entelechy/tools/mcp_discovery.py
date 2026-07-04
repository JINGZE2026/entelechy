"""Auto-discovery helpers for MCP servers."""
from __future__ import annotations

import logging
import os

from entelechy.tools.mcp_client import MCPClient

logger = logging.getLogger(__name__)


class MCPDiscovery:
    """Auto-discover MCP servers from configuration or environment."""

    @staticmethod
    def from_env() -> list[MCPClient]:
        """Read MCP_SERVER_URLS environment variable and return clients.

        Returns an empty list if the variable is unset or empty.
        """
        urls = os.getenv("MCP_SERVER_URLS", "")
        if not urls:
            return []

        clients: list[MCPClient] = []
        for raw in urls.split(","):
            url = raw.strip()
            if url:
                clients.append(MCPClient(url))
                logger.debug("Discovered MCP server from env: %s", url)

        return clients
