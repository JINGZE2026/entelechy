"""Shared location for agent-generated artifacts (images, etc.).

Both the tool layer (which writes generated files) and the API server
(which serves them back to the desktop client) import from here so the
path is defined in exactly one place.
"""
from __future__ import annotations

from pathlib import Path

from entelechy.config import get_data_paths


def get_generated_dir() -> Path:
    """Resolve (and create) the directory for generated artifacts."""
    p = get_data_paths().generated_dir
    p.mkdir(parents=True, exist_ok=True)
    return p
