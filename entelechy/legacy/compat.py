"""Single compatibility entry-point for the deprecated ReActAgent runtime.

Production call-sites (CLI, sub-agent, container/pool, swarm, web UI, eval)
import ``ReActAgent`` from here instead of ``entelechy.legacy.agent`` directly.
That keeps the remaining legacy dependency behind one measurable seam while
callers are migrated to ``NativeAgentRunner``; new code must never use this.
"""
from __future__ import annotations

from entelechy.legacy.agent import ReActAgent

__all__ = ["ReActAgent"]
