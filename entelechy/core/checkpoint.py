"""Agent pause/resume with state serialization.

Enables saving and restoring the full agent state, including
conversation history, tool cache, and execution progress.
This allows agents to be paused mid-execution and resumed later.

Usage:
    from entelechy.core.checkpoint import CheckpointManager

    mgr = CheckpointManager(checkpoint_dir="checkpoints")

    # Save agent state
    checkpoint_id = await mgr.save(agent, session_id="abc123")

    # List checkpoints
    checkpoints = mgr.list()

    # Restore agent state
    await mgr.restore(agent, checkpoint_id)
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _message_to_dict(message: Any) -> dict[str, Any]:
    return {
        "role": message.role,
        "content": message.content,
        "name": message.name,
        "tool_call_id": message.tool_call_id,
        "tool_calls": [
            {"id": call.id, "name": call.name, "arguments": call.arguments}
            for call in (message.tool_calls or [])
        ] if message.tool_calls else None,
    }


def _message_from_dict(data: dict[str, Any]):
    from entelechy.models.llm_adapter import Message, ToolCall

    tool_calls = None
    if data.get("tool_calls"):
        tool_calls = [
            ToolCall(id=str(call.get("id", "")), name=str(call.get("name", "")), arguments=str(call.get("arguments", "")))
            for call in data["tool_calls"]
            if isinstance(call, dict)
        ]
    return Message(
        role=data.get("role", "user"),
        content=str(data.get("content", "")),
        name=data.get("name"),
        tool_calls=tool_calls,
        tool_call_id=data.get("tool_call_id"),
    )


@dataclass
class CheckpointMeta:
    """Metadata for a saved checkpoint."""

    id: str
    session_id: str
    created_at: float
    history_length: int
    label: str | None = None

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "session_id": self.session_id,
            "created_at": self.created_at,
            "history_length": self.history_length,
            "label": self.label,
        }


class CheckpointManager:
    """Manages agent state serialization for pause/resume.

    Saves agent state as JSON files in a checkpoint directory.
    Each checkpoint contains:
    - Conversation history
    - Tool result cache
    - Last history mode
    - Native tools flag
    - Custom metadata
    """

    def __init__(self, checkpoint_dir: str = "checkpoints") -> None:
        self.checkpoint_dir = Path(checkpoint_dir)
        self.checkpoint_dir.mkdir(parents=True, exist_ok=True)

    async def save(
        self,
        agent,
        session_id: str = "",
        label: str | None = None,
        extra: dict[str, Any] | None = None,
    ) -> str:
        """Save agent state to a checkpoint file.

        Args:
            agent: ReActAgent instance to save.
            session_id: Optional session identifier.
            label: Optional human-readable label.
            extra: Optional extra data to include.

        Returns:
            Checkpoint ID (filename without extension).
        """
        import hashlib
        timestamp = str(time.time()).encode()
        checkpoint_id = hashlib.md5(timestamp, usedforsecurity=False).hexdigest()[:12]

        state = {
            "version": 1,
            "checkpoint_id": checkpoint_id,
            "session_id": session_id,
            "label": label,
            "created_at": time.time(),
            "conversation_history": [_message_to_dict(m) for m in agent._conversation_history],
            "active_stream": {
                "task": getattr(agent, "_active_stream_task", None),
                "messages": [_message_to_dict(m) for m in (
                    getattr(agent, "_active_stream_checkpoint_messages", None)
                    or getattr(agent, "_active_stream_messages", [])
                )],
            } if getattr(agent, "_active_stream_task", None) and (
                getattr(agent, "_active_stream_checkpoint_messages", None)
                or getattr(agent, "_active_stream_messages", None)
            ) else None,
            "last_history_mode": agent._last_history_mode,
            "use_native_tools": agent.use_native_tools,
            "tool_cache": {
                k: {"result": v[0], "timestamp": v[1]}
                for k, v in agent._tool_result_cache.items()
            },
            "extra": extra or {},
        }

        path = self.checkpoint_dir / f"{checkpoint_id}.json"
        with open(path, "w", encoding="utf-8") as f:
            json.dump(state, f, ensure_ascii=False, indent=2, default=str)

        logger.info("Checkpoint saved: %s (history: %d items)", checkpoint_id, len(agent._conversation_history))
        return checkpoint_id

    async def restore(self, agent, checkpoint_id: str) -> bool:
        """Restore agent state from a checkpoint.

        Args:
            agent: ReActAgent instance to restore into.
            checkpoint_id: Checkpoint ID to load.

        Returns:
            True if restore succeeded, False otherwise.
        """
        path = self.checkpoint_dir / f"{checkpoint_id}.json"
        if not path.exists():
            logger.error("Checkpoint not found: %s", checkpoint_id)
            return False

        try:
            with open(path, "r", encoding="utf-8") as f:
                state = json.load(f)

            # Restore conversation history
            history = [_message_from_dict(m) for m in state.get("conversation_history", []) if isinstance(m, dict)]
            agent._conversation_history = history

            active = state.get("active_stream") or {}
            active_messages = active.get("messages", []) if isinstance(active, dict) else []
            agent._active_stream_task = active.get("task") if isinstance(active, dict) else None
            agent._active_stream_messages = [
                _message_from_dict(m) for m in active_messages if isinstance(m, dict)
            ]
            agent._active_stream_checkpoint_messages = list(agent._active_stream_messages)

            # Restore other state
            agent._last_history_mode = state.get("last_history_mode")
            agent.use_native_tools = state.get("use_native_tools", True)

            # Restore tool cache
            cache = {}
            for k, v in state.get("tool_cache", {}).items():
                cache[k] = (v["result"], v["timestamp"])
            agent._tool_result_cache = cache

            logger.info("Checkpoint restored: %s (history: %d items)", checkpoint_id, len(history))
            return True

        except Exception as exc:
            logger.exception("Failed to restore checkpoint %s: %s", checkpoint_id, exc)
            return False

    def list(self) -> list[CheckpointMeta]:
        """List all available checkpoints, newest first."""
        checkpoints = []
        for path in sorted(self.checkpoint_dir.glob("*.json"), reverse=True):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                checkpoints.append(CheckpointMeta(
                    id=data["checkpoint_id"],
                    session_id=data.get("session_id", ""),
                    created_at=data.get("created_at", 0),
                    history_length=len(data.get("conversation_history", [])),
                    label=data.get("label"),
                ))
            except Exception:
                continue
        return checkpoints

    def delete(self, checkpoint_id: str) -> bool:
        """Delete a checkpoint file."""
        path = self.checkpoint_dir / f"{checkpoint_id}.json"
        if path.exists():
            path.unlink()
            return True
        return False

    def get_info(self, checkpoint_id: str) -> dict | None:
        """Get detailed info about a checkpoint without restoring."""
        path = self.checkpoint_dir / f"{checkpoint_id}.json"
        if not path.exists():
            return None
        try:
            with open(path, "r", encoding="utf-8") as f:
                return json.load(f)
        except Exception:
            return None
