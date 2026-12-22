"""Shared test isolation for Entelechy.

Every test run gets its own config/data directory so tests never touch the
developer's real ``~/.config/entelechy``, ``~/.entelechy`` or keychain.
"""
from __future__ import annotations

import os
import shutil
import tempfile
from pathlib import Path

import pytest


@pytest.fixture(scope="session", autouse=True)
def isolate_entelechy_environment():
    """Redirect all data paths to a throw-away directory for the session."""
    root = Path(tempfile.mkdtemp(prefix="entelechy-test-"))
    config_dir = root / "config"
    workspace = root / "workspace"
    generated_dir = config_dir / "generated"
    for directory in (config_dir, workspace, generated_dir):
        directory.mkdir(parents=True, exist_ok=True)

    values = {
        "ENTELECHY_CONFIG_DIR": str(config_dir),
        "ENTELECHY_WORKSPACE": str(workspace),
        "ENTELECHY_GENERATED_DIR": str(generated_dir),
        "ENTELECHY_SECRETS_BACKEND": "file",
    }
    previous = {key: os.environ.get(key) for key in values}
    os.environ.update(values)
    try:
        yield root
    finally:
        for key, value in previous.items():
            if value is None:
                os.environ.pop(key, None)
            else:
                os.environ[key] = value
        shutil.rmtree(root, ignore_errors=True)
