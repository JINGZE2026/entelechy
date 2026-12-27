"""Compaction lifecycle events are durable and observable."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from entelechy.core.run_store import RunStore
from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
from entelechy.models.llm_adapter import Message


class _Gateway:
    async def complete(self, messages, tools=None):
        raise AssertionError("compaction test must not call the model")


class _Executor:
    registry = None


def _runner(tmp_path, compressor):
    store = RunStore(tmp_path / "compact.db")
    runner = NativeAgentRunner(
        store=store,
        gateway=_Gateway(),
        executor=_Executor(),
        policy=AgentRuntimePolicy(
            enable_planning=False,
            enable_rubric_gate=False,
            enable_learning_loop=False,
            compress_at_tokens=100,
        ),
        context={"workspace": str(tmp_path), "workspace_trusted": True},
    )
    runner._compressor = compressor
    run = store.create_run(session_id="s", spec={"task": "compact"})
    return runner, store, run["run_id"]


@pytest.mark.asyncio
async def test_compaction_emits_started_summary_finished(tmp_path):
    class Compressor:
        last_metrics = SimpleNamespace(
            original_messages=8, original_tokens=1000,
            compressed_tokens=300, compression_ratio=0.3,
            key_facts_preserved=2,
        )

        def should_compress(self, messages):
            return True

        async def compress(self, messages):
            return messages[:4]

    runner, store, run_id = _runner(tmp_path, Compressor())
    messages = [Message(role="user", content=f"m{i}") for i in range(8)]

    result = await runner._maybe_compress(run_id, messages)
    events = store.get_events(run_id)
    types = [
        e["type"] for e in events
        if e["type"] == "run.context_compressed" or e["type"].startswith("run.compaction_")
    ]

    assert len(result) == 4
    assert types == [
        "run.compaction_started",
        "run.context_compressed",
        "run.compaction_finished",
    ]
    assert events[-1]["payload"]["ok"] is True


@pytest.mark.asyncio
async def test_compaction_failure_is_recorded(tmp_path):
    class BrokenCompressor:
        last_metrics = None

        def should_compress(self, messages):
            return True

        async def compress(self, messages):
            raise RuntimeError("summary failed")

    runner, store, run_id = _runner(tmp_path, BrokenCompressor())
    messages = [Message(role="user", content=f"m{i}") for i in range(8)]

    result = await runner._maybe_compress(run_id, messages)
    types = [
        e["type"] for e in store.get_events(run_id)
        if e["type"].startswith("run.compaction_")
    ]

    assert result == messages
    assert types == ["run.compaction_started", "run.compaction_finished"]
    assert store.get_events(run_id)[-1]["payload"]["ok"] is False
