"""Entelechy - The Self-Evolving AI Agent.

Entelechy is a self-evolving cognitive agent based on Aristotelian philosophy,
featuring a five-layer memory architecture, three-engine evolution system,
and Harness Engineering constraint framework.

Usage:
    from entelechy import ReActAgent, AgentConfig
    config = AgentConfig.load_default()
    agent = ReActAgent(config)
"""

from __future__ import annotations

import os as _os
from pathlib import Path as _Path


def _configure_matplotlib_cache() -> None:
    """Keep matplotlib's font cache in a stable, shared app cache directory.

    Without MPLCONFIGDIR the first chart render in a fresh/frozen backend
    rebuilds the font cache (~27s in the packaged sidecar) and can exceed
    short HTTP client timeouts.  Sharing ~/.entelechy/mplconfig also lets the
    frozen sidecar, managed science venv and code sandbox reuse one cache.
    """
    try:
        cache = _Path(_os.path.expanduser("~")) / ".entelechy" / "mplconfig"
        cache.mkdir(parents=True, exist_ok=True)
        _os.environ.setdefault("MPLCONFIGDIR", str(cache))
    except Exception:
        pass


_configure_matplotlib_cache()

__version__ = "1.28.0"
__author__ = "丝路新途团队"
__description__ = "Entelechy - The Self-Evolving AI Agent"

# Core exports
from entelechy.config import AgentConfig, LLMConfig, MemoryConfig, EvolutionConfig
from entelechy.legacy.agent import ReActAgent
from entelechy.core.result import AgentResult
from entelechy.models.llm_adapter import LLMAdapter, Message, LLMResponse

__all__ = [
    "__version__",
    "__author__",
    "__description__",
    "AgentConfig",
    "LLMConfig",
    "MemoryConfig",
    "EvolutionConfig",
    "ReActAgent",
    "AgentResult",
    "LLMAdapter",
    "Message",
    "LLMResponse",
]
