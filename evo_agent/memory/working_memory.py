"""Working memory: short-term context manager with sliding window."""
from __future__ import annotations

import logging
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


class WorkingMemory:
    """Short-term context manager with a fixed-size sliding window."""

    def __init__(self, window_size: int = 10) -> None:
        self.window_size = window_size
        self._turns: list[dict] = []

    def add_turn(self, role: str, content: str, metadata: dict | None = None) -> None:
        """Add a new turn to working memory, discarding oldest if over window size."""
        turn = {
            "role": role,
            "content": content,
            "timestamp": datetime.now(timezone.utc).isoformat(),
            "metadata": metadata or {},
        }
        self._turns.append(turn)
        if len(self._turns) > self.window_size:
            self._turns.pop(0)

    def get_context(self) -> list[dict]:
        """Return recent turns (up to window_size)."""
        return list(self._turns)

    def get_summary(self, max_chars: int = 2000) -> str:
        """Return a formatted context string of recent turns, truncated to max_chars."""
        lines: list[str] = []
        for turn in self._turns:
            role = turn["role"]
            content = turn["content"]
            lines.append(f"[{role}] {content}")
        summary = "\n".join(lines)
        if len(summary) > max_chars:
            # Keep the most recent context (end of string)
            summary = summary[-max_chars:]
        return summary

    def clear(self) -> None:
        """Clear all turns from working memory."""
        self._turns.clear()
