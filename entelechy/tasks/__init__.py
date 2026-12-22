"""Persistent task queue primitives."""

from __future__ import annotations

from entelechy.tasks.store import ACTIVE_STATES, TERMINAL_STATES, TaskStore

__all__ = ["TaskStore", "ACTIVE_STATES", "TERMINAL_STATES"]
