"""Tests for Gap 3 (MCP Protocol) and Gap 4 (Graph Memory)."""
from __future__ import annotations

import json
import os
import pytest
import httpx

from entelechy.tools.mcp_client import MCPClient, MCPAdapter
from entelechy.tools.mcp_discovery import MCPDiscovery
from entelechy.tools.registry import ToolRegistry, ToolSpec
from entelechy.config import AgentConfig
from entelechy.memory.graph_memory import GraphMemory, Entity, EntityGraph, Relation
from entelechy.memory.episodic_store import EpisodicStore, EpisodeRecord


# ---- MCPClient Tests ----

def _build_mcp_list_response(tools: list[dict]) -> dict:
    return {
        "jsonrpc": "2.0",
        "id": "test-req-id",
        "result": {"tools": tools},
    }


def _build_mcp_call_response(result: dict | None = None, error: dict | None = None) -> dict:
    resp: dict = {"jsonrpc": "2.0", "id": "test-req-id"}
    if error is not None:
        resp["error"] = error
    else:
        resp["result"] = result
    return resp


def _mock_mcp_transport(tools_response: dict, call_response: dict) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        body = request.content
        if b"tools/list" in body:
            return httpx.Response(200, json=tools_response)
        if b"tools/call" in body:
            return httpx.Response(200, json=call_response)
        return httpx.Response(404, json={"error": "not found"})
    return httpx.MockTransport(handler)


class TestMCPClient:
    @pytest.mark.asyncio
    async def test_list_tools(self):
        resp = _build_mcp_list_response([
            {"name": "calculator", "description": "Calculate things", "inputSchema": {"type": "object"}}
        ])
        transport = _mock_mcp_transport(resp, {})
        client = MCPClient("http://localhost:8080")
        client._client = httpx.AsyncClient(transport=transport, base_url="http://localhost:8080")

        tools = await client.list_tools()
        assert len(tools) == 1
        assert tools[0]["name"] == "calculator"
        await client.close()

    @pytest.mark.asyncio
    async def test_call_tool(self):
        resp = _build_mcp_call_response(result={"value": 42})
        transport = _mock_mcp_transport({}, resp)
        client = MCPClient("http://localhost:8080")
        client._client = httpx.AsyncClient(transport=transport, base_url="http://localhost:8080")

        result = await client.call_tool("calculator", {"a": 1, "b": 2})
        assert result["success"] is True
        assert result["result"]["value"] == 42
        await client.close()

    @pytest.mark.asyncio
    async def test_call_tool_error(self):
        resp = _build_mcp_call_response(error={"code": -32600, "message": "Invalid request"})
        transport = _mock_mcp_transport({}, resp)
        client = MCPClient("http://localhost:8080")
        client._client = httpx.AsyncClient(transport=transport, base_url="http://localhost:8080")

        result = await client.call_tool("calculator", {"a": 1})
        assert result["success"] is False
        assert "Invalid request" in result["error"]
        await client.close()

    @pytest.mark.asyncio
    async def test_connect_and_close(self):
        client = MCPClient("http://localhost:8080")
        await client.connect()
        assert client._client is not None
        await client.close()
        assert client._client is None


class TestMCPDiscovery:
    def test_from_env_empty(self):
        old = os.environ.pop("MCP_SERVER_URLS", None)
        try:
            clients = MCPDiscovery.from_env()
            assert clients == []
        finally:
            if old is not None:
                os.environ["MCP_SERVER_URLS"] = old

    def test_from_env_with_urls(self, monkeypatch):
        monkeypatch.setenv("MCP_SERVER_URLS", "http://server1:8080, http://server2:8080")
        clients = MCPDiscovery.from_env()
        assert len(clients) == 2
        assert clients[0].server_url == "http://server1:8080"
        assert clients[1].server_url == "http://server2:8080"


class TestMCPAdapter:
    @pytest.mark.asyncio
    async def test_register_mcp_tools(self):
        resp = _build_mcp_list_response([
            {
                "name": "weather",
                "description": "Get weather",
                "inputSchema": {
                    "type": "object",
                    "properties": {"city": {"type": "string"}},
                },
            }
        ])
        transport = _mock_mcp_transport(resp, {})
        client = MCPClient("http://localhost:8080")
        client._client = httpx.AsyncClient(transport=transport, base_url="http://localhost:8080")

        config = AgentConfig()
        registry = ToolRegistry(config.tools)
        adapter = MCPAdapter(client)
        await adapter.register_mcp_tools(registry)

        tools = registry.list_tools()
        assert len(tools) == 1
        assert tools[0].name == "weather"
        assert tools[0].category == "mcp"
        assert tools[0].description == "Get weather"

        await client.close()

    @pytest.mark.asyncio
    async def test_registered_mcp_tool_invokes_call_tool(self):
        call_resp = _build_mcp_call_response(result={"temp": 72})
        list_resp = _build_mcp_list_response([
            {
                "name": "weather",
                "description": "Get weather",
                "inputSchema": {"type": "object", "properties": {}},
            }
        ])
        transport = _mock_mcp_transport(list_resp, call_resp)
        client = MCPClient("http://localhost:8080")
        client._client = httpx.AsyncClient(transport=transport, base_url="http://localhost:8080")

        config = AgentConfig()
        registry = ToolRegistry(config.tools)
        adapter = MCPAdapter(client)
        await adapter.register_mcp_tools(registry)

        exec_result = await registry.execute("weather", {"city": "London"})
        assert exec_result["success"] is True
        assert exec_result["result"]["temp"] == 72
        await client.close()


# ---- GraphMemory Tests ----

class TestGraphMemory:
    @pytest.fixture(autouse=True)
    def setup_db(self, tmp_path):
        self.db_path = str(tmp_path / "test_graph.db")
        self.graph = GraphMemory(self.db_path)
        yield
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    @pytest.mark.asyncio
    async def test_extract_entities(self):
        text = "Dr. Smith said that Apple Inc. is in California. The Data Protection Act applies here."
        entities = await self.graph.extract_entities(text, episode_id=1)
        names = [e.name for e in entities]
        types = {e.name: e.type for e in entities}

        assert "Smith" in names
        assert types.get("Smith") == "person"
        assert any("Apple" in n for n in names)
        assert any(types.get(n) == "organization" for n in names if "Apple" in n)
        assert "California" in names
        assert types.get("California") == "location"
        assert "Data Protection Act" in names
        assert types.get("Data Protection Act") == "regulation"

    @pytest.mark.asyncio
    async def test_add_and_query_relation(self):
        await self.graph.add_relation("Alice", "works_at", "TechCorp", episode_id=1)
        graph = await self.graph.query("Alice")
        assert graph is not None
        assert graph.entity.name == "Alice"
        assert len(graph.relations) == 1
        assert graph.relations[0].relation == "works_at"
        assert graph.relations[0].target == "TechCorp"
        assert graph.related_episodes == [1]

    @pytest.mark.asyncio
    async def test_query_nonexistent_entity(self):
        graph = await self.graph.query("NonExistent")
        assert graph is None

    @pytest.mark.asyncio
    async def test_search_by_entity_returns_episodes(self):
        # Use the same DB for both episodic and graph memory
        store = EpisodicStore(self.db_path)
        store.graph_memory = self.graph

        ep_id = await store.add_episode(
            query="query about Apple Inc.",
            response="response about Apple",
            trace=[],
            success=True,
        )
        await self.graph.extract_entities("Apple Inc. is a company.", ep_id)
        await store.add_episode("random query", "random response", trace=[], success=True)

        results = await self.graph.search_by_entity("Apple", top_k=5)
        assert len(results) >= 1
        assert any("Apple" in r.query for r in results)

    @pytest.mark.asyncio
    async def test_get_episode_ids_for_entity(self):
        await self.graph.extract_entities("Microsoft Corp. is big.", episode_id=42)
        ids = await self.graph.get_episode_ids_for_entity("Microsoft Corp.", top_k=5)
        assert ids == [42]


class TestEpisodicStoreIntegration:
    @pytest.fixture(autouse=True)
    def setup_db(self, tmp_path):
        self.db_path = str(tmp_path / "test_integration.db")
        self.graph = GraphMemory(self.db_path)
        self.store = EpisodicStore(self.db_path)
        self.store.graph_memory = self.graph
        yield
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    @pytest.mark.asyncio
    async def test_add_episode_with_entities(self):
        ep_id = await self.store.add_episode_with_entities(
            query="Dr. Johnson works at MedTech Corp in Boston.",
            response="The Healthcare Regulation applies.",
            trace=[{"step": 1}],
            success=True,
        )
        assert ep_id > 0

        # Verify entities were extracted
        graph = await self.graph.query("Johnson")
        assert graph is not None
        assert graph.entity.type == "person"

        # Verify episode exists
        results = await self.store.search_by_entity("Johnson", top_k=5)
        assert len(results) >= 1
        assert any(ep_id == r.id for r in results)

    @pytest.mark.asyncio
    async def test_search_by_entity_no_graph_memory(self):
        store = EpisodicStore(self.db_path)
        # store.graph_memory is None by default
        results = await store.search_by_entity("anything", top_k=5)
        assert results == []

    @pytest.mark.asyncio
    async def test_add_episode_with_entities_without_graph_memory(self):
        store = EpisodicStore(self.db_path)
        ep_id = await store.add_episode_with_entities(
            query="hello", response="world", trace=[], success=True
        )
        assert ep_id > 0
