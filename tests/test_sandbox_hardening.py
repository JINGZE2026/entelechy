"""Sandbox hardening tests for tools/code_execute.py.

Verifies the two-layer defense:
1. AST gate blocks dangerous attribute sinks (os.system, subprocess, ...)
   even though os/sys remain importable for read-only use.
2. Execution reports the OS-level sandbox level actually used.
"""
import pytest


@pytest.mark.asyncio
async def test_os_system_blocked():
    """os.system must be rejected at the AST gate (no process escape)."""
    from entelechy.tools.code_execute import code_execute
    result = await code_execute(code="import os\nos.system('echo pwned')")
    assert result["success"] is False
    assert "not allowed" in result["stderr"]


@pytest.mark.asyncio
async def test_subprocess_import_blocked():
    """import subprocess must be rejected (the old escape route)."""
    from entelechy.tools.code_execute import code_execute
    result = await code_execute(code="import subprocess\nsubprocess.run(['ls'])")
    assert result["success"] is False
    assert "not allowed" in result["stderr"]


@pytest.mark.asyncio
async def test_shutil_rmtree_blocked():
    """import shutil must be rejected (filesystem destruction)."""
    from entelechy.tools.code_execute import code_execute
    result = await code_execute(code="import shutil\nshutil.rmtree('/tmp/x')")
    assert result["success"] is False
    assert "not allowed" in result["stderr"]


@pytest.mark.asyncio
async def test_os_popen_blocked():
    from entelechy.tools.code_execute import code_execute
    result = await code_execute(code="import os\nos.popen('id')")
    assert result["success"] is False
    assert "not allowed" in result["stderr"]


@pytest.mark.asyncio
async def test_from_os_import_system_blocked():
    """Direct alias import of a sink must be rejected too."""
    from entelechy.tools.code_execute import code_execute
    result = await code_execute(code="from os import system\nsystem('echo hi')")
    assert result["success"] is False
    assert "not allowed" in result["stderr"]


@pytest.mark.asyncio
async def test_getattr_escape_blocked():
    """getattr(os, 'system') dynamic escape must be rejected."""
    from entelechy.tools.code_execute import code_execute
    result = await code_execute(code="import os\ngetattr(os, 'system')('echo hi')")
    assert result["success"] is False
    assert "not allowed" in result["stderr"]


@pytest.mark.asyncio
async def test_os_read_only_usage_allowed():
    """Read-only os/sys usage (os.name, os.path.join) stays allowed."""
    from entelechy.tools.code_execute import code_execute
    result = await code_execute(code="import os\nprint(os.path.join('a', 'b'))")
    assert result["success"] is True
    assert "a/b" in result["stdout"]


@pytest.mark.asyncio
async def test_sandbox_level_reported():
    """Execution must report which isolation level was used."""
    from entelechy.tools.code_execute import code_execute
    result = await code_execute(code="print(1)")
    assert result["success"] is True
    assert result.get("sandbox_level") in ("docker", "subprocess", "none")


@pytest.mark.asyncio
async def test_timeout_reported():
    from entelechy.tools.code_execute import code_execute
    result = await code_execute(code="import time\ntime.sleep(5)", timeout=1)
    assert result["success"] is False
    assert result.get("timed_out") is True
