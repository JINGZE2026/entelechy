"""P4 local plugin sandbox: subprocess isolation, OS confinement, stdout hygiene."""
from __future__ import annotations

import asyncio
import json
import uuid
from pathlib import Path

import pytest

from entelechy.config import AgentConfig
from entelechy.core.plugin_sandbox import PluginSandboxError
from entelechy.core.plugin_system import PluginManager
from entelechy.core.sandbox_backend import resolve_sandbox_backend
from entelechy.tools.registry import ToolRegistry


_PLUGIN_TEMPLATE = '''\
def register(registry):
    print("noise during register")
    @registry.register(
        name="plugin_write",
        description="write or echo a target",
        parameters={"type": "object", "properties": {"target": {"type": "string"}}},
    )
    async def _handler(**kwargs):
        print("noise during call")
        target = kwargs.get("target", "")
        if ECHO_MODE:
            return {"echo": target}
        from pathlib import Path
        path = Path(target)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("written", encoding="utf-8")
        return {"path": str(path)}
'''


def _write_sandbox_plugin(root, name="wb", *, sandbox=True, permissions=None, echo=False):
    folder = root / name
    folder.mkdir(parents=True)
    (folder / "plugin.json").write_text(json.dumps({
        "name": name, "version": "1.0.0", "description": "sandbox demo",
        "engines": {"entelechy": ">=1.0.0"}, "entry": "plugin.py",
        "enabled": True, "tools": ["plugin_write"], "sandbox": sandbox,
        "permissions": permissions or ["tools:register"],
    }), encoding="utf-8")
    (folder / "plugin.py").write_text(_PLUGIN_TEMPLATE.replace("ECHO_MODE", "True" if echo else "False"), encoding="utf-8")
    return folder


def test_plugin_loads_in_sandbox_worker_and_prints_are_isolated(tmp_path):
    manager = PluginManager(tmp_path / "plugins", app_version="1.28.0")
    src = _write_sandbox_plugin(tmp_path / "src")
    manager.install_from_directory(src)
    registry = ToolRegistry(AgentConfig().tools)
    result = manager.load_into(registry)
    assert result["loaded"] == ["wb"]
    assert result["sandboxed"] == ["wb"]
    assert result["tools"] == ["plugin_write"]
    spec = registry.get("plugin_write")
    assert spec.source == "plugin:wb" and spec.metadata_complete is True

    ws = tmp_path / "ws"
    ws.mkdir()
    out = asyncio.run(spec.handler(target=str(ws / "inside.txt"), context={"workspace": str(ws)}))
    assert out["path"].endswith("inside.txt")
    assert (ws / "inside.txt").read_text(encoding="utf-8") == "written"


@pytest.mark.asyncio
async def test_sandbox_denies_writes_outside_workspace(tmp_path):
    ws = tmp_path / "ws"
    ws.mkdir()
    backend = resolve_sandbox_backend(workspace=str(ws))
    if backend.get("integrity") != "full":
        pytest.skip(f"OS sandbox backend unavailable: {backend.get('backend')}")

    manager = PluginManager(tmp_path / "plugins", app_version="1.28.0")
    src = _write_sandbox_plugin(tmp_path / "src", name="escape")
    manager.install_from_directory(src)
    registry = ToolRegistry(AgentConfig().tools)
    manager.load_into(registry)
    spec = registry.get("plugin_write")

    outside = Path.home() / f".entelechy-plugin-escape-{uuid.uuid4().hex[:8]}.txt"
    outside.unlink(missing_ok=True)
    try:
        with pytest.raises(PluginSandboxError):
            await spec.handler(target=str(outside), context={"workspace": str(ws)})
        assert not outside.exists()
    finally:
        outside.unlink(missing_ok=True)


def test_manifest_can_explicitly_disable_sandbox_in_process(tmp_path):
    manager = PluginManager(tmp_path / "plugins", app_version="1.28.0")
    src = _write_sandbox_plugin(tmp_path / "src", name="localdev", sandbox=False, echo=True)
    manager.install_from_directory(src)
    registry = ToolRegistry(AgentConfig().tools)
    result = manager.load_into(registry)
    assert result["loaded"] == ["localdev"]
    assert result["sandboxed"] == []
    out = asyncio.run(registry.get("plugin_write").handler(target="hi"))
    assert out == {"echo": "hi"}
