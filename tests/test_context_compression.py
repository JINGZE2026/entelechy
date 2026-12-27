"""Context compression must preserve assistant/tool-call pairing."""
from __future__ import annotations

from types import SimpleNamespace

import pytest

from entelechy.core.context_compressor import ContextCompressor
from entelechy.models.llm_adapter import Message, ToolCall


class _Summarizer:
    max_input_tokens = 100000

    def __init__(self):
        self.calls = 0

    async def chat_async(self, messages):
        self.calls += 1
        if self.calls == 1:
            return SimpleNamespace(content='[{"content":"kept fact","category":"general","importance":0.8}]')
        return SimpleNamespace(content="short summary")


def _orphan_tools(messages: list[Message]) -> list[str]:
    available: set[str] = set()
    orphans: list[str] = []
    for msg in messages:
        if msg.role == "assistant" and msg.tool_calls:
            available = {tc.id for tc in msg.tool_calls}
        elif msg.role == "tool":
            if msg.tool_call_id not in available:
                orphans.append(str(msg.tool_call_id))
        elif msg.role != "tool":
            available = set()
    return orphans


def _tool_history() -> list[Message]:
    first = [ToolCall(id=f"c{i}", name="demo", arguments="{}") for i in range(1, 5)]
    second = [ToolCall(id=f"c{i}", name="demo", arguments="{}") for i in range(5, 9)]
    messages = [
        Message(role="system", content="system"),
        Message(role="user", content="do work"),
        Message(role="assistant", content="", tool_calls=first),
    ]
    messages += [Message(role="tool", content="x" * 1500, tool_call_id=f"c{i}") for i in range(1, 5)]
    messages += [Message(role="assistant", content="", tool_calls=second)]
    messages += [Message(role="tool", content="y" * 1500, tool_call_id=f"c{i}") for i in range(5, 9)]
    return messages


def test_split_messages_keeps_tool_call_groups_together():
    compressor = ContextCompressor(_Summarizer(), recent_turns_to_keep=1)
    system, old, recent = compressor._split_messages(_tool_history())

    assert system and old and recent
    assert recent[0].role == "assistant" and recent[0].tool_calls
    assert _orphan_tools(system + recent) == []
    assert _orphan_tools(system + old + recent) == []


@pytest.mark.asyncio
async def test_compress_never_emits_orphan_tool_messages():
    compressor = ContextCompressor(_Summarizer(), recent_turns_to_keep=1)
    compressed = await compressor.compress(_tool_history())

    assert _orphan_tools(compressed) == []
    # The two assistant tool-call batches and their results must stay intact.
    assistant_calls = [m for m in compressed if m.role == "assistant" and m.tool_calls]
    assert assistant_calls
    for msg in compressed:
        if msg.role == "tool":
            assert any(tc.id == msg.tool_call_id for a in assistant_calls for tc in (a.tool_calls or []))
