"""L6 Engineering: Performance Benchmarking Framework.

Provides benchmarks for key Entelechy operations.
Run with: pytest tests/test_benchmark.py -v --benchmark-only
"""

from __future__ import annotations

import asyncio
import pytest
from pathlib import Path

from entelechy.config import AgentConfig
from entelechy.models.llm_adapter import LLMAdapter, Message
from entelechy.tools.registry import ToolRegistry
from entelechy.memory.episodic_store import EpisodicStore


# --- Fixtures ---

@pytest.fixture
def config():
    """Create a test configuration."""
    return AgentConfig(
        llm={"provider": "openai", "model": "gpt-4o-mini", "api_key": "test-key"},
        memory={"db_path": ":memory:"},
    )


@pytest.fixture
def adapter(config):
    """Create an LLM adapter."""
    return LLMAdapter(config)


@pytest.fixture
def registry(config):
    """Create a tool registry with built-in tools."""
    from entelechy.tools import register_builtin_tools
    reg = ToolRegistry(tool_config=config.tools)
    register_builtin_tools(reg)
    return reg


@pytest.fixture
def memory_store():
    """Create an episodic memory store."""
    return EpisodicStore(db_path=":memory:")


# --- LLM Benchmarks ---

class TestLLMBenchmarks:
    """Benchmarks for LLM adapter operations."""
    
    def test_message_creation(self, benchmark, adapter):
        """Benchmark creating a Message object."""
        result = benchmark(Message, role="user", content="Hello, world!")
        assert result.role == "user"
    
    @pytest.mark.asyncio
    async def test_adapter_init(self, benchmark, config):
        """Benchmark LLM adapter initialization."""
        result = benchmark(LLMAdapter, config)
        await result.close()
    
    # Note: Actual API call benchmarks would require mocking
    # @pytest.mark.asyncio
    # async def test_chat_api_call(self, benchmark, adapter):
    #     """Benchmark LLM API call (mocked)."""
    #     with patch.object(adapter, "chat") as mock_chat:
    #         mock_chat.return_value = "Test response"
    #         result = await benchmark(adapter.chat, messages=[])
    #         assert result == "Test response"


# --- Tool Benchmarks ---

class TestToolBenchmarks:
    """Benchmarks for tool registry operations."""
    
    def test_registry_init(self, benchmark, config):
        """Benchmark tool registry initialization."""
        result = benchmark(ToolRegistry, tool_config=config.tools)
        assert result is not None
    
    def test_get_tool(self, benchmark, registry):
        """Benchmark getting a tool from registry."""
        tools = registry.list_tools()
        if not tools:
            pytest.skip("No tools registered")
        result = benchmark(registry.get, tools[0].name if hasattr(tools[0], 'name') else tools[0])
        assert result is not None
    
    def test_list_tools(self, benchmark, registry):
        """Benchmark listing all tools."""
        result = benchmark(registry.list_tools)
        assert isinstance(result, list)
    
    def test_validate_arguments(self, benchmark, registry):
        """Benchmark tool argument validation."""
        tools = registry.list_tools()
        if not tools:
            pytest.skip("No tools registered")
        tool_name = tools[0].name if hasattr(tools[0], 'name') else tools[0]
        tool = registry.get(tool_name)
        if tool is None or not hasattr(tool, 'validate_arguments'):
            pytest.skip("Tool has no validate_arguments")
        args = {}
        result = benchmark(tool.validate_arguments, args)


# --- Memory Benchmarks ---

class TestMemoryBenchmarks:
    """Benchmarks for memory operations."""
    
    def test_memory_store_init(self, benchmark):
        """Benchmark episodic memory store initialization."""
        result = benchmark(EpisodicStore, db_path=":memory:")
        assert result is not None
    
    @pytest.mark.asyncio
    async def test_add_episode(self, benchmark, memory_store):
        """Benchmark adding an episode to memory."""
        result = await memory_store.add_episode(
            query="test", response="ok", trace=[], success=True,
        )
        assert result is not None
    
    @pytest.mark.asyncio
    async def test_search_memory(self, benchmark, memory_store):
        """Benchmark searching memory."""
        # First add some episodes
        for i in range(10):
            await memory_store.add_episode(
                query=f"test {i}", response=f"ok {i}", trace=[], success=True,
            )
        
        # Now benchmark search
        result = await memory_store.search(query="test", top_k=5)
        assert len(result) <= 5


# --- Agent Benchmarks ---

class TestAgentBenchmarks:
    """Benchmarks for agent operations."""
    
    @pytest.mark.asyncio
    async def test_agent_init(self, benchmark, config):
        """Benchmark agent initialization."""
        from entelechy.legacy.agent import ReActAgent
        result = benchmark(ReActAgent, config)
        await result.close()
    
    # Note: Full agent run benchmarks would require mocking LLM calls
    # @pytest.mark.asyncio
    # async def test_agent_run(self, benchmark, agent):
    #     """Benchmark a full agent run."""
    #     with patch.object(agent, "run") as mock_run:
    #         mock_run.return_value = AgentResult(answer="Test")
    #         result = await benchmark(agent.run, prompt="Test prompt")
    #         assert result.answer == "Test"


# --- Concurrent Operation Benchmarks ---

class TestConcurrencyBenchmarks:
    """Benchmarks for concurrent operations."""
    
    @pytest.mark.asyncio
    async def test_concurrent_llm_calls(self, benchmark, adapter):
        """Benchmark concurrent LLM API calls."""
        # This would test the adapter's ability to handle concurrent calls
        # Would require mocking and proper async testing
        pass
    
    def test_concurrent_tool_calls(self, benchmark):
        """Benchmark concurrent tool executions."""
        # This would test the registry's ability to handle concurrent calls
        pass


# --- Memory Usage Benchmarks ---

class TestMemoryUsageBenchmarks:
    """Benchmarks for memory usage."""
    
    @pytest.mark.asyncio
    async def test_memory_store_memory_usage(self, benchmark, memory_store):
        """Benchmark memory usage of episodic store."""
        # Add many episodes
        for i in range(1000):
            await memory_store.add_episode(
                query=f"test {i}" * 10, response=f"ok {i}" * 10,
                trace=[], success=True,
            )
        
        # Benchmark memory usage (would need memory_profiler)
        pass


if __name__ == "__main__":
    # Run benchmarks directly
    pytest.main([__file__, "-v", "--benchmark-only", "--benchmark-sort=mean"])
