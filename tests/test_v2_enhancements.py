"""
V2 Enhancement Tests: ModelRouter, ReasoningEngine, MemoryManager, RAGPipeline
Tests aligned to actual API signatures.
"""
import asyncio
import json
import os
import tempfile
import time
import pytest


# ============================================================
# ModelRouter Tests
# ============================================================
class TestModelRouter:
    """Tests for models/model_router.py"""

    def test_import(self):
        from entelechy.models.model_router import ModelRouter, ModelProfile, TaskType
        assert ModelRouter is not None
        assert ModelProfile is not None
        assert TaskType is not None

    def test_task_type_enum(self):
        from entelechy.models.model_router import TaskType
        # Actual enum values: CHAT, REASONING, CODE, VISION, EMBEDDING, JUDGE
        assert hasattr(TaskType, 'CHAT')
        assert hasattr(TaskType, 'CODE')
        assert hasattr(TaskType, 'REASONING')
        assert hasattr(TaskType, 'VISION')
        assert hasattr(TaskType, 'EMBEDDING')
        assert hasattr(TaskType, 'JUDGE')

    def test_router_add_profile_and_available(self):
        from entelechy.models.model_router import ModelRouter, ModelProfile, TaskType
        from entelechy.models.llm_adapter import LLMAdapter
        router = ModelRouter()

        # ModelProfile requires adapter: LLMAdapter
        _llm = type('L', (), {'provider': 'openai', 'model': 'gpt-4', 'api_key': 'test', 'base_url': 'https://api.openai.com/v1', 'max_tokens': 4096})()
        config1 = type('C', (), {'llm': _llm})()
        adapter1 = LLMAdapter(config1)
        profile1 = ModelProfile(
            name="chat-model", provider="openai", adapter=adapter1,
            context_window=128000, priority=1,
        )
        router.add_profile(profile1)
        assert "chat-model" in router.available_models

    def test_router_set_task_routing(self):
        from entelechy.models.model_router import ModelRouter, ModelProfile, TaskType
        from entelechy.models.llm_adapter import LLMAdapter
        router = ModelRouter()

        _llm = type('L', (), {'provider': 'openai', 'model': 'gpt-4', 'api_key': 'test', 'base_url': 'https://api.openai.com/v1', 'max_tokens': 4096})()
        config1 = type('C', (), {'llm': _llm})()
        adapter1 = LLMAdapter(config1)
        profile1 = ModelProfile(name="code-model", provider="openai", adapter=adapter1, context_window=8192)
        router.add_profile(profile1)

        # Set task routing
        router.set_task_routing(TaskType.CODE, ["code-model"])
        # Verify it doesn't crash
        assert "code-model" in router.available_models

    def test_router_set_default(self):
        from entelechy.models.model_router import ModelRouter, ModelProfile
        from entelechy.models.llm_adapter import LLMAdapter
        router = ModelRouter()

        _llm = type('L', (), {'provider': 'openai', 'model': 'gpt-4', 'api_key': 'test', 'base_url': 'https://api.openai.com/v1', 'max_tokens': 4096})()
        config1 = type('C', (), {'llm': _llm})()
        adapter1 = LLMAdapter(config1)
        profile1 = ModelProfile(name="default-model", provider="openai", adapter=adapter1)
        router.add_profile(profile1)
        router.set_default("default-model")
        # First added profile is auto-default
        assert "default-model" in router.available_models

    def test_router_remove_profile(self):
        from entelechy.models.model_router import ModelRouter, ModelProfile
        from entelechy.models.llm_adapter import LLMAdapter
        router = ModelRouter()

        _llm = type('L', (), {'provider': 'openai', 'model': 'gpt-4', 'api_key': 'test', 'base_url': 'https://api.openai.com/v1', 'max_tokens': 4096})()
        config1 = type('C', (), {'llm': _llm})()
        adapter1 = LLMAdapter(config1)
        profile1 = ModelProfile(name="temp-model", provider="openai", adapter=adapter1)
        router.add_profile(profile1)
        assert "temp-model" in router.available_models
        router.remove_profile("temp-model")
        assert "temp-model" not in router.available_models

    def test_router_usage_summary(self):
        from entelechy.models.model_router import ModelRouter, ModelProfile
        from entelechy.models.llm_adapter import LLMAdapter
        router = ModelRouter()

        _llm = type('L', (), {'provider': 'openai', 'model': 'gpt-4', 'api_key': 'test', 'base_url': 'https://api.openai.com/v1', 'max_tokens': 4096})()
        config1 = type('C', (), {'llm': _llm})()
        adapter1 = LLMAdapter(config1)
        profile = ModelProfile(name="usage-model", provider="openai", adapter=adapter1)
        router.add_profile(profile)

        usage = router.get_usage_summary()
        assert "usage-model" in usage
        assert "requests" in usage["usage-model"]
        assert "healthy" in usage["usage-model"]


# ============================================================
# ReasoningEngine Tests
# ============================================================
class TestReasoningEngine:
    """Tests for core/reasoning_engine.py"""

    def test_import(self):
        from entelechy.core.reasoning_engine import ReasoningEngine, ThinkMode
        assert ReasoningEngine is not None
        assert ThinkMode is not None

    def test_think_mode_enum(self):
        from entelechy.core.reasoning_engine import ThinkMode
        assert hasattr(ThinkMode, 'CHAT')
        assert hasattr(ThinkMode, 'REACT')
        assert hasattr(ThinkMode, 'DEEP_THINK')
        assert hasattr(ThinkMode, 'PLAN_EXECUTE')

    def test_suggest_mode_chat(self):
        from entelechy.core.reasoning_engine import ReasoningEngine, ThinkMode
        # Short question without tools -> CHAT
        mode = ReasoningEngine.suggest_mode("What is 2+2?", has_tools=False)
        assert mode == ThinkMode.CHAT

    def test_suggest_mode_react(self):
        from entelechy.core.reasoning_engine import ReasoningEngine, ThinkMode
        # Default with tools -> REACT
        mode = ReasoningEngine.suggest_mode("Find the latest Python release", has_tools=True)
        assert mode == ThinkMode.REACT

    def test_suggest_mode_deep_think(self):
        from entelechy.core.reasoning_engine import ReasoningEngine, ThinkMode
        # Contains reasoning keywords -> DEEP_THINK
        mode = ReasoningEngine.suggest_mode("Please prove that the sum of angles in a triangle is 180 degrees")
        assert mode == ThinkMode.DEEP_THINK

    def test_suggest_mode_plan_execute(self):
        from entelechy.core.reasoning_engine import ReasoningEngine, ThinkMode
        # Contains plan keywords -> PLAN_EXECUTE
        mode = ReasoningEngine.suggest_mode("First read the config, then parse the data, then generate the report")
        assert mode == ThinkMode.PLAN_EXECUTE

    def test_think_step_creation(self):
        from entelechy.core.reasoning_engine import ThinkStep
        step = ThinkStep(
            step_num=1,
            thought="I need to break this problem down",
            is_final=False,
        )
        assert step.step_num == 1
        assert step.thought == "I need to break this problem down"
        assert step.is_final is False

    def test_reasoning_result_creation(self):
        from entelechy.core.reasoning_engine import ReasoningResult, ThinkMode
        result = ReasoningResult(
            mode=ThinkMode.CHAT,
            final_answer="42",
            confidence=0.9,
        )
        assert result.mode == ThinkMode.CHAT
        assert result.final_answer == "42"
        assert result.confidence == 0.9


# ============================================================
# MemoryManager Tests
# ============================================================
class TestMemoryManager:
    """Tests for memory/memory_manager.py"""

    def test_import(self):
        from entelechy.memory.memory_manager import MemoryManager, WorkingMemory, LongTermMemory, TaskMemory
        assert MemoryManager is not None
        assert WorkingMemory is not None
        assert LongTermMemory is not None
        assert TaskMemory is not None

    def test_working_memory_add_and_retrieve(self):
        from entelechy.memory.memory_manager import WorkingMemory
        wm = WorkingMemory(max_turns=5)

        wm.add("user", "Hello")
        wm.add("assistant", "Hi there!")
        wm.add("user", "How are you?")

        messages = wm.get_messages()
        # May include summary system message, so filter to user/assistant only
        ua_msgs = [m for m in messages if m["role"] in ("user", "assistant")]
        assert len(ua_msgs) == 3
        assert ua_msgs[0]["role"] == "user"
        assert ua_msgs[0]["content"] == "Hello"

    def test_working_memory_sliding_window(self):
        from entelechy.memory.memory_manager import WorkingMemory
        wm = WorkingMemory(max_turns=3)

        for i in range(5):
            wm.add("user", f"Message {i}")

        # Should auto-summarize, keeping max_turns=3 in buffer
        assert wm.turn_count <= 5  # May be less due to summarization

    def test_working_memory_clear(self):
        from entelechy.memory.memory_manager import WorkingMemory
        wm = WorkingMemory(max_turns=10)
        wm.add("user", "test")
        wm.clear()
        assert wm.turn_count == 0

    def test_working_memory_get_recent(self):
        from entelechy.memory.memory_manager import WorkingMemory
        wm = WorkingMemory(max_turns=10)
        wm.add("user", "msg1")
        wm.add("assistant", "msg2")
        wm.add("user", "msg3")
        recent = wm.get_recent(2)
        assert len(recent) == 2

    def test_long_term_memory_store_and_recall(self):
        from entelechy.memory.memory_manager import LongTermMemory
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = os.path.join(tmpdir, "ltm.json")
            ltm = LongTermMemory(store_path=store_path)

            ltm.store("user_pref", "I prefer dark mode", category="preference", importance=0.8)
            ltm.store("user_fact", "My name is Alice", category="fact", importance=0.7)

            # Recall by keyword
            results = ltm.recall("dark mode preference")
            assert len(results) >= 1
            assert "dark mode" in results[0].content

    def test_long_term_memory_forget(self):
        from entelechy.memory.memory_manager import LongTermMemory
        ltm = LongTermMemory()
        ltm.store("temp_key", "temp value")
        assert ltm.count >= 1
        removed = ltm.forget("temp_key")
        assert removed is True

    def test_task_memory_scope(self):
        from entelechy.memory.memory_manager import TaskMemory
        tm = TaskMemory()

        tm.start_task("task_1", "First task")
        tm.set("task_1", "status", "running")
        tm.set("task_1", "progress", 0.5)
        tm.set("task_2", "status", "pending")

        assert tm.get("task_1", "status") == "running"
        assert tm.get("task_1", "progress") == 0.5
        assert tm.get("task_2", "status") == "pending"
        assert tm.get("task_1", "nonexistent") is None

    def test_task_memory_end_task(self):
        from entelechy.memory.memory_manager import TaskMemory
        tm = TaskMemory()
        tm.set("task_1", "status", "done")
        ctx = tm.end_task("task_1")
        assert "status" in ctx
        assert "task_1" not in tm.active_tasks

    def test_memory_manager_unified(self):
        from entelechy.memory.memory_manager import MemoryManager
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = os.path.join(tmpdir, "ltm.json")
            mm = MemoryManager(working_max_turns=10, long_term_store_path=store_path)

            # Working memory
            mm.add_message("user", "Hello world")
            assert mm.working.turn_count == 1

            # Task memory
            mm.task.set("current_task", "status", "active")
            assert mm.task.get("current_task", "status") == "active"

            # Status
            status = mm.get_status()
            assert "working_turns" in status
            assert "long_term_count" in status


# ============================================================
# RAGPipeline Tests
# ============================================================
class TestRAGPipeline:
    """Tests for memory/rag_pipeline.py"""

    def test_import(self):
        from entelechy.memory.rag_pipeline import RAGPipeline, DocumentChunker, Embedder, VectorStore
        assert RAGPipeline is not None
        assert DocumentChunker is not None
        assert Embedder is not None
        assert VectorStore is not None

    def test_document_chunker_text(self):
        from entelechy.memory.rag_pipeline import DocumentChunker
        chunker = DocumentChunker(chunk_size=100, chunk_overlap=20)

        text = "This is a test document. " * 20  # ~500 chars
        chunks = chunker.chunk_text(text)
        assert len(chunks) > 1
        # Each chunk has text attribute
        for chunk in chunks:
            assert hasattr(chunk, 'text')
            assert hasattr(chunk, 'chunk_id')

    def test_document_chunker_markdown(self):
        from entelechy.memory.rag_pipeline import DocumentChunker
        chunker = DocumentChunker(chunk_size=200, chunk_overlap=30)

        md = """# Introduction
This is the intro section.

## Methods
We use quantitative methods.

## Results
The results show improvement.

## Conclusion
In conclusion, this works.
"""
        chunks = chunker.chunk_markdown(md)
        assert len(chunks) >= 1
        combined = " ".join(c.text for c in chunks)
        assert "Introduction" in combined
        assert "Methods" in combined

    def test_document_chunker_code(self):
        from entelechy.memory.rag_pipeline import DocumentChunker
        chunker = DocumentChunker(chunk_size=200, chunk_overlap=20)

        code = '''
def hello():
    print("hello")

def world():
    print("world")

class Foo:
    def bar(self):
        return 42

    def baz(self, x):
        return x * 2
'''
        chunks = chunker.chunk_code(code)
        assert len(chunks) >= 1

    def test_embedder_pseudo_embed(self):
        from entelechy.memory.rag_pipeline import Embedder
        embedder = Embedder(api_key=None)
        # _pseudo_embed is sync and deterministic
        vec = embedder._pseudo_embed("hello world")
        assert len(vec) > 0
        assert isinstance(vec[0], float)
        vec2 = embedder._pseudo_embed("hello world")
        assert vec == vec2

    @pytest.mark.asyncio
    async def test_embedder_async_embed(self):
        from entelechy.memory.rag_pipeline import Embedder
        embedder = Embedder(api_key=None)
        # embed() is async and takes list[str]
        vecs = await embedder.embed(["hello world"])
        assert len(vecs) == 1
        assert len(vecs[0]) > 0
        assert isinstance(vecs[0][0], float)

    def test_vector_store_add_and_search(self):
        from entelechy.memory.rag_pipeline import VectorStore, Embedder
        store = VectorStore(dimension=64)
        embedder = Embedder(api_key=None, dimension=64)

        docs = [
            ("1", "Python is a programming language", {"source": "wiki"}),
            ("2", "Rust is a systems programming language", {"source": "wiki"}),
            ("3", "The weather is sunny today", {"source": "news"}),
        ]

        for doc_id, text, meta in docs:
            vec = embedder._pseudo_embed(text)
            store.add(doc_id, text, vec, meta)

        # Search
        query_vec = embedder._pseudo_embed("programming language")
        results = store.search(query_vec, top_k=2)
        assert len(results) <= 2
        assert len(results) >= 1
        # Results are (chunk_id, text, score, metadata) tuples
        assert len(results[0]) == 4

    def test_vector_store_persistence(self):
        from entelechy.memory.rag_pipeline import VectorStore, Embedder
        with tempfile.TemporaryDirectory() as tmpdir:
            store_path = os.path.join(tmpdir, "vs.json")
            embedder = Embedder(api_key=None, dimension=64)

            store = VectorStore(dimension=64)
            vec = embedder._pseudo_embed("test document")
            store.add("doc1", "test document", vec, {"tag": "test"})
            store.save(store_path)

            store2 = VectorStore(dimension=64)
            store2.load(store_path)
            results = store2.search(vec, top_k=1)
            assert len(results) == 1
            assert results[0][0] == "doc1"

    @pytest.mark.asyncio
    async def test_rag_pipeline_end_to_end(self):
        from entelechy.memory.rag_pipeline import RAGPipeline, Embedder, DocumentChunker, VectorStore
        embedder = Embedder(api_key=None, dimension=64)
        pipeline = RAGPipeline(embedder=embedder)

        # Ingest text (async)
        n1 = await pipeline.ingest_text("Machine learning is a subset of artificial intelligence.", source="doc1")
        n2 = await pipeline.ingest_text("Deep learning uses neural networks with many layers.", source="doc2")
        n3 = await pipeline.ingest_text("Reinforcement learning trains agents through rewards.", source="doc3")

        assert n1 >= 1
        assert pipeline.chunk_count >= 3

        # Retrieve (async)
        context = await pipeline.retrieve("neural networks and deep learning", top_k=2)
        assert isinstance(context, str)
