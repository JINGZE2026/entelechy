"""Unified memory manager integrating working, long-term, and task memory.

This module wires the existing memory subsystems into a single coherent
interface that the Agent loop can call.

Memory layers:
1. WorkingMemory (short-term): conversation buffer with sliding window + auto-summary
2. LongTermMemory: vector-backed persistent memory (FAISS/Chroma)
3. TaskMemory: task-scoped context that persists across turns
"""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from ..models.llm_adapter import LLMAdapter, Message

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Working Memory (short-term conversation buffer)
# ---------------------------------------------------------------------------

@dataclass
class WorkingMemory:
    """Short-term conversation memory with sliding window and auto-summarization.

    Keeps the most recent N turns verbatim, and maintains a running summary
    of older turns to preserve context without blowing up token budget.
    """
    max_turns: int = 20          # Max verbatim turns to keep
    summary_turns: int = 5       # Turns before starting to summarize
    _buffer: list[dict] = field(default_factory=list)  # [{"role":..., "content":..., "ts":...}]
    _summary: str = ""

    def add(self, role: str, content: str) -> None:
        """Add a message to working memory."""
        self._buffer.append({
            "role": role,
            "content": content,
            "ts": time.time(),
        })
        # Auto-summarize if buffer exceeds max_turns
        if len(self._buffer) > self.max_turns + self.summary_turns:
            self._auto_summarize()

    def _auto_summarize(self) -> None:
        """Summarize oldest turns and remove them from buffer."""
        # Keep the most recent max_turns, summarize the rest
        to_summarize = self._buffer[:-self.max_turns]
        self._buffer = self._buffer[-self.max_turns:]
        # Build text from old turns
        old_text = "\n".join(
            f"{m['role']}: {m['content'][:200]}" for m in to_summarize
        )
        if self._summary:
            self._summary = f"{self._summary}\n---\nLater discussion:\n{old_text}"
        else:
            self._summary = f"Earlier discussion summary:\n{old_text}"
        # Keep summary manageable
        if len(self._summary) > 2000:
            self._summary = self._summary[-2000:]

    def get_messages(self) -> list[dict]:
        """Get all messages for LLM context (summary + buffer)."""
        result = []
        if self._summary:
            result.append({
                "role": "system",
                "content": f"[Conversation Summary]\n{self._summary}",
            })
        result.extend(self._buffer)
        return result

    def get_recent(self, n: int = 1) -> list[dict]:
        """Get the N most recent messages."""
        return self._buffer[-n:]

    @property
    def turn_count(self) -> int:
        return len(self._buffer)

    def clear(self) -> None:
        self._buffer.clear()
        self._summary = ""

    def to_dict(self) -> dict:
        return {
            "buffer": self._buffer,
            "summary": self._summary,
        }

    @classmethod
    def from_dict(cls, data: dict) -> WorkingMemory:
        wm = cls()
        wm._buffer = data.get("buffer", [])
        wm._summary = data.get("summary", "")
        return wm


# ---------------------------------------------------------------------------
# Long-Term Memory (persistent facts about the user/world)
# ---------------------------------------------------------------------------

@dataclass
class MemoryEntry:
    """A single long-term memory entry."""
    key: str
    content: str
    category: str = "general"    # general, preference, fact, procedure
    importance: float = 0.5      # 0.0 - 1.0
    created_at: float = 0.0
    accessed_at: float = 0.0
    access_count: int = 0


class LongTermMemory:
    """Persistent long-term memory backed by a JSON file.

    For production use, this should be replaced with a vector store
    (FAISS/Chroma) for semantic search. This implementation provides
    a working foundation with keyword-based retrieval.
    """

    def __init__(self, store_path: str | None = None) -> None:
        self._store_path = Path(store_path) if store_path else None
        self._entries: dict[str, MemoryEntry] = {}
        self._load()

    def _load(self) -> None:
        """Load memories from disk."""
        if self._store_path and self._store_path.exists():
            try:
                data = json.loads(self._store_path.read_text(encoding="utf-8"))
                for item in data:
                    entry = MemoryEntry(
                        key=item["key"],
                        content=item["content"],
                        category=item.get("category", "general"),
                        importance=item.get("importance", 0.5),
                        created_at=item.get("created_at", 0),
                        accessed_at=item.get("accessed_at", 0),
                        access_count=item.get("access_count", 0),
                    )
                    self._entries[entry.key] = entry
            except Exception as exc:
                logger.warning("Failed to load long-term memory: %s", exc)

    def _save(self) -> None:
        """Persist memories to disk."""
        if not self._store_path:
            return
        try:
            self._store_path.parent.mkdir(parents=True, exist_ok=True)
            data = [
                {
                    "key": e.key,
                    "content": e.content,
                    "category": e.category,
                    "importance": e.importance,
                    "created_at": e.created_at,
                    "accessed_at": e.accessed_at,
                    "access_count": e.access_count,
                }
                for e in self._entries.values()
            ]
            self._store_path.write_text(
                json.dumps(data, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except Exception as exc:
            logger.warning("Failed to save long-term memory: %s", exc)

    def store(
        self,
        key: str,
        content: str,
        category: str = "general",
        importance: float = 0.5,
    ) -> None:
        """Store a memory entry."""
        now = time.time()
        if key in self._entries:
            entry = self._entries[key]
            entry.content = content
            entry.category = category
            entry.importance = max(entry.importance, importance)
            entry.accessed_at = now
        else:
            self._entries[key] = MemoryEntry(
                key=key, content=content, category=category,
                importance=importance, created_at=now, accessed_at=now,
            )
        self._save()

    def recall(self, query: str, top_k: int = 5, category: str | None = None) -> list[MemoryEntry]:
        """Retrieve relevant memories by keyword matching.

        For production, replace with embedding-based similarity search.
        """
        query_lower = query.lower()
        query_words = set(query_lower.split())
        scored: list[tuple[float, MemoryEntry]] = []

        for entry in self._entries.values():
            if category and entry.category != category:
                continue
            # Simple keyword matching + importance weighting
            content_lower = entry.content.lower()
            key_lower = entry.key.lower()
            overlap = len(query_words & (set(content_lower.split()) | set(key_lower.split())))
            # Time decay: newer memories get slight boost
            age_hours = (time.time() - entry.created_at) / 3600
            time_boost = max(0.5, 1.0 - age_hours / 720)  # Decay over 30 days
            # Access frequency boost
            freq_boost = min(1.0 + entry.access_count * 0.1, 2.0)
            score = (overlap * 0.5 + entry.importance * 0.3 + time_boost * 0.1 + freq_boost * 0.1)

            if overlap > 0 or entry.importance > 0.7:
                scored.append((score, entry))

        scored.sort(key=lambda x: x[0], reverse=True)
        results = [e for _, e in scored[:top_k]]
        # Update access stats
        for entry in results:
            entry.accessed_at = time.time()
            entry.access_count += 1
        self._save()
        return results

    def forget(self, key: str) -> bool:
        """Delete a memory entry."""
        if key in self._entries:
            del self._entries[key]
            self._save()
            return True
        return False

    @property
    def count(self) -> int:
        return len(self._entries)


# ---------------------------------------------------------------------------
# Task Memory (task-scoped context)
# ---------------------------------------------------------------------------

class TaskMemory:
    """Task-scoped memory that persists across turns within a task.

    Each task has its own namespace. Useful for multi-step operations
    where context needs to be carried forward.
    """

    def __init__(self) -> None:
        self._tasks: dict[str, dict[str, Any]] = {}

    def start_task(self, task_id: str, description: str = "") -> None:
        """Start a new task context."""
        self._tasks[task_id] = {
            "_description": description,
            "_started_at": time.time(),
        }

    def set(self, task_id: str, key: str, value: Any) -> None:
        """Store a value in task context."""
        if task_id not in self._tasks:
            self.start_task(task_id)
        self._tasks[task_id][key] = value

    def get(self, task_id: str, key: str, default: Any = None) -> Any:
        """Retrieve a value from task context."""
        return self._tasks.get(task_id, {}).get(key, default)

    def get_all(self, task_id: str) -> dict[str, Any]:
        """Get all context for a task."""
        return dict(self._tasks.get(task_id, {}))

    def end_task(self, task_id: str) -> dict[str, Any]:
        """End a task and return its context."""
        return self._tasks.pop(task_id, {})

    @property
    def active_tasks(self) -> list[str]:
        return list(self._tasks.keys())


# ---------------------------------------------------------------------------
# Unified Memory Manager
# ---------------------------------------------------------------------------

class MemoryManager:
    """Unified interface to all memory subsystems.

    This is the primary interface that the Agent loop uses.

    Usage:
        mm = MemoryManager(config)
        mm.working.add("user", "Hello!")
        memories = mm.long_term.recall("user preferences")
        mm.task.set("task_1", "step", 3)
    """

    def __init__(
        self,
        working_max_turns: int = 20,
        long_term_store_path: str | None = None,
    ) -> None:
        self.working = WorkingMemory(max_turns=working_max_turns)
        self.long_term = LongTermMemory(store_path=long_term_store_path)
        self.task = TaskMemory()

    def add_message(self, role: str, content: str) -> None:
        """Add a message to working memory (convenience)."""
        self.working.add(role, content)

    def get_context_for_llm(self) -> list[dict]:
        """Get the full context for LLM: long-term recall + working memory."""
        context = []
        # Add relevant long-term memories as system context
        recent_msg = ""
        if self.working._buffer:
            last = self.working._buffer[-1]
            recent_msg = last.get("content", "")
        if recent_msg:
            memories = self.long_term.recall(recent_msg, top_k=3)
            if memories:
                mem_text = "\n".join(f"- {m.content}" for m in memories)
                context.append({
                    "role": "system",
                    "content": f"[Relevant Memories]\n{mem_text}",
                })
        # Add working memory
        context.extend(self.working.get_messages())
        return context

    def remember_important(self, content: str, key: str | None = None) -> None:
        """Auto-detect and store important information.

        Called after each assistant response to extract facts worth
        remembering long-term.
        """
        # Simple heuristic: store if content contains facts/preferences
        importance_indicators = [
            "i prefer", "i like", "i hate", "i always",
            "my name is", "i work at", "i use",
            "我喜欢", "我偏好", "我讨厌", "我叫",
            "我的名字", "我在", "我使用",
            "remember", "记住", "note that",
        ]
        content_lower = content.lower()
        should_store = any(ind in content_lower for ind in importance_indicators)

        if should_store:
            store_key = key or f"auto_{int(time.time())}"
            category = "preference" if any(
                w in content_lower for w in ["prefer", "like", "hate", "喜欢", "偏好"]
            ) else "fact"
            self.long_term.store(store_key, content, category=category, importance=0.7)

    def get_status(self) -> dict:
        """Get memory system status."""
        return {
            "working_turns": self.working.turn_count,
            "working_summary_len": len(self.working._summary),
            "long_term_count": self.long_term.count,
            "active_tasks": self.task.active_tasks,
        }

    def save_state(self, path: str) -> None:
        """Save entire memory state to disk."""
        state = {
            "working": self.working.to_dict(),
            # Long-term memory saves itself
            "task": {
                tid: ctx for tid, ctx in self.task._tasks.items()
            },
        }
        Path(path).write_text(
            json.dumps(state, ensure_ascii=False, indent=2, default=str),
            encoding="utf-8",
        )

    def load_state(self, path: str) -> None:
        """Load memory state from disk."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            if "working" in data:
                self.working = WorkingMemory.from_dict(data["working"])
            if "task" in data:
                for tid, ctx in data["task"].items():
                    self.task._tasks[tid] = ctx
        except Exception as exc:
            logger.warning("Failed to load memory state: %s", exc)
