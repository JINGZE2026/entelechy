"""Tests for new Entelechy modules: tracing, DAG, checkpoint, token budget, tool cache."""
from __future__ import annotations

import asyncio
import json
import os
import tempfile
import time

import pytest

# ---- Tracing Tests ----

class TestTracing:
    def test_trace_collector_basic(self):
        from entelechy.core.tracing import TraceCollector
        collector = TraceCollector()
        assert collector.trace_id
        assert collector.span_count == 0

    def test_span_context_manager(self):
        from entelechy.core.tracing import TraceCollector
        collector = TraceCollector()
        with collector.span("test_span", key="value"):
            pass
        assert collector.span_count == 1
        span = collector._spans[0]
        assert span.name == "test_span"
        assert span.end_time is not None
        assert span.duration_ms is not None
        assert span.duration_ms >= 0
        assert span.status == "ok"
        assert span.attributes["key"] == "value"

    def test_span_error_status(self):
        from entelechy.core.tracing import TraceCollector
        collector = TraceCollector()
        with pytest.raises(ValueError):
            with collector.span("failing_span"):
                raise ValueError("boom")
        span = collector._spans[0]
        assert span.status == "error"
        assert "boom" in span.attributes.get("error", "")

    def test_event_logging(self):
        from entelechy.core.tracing import TraceCollector
        collector = TraceCollector()
        with collector.span("parent"):
            collector.event("child_event", detail="test")
        assert collector.event_count == 1
        assert collector._spans[0].events[0]["name"] == "child_event"

    def test_global_attributes(self):
        from entelechy.core.tracing import TraceCollector
        collector = TraceCollector()
        collector.set_attribute("model", "gpt-4o")
        data = collector.to_dict()
        assert data["global_attributes"]["model"] == "gpt-4o"

    def test_nested_spans(self):
        from entelechy.core.tracing import TraceCollector
        collector = TraceCollector()
        with collector.span("outer"):
            with collector.span("inner"):
                collector.event("inner_event")
        assert collector.span_count == 2
        assert collector.event_count == 1

    def test_to_json(self):
        from entelechy.core.tracing import TraceCollector
        collector = TraceCollector()
        with collector.span("test"):
            pass
        json_str = collector.to_json()
        data = json.loads(json_str)
        assert "trace_id" in data
        assert "spans" in data


# ---- DAG Tests ----

class TestDAG:
    def test_dag_basic(self):
        from entelechy.core.dag import DAG
        dag = DAG()
        dag.add_node("a")
        dag.add_node("b", depends_on=["a"])
        dag.add_node("c", depends_on=["a"])
        dag.add_node("d", depends_on=["b", "c"])
        errors = dag.validate()
        assert len(errors) == 0

    def test_dag_cycle_detection(self):
        from entelechy.core.dag import DAG, DAGValidationError
        dag = DAG()
        dag.add_node("a", depends_on=["b"])
        dag.add_node("b", depends_on=["a"])
        errors = dag.validate()
        assert len(errors) > 0
        assert any("cycle" in e.lower() for e in errors)

    def test_dag_missing_dependency(self):
        from entelechy.core.dag import DAG
        dag = DAG()
        dag.add_node("a", depends_on=["nonexistent"])
        errors = dag.validate()
        assert len(errors) > 0

    @pytest.mark.asyncio
    async def test_dag_execution_order(self):
        from entelechy.core.dag import DAG, NodeStatus
        execution_order = []

        async def handler_a(**kwargs):
            execution_order.append("a")
            return "result_a"

        async def handler_b(**kwargs):
            execution_order.append("b")
            return "result_b"

        async def handler_c(**kwargs):
            execution_order.append("c")
            return "result_c"

        dag = DAG()
        dag.add_node("a", handler=handler_a)
        dag.add_node("b", handler=handler_b, depends_on=["a"])
        dag.add_node("c", handler=handler_c, depends_on=["a"])

        results = await dag.execute()
        assert results["a"].status == NodeStatus.SUCCESS
        assert results["b"].status == NodeStatus.SUCCESS
        assert results["c"].status == NodeStatus.SUCCESS
        assert execution_order[0] == "a"
        assert set(execution_order[1:]) == {"b", "c"}

    @pytest.mark.asyncio
    async def test_dag_failure_propagation(self):
        from entelechy.core.dag import DAG, NodeStatus

        async def fail_handler(**kwargs):
            raise RuntimeError("intentional failure")

        async def ok_handler(**kwargs):
            return "ok"

        dag = DAG()
        dag.add_node("a", handler=fail_handler)
        dag.add_node("b", handler=ok_handler, depends_on=["a"])

        results = await dag.execute()
        assert results["a"].status == NodeStatus.FAILED
        assert results["b"].status == NodeStatus.SKIPPED

    @pytest.mark.asyncio
    async def test_dag_failure_propagates_to_grandchildren(self):
        from entelechy.core.dag import DAG, NodeStatus

        async def fail_handler(**kwargs):
            raise RuntimeError("intentional failure")

        async def should_not_run(**kwargs):
            raise AssertionError("downstream node should be skipped")

        dag = DAG()
        dag.add_node("a", handler=fail_handler)
        dag.add_node("b", handler=should_not_run, depends_on=["a"])
        dag.add_node("c", handler=should_not_run, depends_on=["b"])

        results = await dag.execute()
        assert results["a"].status == NodeStatus.FAILED
        assert results["b"].status == NodeStatus.SKIPPED
        assert results["c"].status == NodeStatus.SKIPPED

    @pytest.mark.asyncio
    async def test_dag_results_are_available_on_caller_context(self):
        from entelechy.core.dag import DAG

        async def producer(**kwargs):
            return {"value": 7}

        async def consumer(**kwargs):
            assert kwargs["context"]["dag_results"]["producer"] == {"value": 7}
            return "ok"

        context = {}
        dag = DAG()
        dag.add_node("producer", handler=producer)
        dag.add_node("consumer", handler=consumer, depends_on=["producer"])
        await dag.execute(context)
        assert context["dag_results"]["consumer"] == "ok"

    @pytest.mark.asyncio
    async def test_dag_result_passing(self):
        from entelechy.core.dag import DAG, NodeStatus

        async def producer(**kwargs):
            return {"data": 42}

        async def consumer(**kwargs):
            parent_result = kwargs.get("parent_producer")
            assert parent_result == {"data": 42}
            return parent_result["data"] * 2

        dag = DAG()
        dag.add_node("producer", handler=producer)
        dag.add_node("consumer", handler=consumer, depends_on=["producer"])

        results = await dag.execute()
        assert results["consumer"].result == 84

    def test_dag_to_dict(self):
        from entelechy.core.dag import DAG
        dag = DAG()
        dag.add_node("a")
        dag.add_node("b", depends_on=["a"])
        data = dag.to_dict()
        assert "nodes" in data
        assert "execution_order" in data


# ---- Checkpoint Tests ----

class TestCheckpoint:
    @pytest.mark.asyncio
    async def test_save_and_restore(self):
        from entelechy.core.checkpoint import CheckpointManager
        from entelechy.models.llm_adapter import Message

        # Create a minimal mock agent
        class MockAgent:
            _conversation_history = [
                Message(role="user", content="hello"),
                Message(role="assistant", content="hi there"),
            ]
            _last_history_mode = "chat"
            use_native_tools = True
            _tool_result_cache = {}

        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = CheckpointManager(checkpoint_dir=tmpdir)
            agent = MockAgent()

            checkpoint_id = await mgr.save(agent, session_id="test-session")
            assert checkpoint_id

            # Restore into a fresh agent
            agent2 = MockAgent()
            agent2._conversation_history = []
            success = await mgr.restore(agent2, checkpoint_id)
            assert success
            assert len(agent2._conversation_history) == 2
            assert agent2._conversation_history[0].content == "hello"

    @pytest.mark.asyncio
    async def test_list_checkpoints(self):
        from entelechy.core.checkpoint import CheckpointManager
        from entelechy.models.llm_adapter import Message

        class MockAgent:
            _conversation_history = [Message(role="user", content="test")]
            _last_history_mode = None
            use_native_tools = True
            _tool_result_cache = {}

        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = CheckpointManager(checkpoint_dir=tmpdir)
            agent = MockAgent()
            await mgr.save(agent, label="first")
            await mgr.save(agent, label="second")

            checkpoints = mgr.list()
            assert len(checkpoints) == 2

    @pytest.mark.asyncio
    async def test_delete_checkpoint(self):
        from entelechy.core.checkpoint import CheckpointManager
        from entelechy.models.llm_adapter import Message

        class MockAgent:
            _conversation_history = []
            _last_history_mode = None
            use_native_tools = True
            _tool_result_cache = {}

        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = CheckpointManager(checkpoint_dir=tmpdir)
            agent = MockAgent()
            cid = await mgr.save(agent)

            assert mgr.delete(cid)
            assert len(mgr.list()) == 0

    @pytest.mark.asyncio
    async def test_restore_nonexistent(self):
        from entelechy.core.checkpoint import CheckpointManager

        with tempfile.TemporaryDirectory() as tmpdir:
            mgr = CheckpointManager(checkpoint_dir=tmpdir)
            result = await mgr.restore(None, "nonexistent")
            assert result is False


# ---- Token Budget Tests ----

class TestTokenBudget:
    def test_estimate_tokens_latin(self):
        from entelechy.models.llm_adapter import LLMAdapter
        # "Hello world" ≈ 3 tokens
        count = LLMAdapter.estimate_tokens("Hello world")
        assert 1 <= count <= 10

    def test_estimate_tokens_cjk(self):
        from entelechy.models.llm_adapter import LLMAdapter
        # Each CJK char ≈ 1.5 tokens
        count = LLMAdapter.estimate_tokens("你好世界")
        assert 4 <= count <= 10

    def test_estimate_tokens_empty(self):
        from entelechy.models.llm_adapter import LLMAdapter
        assert LLMAdapter.estimate_tokens("") == 0

    def test_context_window_lookup(self):
        from entelechy.models.llm_adapter import LLMAdapter
        from entelechy.config import AgentConfig
        config = AgentConfig(llm={"provider": "openai", "model": "gpt-4o-mini"})
        adapter = LLMAdapter(config)
        assert adapter.context_window == 128_000

    def test_context_window_fallback(self):
        from entelechy.models.llm_adapter import LLMAdapter
        from entelechy.config import AgentConfig
        config = AgentConfig(llm={"provider": "openai", "model": "unknown-model-xyz"})
        adapter = LLMAdapter(config)
        assert adapter.context_window == 8_192  # Default

    def test_max_input_tokens(self):
        from entelechy.models.llm_adapter import LLMAdapter
        from entelechy.config import AgentConfig
        config = AgentConfig(llm={"provider": "openai", "model": "gpt-4o-mini", "max_tokens": 4096})
        adapter = LLMAdapter(config)
        budget = adapter.max_input_tokens
        assert budget > 0
        assert budget < 128_000

    def test_trim_messages_preserves_system(self):
        from entelechy.models.llm_adapter import LLMAdapter, Message
        from entelechy.config import AgentConfig
        config = AgentConfig(llm={"provider": "openai", "model": "gpt-4o-mini"})
        adapter = LLMAdapter(config)

        messages = [Message(role="system", content="You are helpful.")]
        for i in range(100):
            messages.append(Message(role="user", content=f"Message {i} " * 50))
            messages.append(Message(role="assistant", content=f"Reply {i} " * 50))

        trimmed = adapter.trim_messages(messages, max_tokens=500)
        assert trimmed[0].role == "system"
        assert len(trimmed) < len(messages)

    def test_trim_messages_no_op_when_within_budget(self):
        from entelechy.models.llm_adapter import LLMAdapter, Message
        from entelechy.config import AgentConfig
        config = AgentConfig(llm={"provider": "openai", "model": "gpt-4o-mini"})
        adapter = LLMAdapter(config)

        messages = [
            Message(role="system", content="System"),
            Message(role="user", content="Hi"),
            Message(role="assistant", content="Hello"),
        ]
        trimmed = adapter.trim_messages(messages, max_tokens=10000)
        assert len(trimmed) == 3


# ---- Tool Cache Tests ----

class TestToolCache:
    def test_cache_key_deterministic(self):
        from entelechy.legacy.agent import ReActAgent
        from entelechy.config import AgentConfig
        config = AgentConfig()
        agent = ReActAgent(config)

        key1 = agent._cache_key("web_search", {"query": "test"})
        key2 = agent._cache_key("web_search", {"query": "test"})
        assert key1 == key2

    def test_cache_key_differs_for_different_args(self):
        from entelechy.legacy.agent import ReActAgent
        from entelechy.config import AgentConfig
        config = AgentConfig()
        agent = ReActAgent(config)

        key1 = agent._cache_key("web_search", {"query": "test1"})
        key2 = agent._cache_key("web_search", {"query": "test2"})
        assert key1 != key2

    def test_cache_set_and_get(self):
        from entelechy.legacy.agent import ReActAgent
        from entelechy.config import AgentConfig
        config = AgentConfig()
        agent = ReActAgent(config)

        agent._set_cached_result("web_search", {"query": "test"}, {"results": ["a", "b"]})
        cached = agent._get_cached_result("web_search", {"query": "test"})
        assert cached is not None
        assert cached["results"] == ["a", "b"]

    def test_cache_miss(self):
        from entelechy.legacy.agent import ReActAgent
        from entelechy.config import AgentConfig
        config = AgentConfig()
        agent = ReActAgent(config)

        cached = agent._get_cached_result("nonexistent", {})
        assert cached is None

    def test_cache_expiry(self):
        from entelechy.legacy.agent import ReActAgent
        from entelechy.config import AgentConfig
        config = AgentConfig()
        agent = ReActAgent(config)
        agent._tool_cache_ttl = 0.01  # 10ms TTL

        agent._set_cached_result("test", {}, {"data": "value"})
        time.sleep(0.02)
        cached = agent._get_cached_result("test", {})
        assert cached is None  # Expired

    def test_cache_eviction(self):
        from entelechy.legacy.agent import ReActAgent
        from entelechy.config import AgentConfig
        config = AgentConfig()
        agent = ReActAgent(config)
        agent._tool_cache_ttl = 0.01  # Fast expiry for testing

        # Fill cache beyond limit
        for i in range(250):
            agent._set_cached_result(f"tool_{i}", {"i": i}, {"result": i})

        # Expired entries should be evicted
        assert len(agent._tool_result_cache) <= 200


# ---- ToolCall Dataclass Tests ----

class TestToolCall:
    def test_tool_call_parsing(self):
        from entelechy.models.llm_adapter import ToolCall
        tc = ToolCall(id="call_123", name="web_search", arguments='{"query": "test"}')
        assert tc.parsed_arguments == {"query": "test"}

    def test_tool_call_invalid_json(self):
        from entelechy.models.llm_adapter import ToolCall
        tc = ToolCall(id="call_456", name="test", arguments="not json")
        assert tc.parsed_arguments == {}

    def test_message_with_tool_calls(self):
        from entelechy.models.llm_adapter import Message, ToolCall
        tc = ToolCall(id="call_789", name="code_execute", arguments='{"code": "print(1)"}')
        msg = Message(role="assistant", content="", tool_calls=[tc])
        assert msg.tool_calls is not None
        assert len(msg.tool_calls) == 1
        assert msg.tool_calls[0].name == "code_execute"

    def test_message_tool_result(self):
        from entelechy.models.llm_adapter import Message
        msg = Message(role="tool", content="result", tool_call_id="call_abc")
        assert msg.tool_call_id == "call_abc"


# ---- Semantic Search Tests ----

class TestSemanticSearch:
    def test_sparse_vector(self):
        from entelechy.memory.episodic_store import EpisodicStore
        vec = EpisodicStore._sparse_vector("hello world", dim=64)
        assert len(vec) == 64
        # Should be normalized
        magnitude = sum(v * v for v in vec) ** 0.5
        assert abs(magnitude - 1.0) < 0.01

    def test_cosine_similarity_identical(self):
        from entelechy.memory.episodic_store import EpisodicStore
        vec = [1.0, 0.0, 0.0]
        assert abs(EpisodicStore._cosine_similarity(vec, vec) - 1.0) < 0.001

    def test_cosine_similarity_orthogonal(self):
        from entelechy.memory.episodic_store import EpisodicStore
        assert abs(EpisodicStore._cosine_similarity([1, 0], [0, 1])) < 0.001

    def test_cosine_similarity_different_lengths(self):
        from entelechy.memory.episodic_store import EpisodicStore
        sim = EpisodicStore._cosine_similarity([1, 0, 0], [1, 0])
        assert abs(sim - 1.0) < 0.001


# ---- MCP Client Tests ----

class TestMCPClient:
    def test_mcp_client_init(self):
        from entelechy.tools.mcp_client import MCPClient
        client = MCPClient("http://localhost:3001", server_name="test")
        assert client.server_url == "http://localhost:3001"
        assert client.server_name == "test"
        assert not client.is_connected

    def test_mcp_discovery_from_env_empty(self):
        from entelechy.tools.mcp_discovery import MCPDiscovery
        # Clear env var
        old = os.environ.pop("MCP_SERVER_URLS", None)
        try:
            clients = MCPDiscovery.from_env()
            assert len(clients) == 0
        finally:
            if old:
                os.environ["MCP_SERVER_URLS"] = old

    def test_mcp_discovery_add_server(self):
        from entelechy.tools.mcp_discovery import MCPDiscovery
        discovery = MCPDiscovery()
        client = discovery.add_server("http://localhost:3001", "weather")
        assert client.server_name == "weather"
        assert len(discovery.clients) == 1

    def test_mcp_discovery_from_env_with_urls(self):
        from entelechy.tools.mcp_discovery import MCPDiscovery
        os.environ["MCP_SERVER_URLS"] = "http://a:3001,http://b:3002"
        try:
            clients = MCPDiscovery.from_env()
            assert len(clients) == 2
        finally:
            del os.environ["MCP_SERVER_URLS"]

    def test_mcp_discovery_named_urls(self):
        from entelechy.tools.mcp_discovery import MCPDiscovery
        os.environ["MCP_SERVER_URLS"] = "weather=http://a:3001,db=http://b:3002"
        try:
            clients = MCPDiscovery.from_env()
            assert clients[0].server_name == "weather"
            assert clients[1].server_name == "db"
        finally:
            del os.environ["MCP_SERVER_URLS"]


# ---- Executor Direct Tool Tests ----

class TestExecutorDirectTool:
    @pytest.mark.asyncio
    async def test_execute_tool_not_found(self):
        from entelechy.core.executor import Executor
        from entelechy.config import AgentConfig
        from entelechy.tools.registry import ToolRegistry
        config = AgentConfig()
        registry = ToolRegistry(config.tools)
        executor = Executor(registry, config)
        result = await executor.execute_tool("nonexistent_tool", {})
        assert not result.success
        assert "not found" in result.error

    @pytest.mark.asyncio
    async def test_execute_tool_success(self):
        from entelechy.core.executor import Executor
        from entelechy.config import AgentConfig
        from entelechy.tools.registry import ToolRegistry
        from entelechy.tools import register_builtin_tools
        config = AgentConfig()
        registry = ToolRegistry(config.tools)
        register_builtin_tools(registry)
        executor = Executor(registry, config)
        result = await executor.execute_tool("web_search", {"query": "test"})
        # May succeed or fail depending on network, but should not crash
        assert result.tool_used == "web_search"
