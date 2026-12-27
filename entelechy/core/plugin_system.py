"""P1-5: 插件 manifest 与版本兼容边界（在 ToolSpec 之上的扩展层）。

借鉴 DeepSeek Harness profile/bundle 的版本约束与 Hermes 的 provider 插件边界，
但保持轻量：
- 插件 = 目录内 ``plugin.json``（manifest）+ 可选 ``plugin.py``（``register(registry)``）；
- manifest 必须声明 ``engines.entelechy`` 版本约束（如 ``>=1.6.0`` / ``^1.6.0``），
  不兼容的插件拒绝安装/加载，并在 ``discover()`` 中如实标注 ``compatible: false``；
- 插件工具以 ``source="plugin:<name>"`` 注册，便于审计与卸载；
- 加载失败隔离在单个插件内，不影响内置工具与其它插件。
"""
from __future__ import annotations

import importlib.util
import json
import logging
import os
import re
import shutil
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

_VERSION_RE = re.compile(r"^(\d+)(?:\.(\d+))?(?:\.(\d+))?")


def _parse_version(text: str) -> tuple[int, int, int]:
    m = _VERSION_RE.match(str(text or "").strip())
    if not m:
        raise ValueError(f"invalid version: {text!r}")
    return int(m.group(1)), int(m.group(2) or 0), int(m.group(3) or 0)


def _compare(a: tuple[int, int, int], b: tuple[int, int, int]) -> int:
    return (a > b) - (a < b)


def version_satisfies(version: str, constraint: str) -> bool:
    """Check a simple semver constraint: ``>=1.6.0``, ``>=1.5,<2.0``, ``^1.6.0``."""
    const = str(constraint or "").strip()
    if not const or const == "*":
        return True
    current = _parse_version(version)
    for part in [p.strip() for p in const.split(",") if p.strip()]:
        if part.startswith("^"):
            base = _parse_version(part[1:])
            if _compare(current, base) < 0:
                return False
            if base[0] == 0:
                upper = (0, base[1] + 1, 0)
            else:
                upper = (base[0] + 1, 0, 0)
            if _compare(current, upper) >= 0:
                return False
            continue
        m = re.match(r"^(>=|<=|>|<|=)?\s*(.+)$", part)
        if not m:
            return False
        op = m.group(1) or ">="
        target = _parse_version(m.group(2))
        cmp = _compare(current, target)
        if op == ">=" and cmp < 0:
            return False
        if op == ">" and cmp <= 0:
            return False
        if op == "<=" and cmp > 0:
            return False
        if op == "<" and cmp >= 0:
            return False
        if op == "=" and cmp != 0:
            return False
    return True


@dataclass
class PluginManifest:
    name: str
    version: str = "0.0.0"
    description: str = ""
    entry: str = "plugin.py"
    engines: dict[str, str] = field(default_factory=dict)
    tools: list[str] = field(default_factory=list)
    permissions: list[str] = field(default_factory=list)
    sandbox: bool = True
    enabled: bool = True
    source_path: str = ""
    installed_at: float = 0.0
    compatible: bool = True
    reason: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "name": self.name,
            "version": self.version,
            "description": self.description,
            "entry": self.entry,
            "engines": dict(self.engines),
            "tools": list(self.tools),
            "permissions": list(self.permissions),
            "sandbox": self.sandbox,
            "enabled": self.enabled,
            "source_path": self.source_path,
            "installed_at": self.installed_at,
            "compatible": self.compatible,
            "reason": self.reason,
        }


class PluginError(ValueError):
    """Raised for invalid or incompatible plugin manifests."""


class PluginManager:
    """Discover / install / enable / load local plugins."""

    def __init__(self, plugins_dir: str | Path | None = None, *, app_version: str | None = None) -> None:
        if plugins_dir is None:
            plugins_dir = os.environ.get("ENTELECHY_PLUGINS_DIR") or str(Path.home() / ".entelechy" / "plugins")
        self.plugins_dir = Path(plugins_dir).expanduser()
        self.plugins_dir.mkdir(parents=True, exist_ok=True)
        if app_version is None:
            try:
                from entelechy import __version__ as app_version  # type: ignore[no-redef]
            except Exception:  # noqa: BLE001
                app_version = "0.0.0"
        self.app_version = app_version

    def _read_manifest(self, folder: Path) -> PluginManifest:
        manifest_path = folder / "plugin.json"
        if not manifest_path.is_file():
            raise PluginError(f"missing plugin.json in {folder}")
        try:
            raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        except Exception as exc:  # noqa: BLE001
            raise PluginError(f"invalid plugin.json in {folder}: {exc}") from exc
        if not isinstance(raw, dict):
            raise PluginError(f"plugin.json must be an object in {folder}")
        name = str(raw.get("name") or "").strip()
        if not name or not re.match(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$", name):
            raise PluginError(f"invalid plugin name: {name!r}")
        engines = raw.get("engines") if isinstance(raw.get("engines"), dict) else {}
        manifest = PluginManifest(
            name=name,
            version=str(raw.get("version") or "0.0.0"),
            description=str(raw.get("description") or ""),
            entry=str(raw.get("entry") or "plugin.py"),
            engines={str(k): str(v) for k, v in engines.items()},
            tools=[str(t) for t in (raw.get("tools") or [])],
            permissions=[str(p) for p in (raw.get("permissions") or [])],
            sandbox=bool(raw.get("sandbox", True)),
            enabled=bool(raw.get("enabled", True)),
            source_path=str(folder),
            installed_at=float(raw.get("installed_at") or folder.stat().st_mtime),
        )
        constraint = manifest.engines.get("entelechy")
        if constraint is None:
            manifest.compatible = False
            manifest.reason = "manifest missing engines.entelechy"
        elif not version_satisfies(self.app_version, constraint):
            manifest.compatible = False
            manifest.reason = f"requires entelechy {constraint}, current {self.app_version}"
        return manifest

    def discover(self) -> list[dict[str, Any]]:
        out: list[dict[str, Any]] = []
        if not self.plugins_dir.is_dir():
            return out
        for folder in sorted(self.plugins_dir.iterdir()):
            if not folder.is_dir() or folder.name.startswith("."):
                continue
            try:
                out.append(self._read_manifest(folder).to_dict())
            except PluginError as exc:
                logger.warning("plugin discover skipped %s: %s", folder, exc)
        return out

    def install_from_directory(self, source_dir: str | Path, *, replace: bool = False) -> dict[str, Any]:
        source = Path(source_dir).expanduser().resolve()
        if not source.is_dir():
            raise PluginError(f"plugin directory not found: {source}")
        manifest = self._read_manifest(source)
        if not manifest.compatible:
            raise PluginError(f"incompatible plugin {manifest.name}: {manifest.reason}")
        target = self.plugins_dir / manifest.name
        if target.exists():
            if not replace:
                raise PluginError(f"plugin already installed: {manifest.name}")
            shutil.rmtree(target)
        shutil.copytree(source, target)
        installed = self._read_manifest(target)
        installed.installed_at = time.time()
        manifest_path = target / "plugin.json"
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        raw["installed_at"] = installed.installed_at
        manifest_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        return installed.to_dict()

    def set_enabled(self, name: str, enabled: bool) -> dict[str, Any]:
        folder = self.plugins_dir / name
        manifest = self._read_manifest(folder)
        manifest_path = folder / "plugin.json"
        raw = json.loads(manifest_path.read_text(encoding="utf-8"))
        raw["enabled"] = bool(enabled)
        manifest_path.write_text(json.dumps(raw, ensure_ascii=False, indent=2), encoding="utf-8")
        return self._read_manifest(folder).to_dict()

    @staticmethod
    def _tool_names(registry: Any) -> set[str]:
        lister = getattr(registry, "list_tools", None)
        if callable(lister):
            try:
                return {str(t.name) for t in lister()}
            except Exception:  # noqa: BLE001
                return set()
        return set()

    @staticmethod
    def _sandbox_enabled(entry: dict[str, Any]) -> bool:
        if os.environ.get("ENTELECHY_PLUGIN_SANDBOX", "").strip().lower() in {"0", "false", "off"}:
            return False
        return bool(entry.get("sandbox", True))

    @staticmethod
    def _run_sync(coro: Any) -> Any:
        import asyncio
        import threading

        try:
            asyncio.get_running_loop()
        except RuntimeError:
            return asyncio.run(coro)
        result: dict[str, Any] = {}

        def _runner() -> None:
            try:
                result["value"] = asyncio.run(coro)
            except BaseException as exc:  # noqa: BLE001
                result["error"] = exc

        thread = threading.Thread(target=_runner, daemon=True)
        thread.start()
        thread.join()
        if "error" in result:
            raise result["error"]
        return result.get("value")

    def _load_sandboxed(self, name: str, folder: Path, entry_name: str, permissions: list[str], registry: Any) -> list[str]:
        from entelechy.core.plugin_sandbox import inspect_plugin
        from entelechy.core.plugin_sandbox import call_plugin_tool
        from entelechy.tools.contract import derive_path_fields
        from entelechy.tools.registry import ToolSpec

        tools = self._run_sync(inspect_plugin(str(folder), entry_name))
        allow_network = "network:access" in permissions
        added: list[str] = []
        for meta in tools:
            tool_name = str(meta.get("name") or "").strip()
            if not tool_name:
                continue

            async def _handler(_folder=str(folder), _entry=entry_name, _tool=tool_name, _allow_net=allow_network, **kwargs: Any):
                ctx = kwargs.pop("context", None) or {}
                workspace = str(ctx.get("workspace") or "") or None
                return await call_plugin_tool(
                    _folder, _entry, _tool, kwargs,
                    workspace=workspace, allow_network=_allow_net,
                )

            parameters = meta.get("parameters") if isinstance(meta.get("parameters"), dict) else {"type": "object", "properties": {}}
            read_only = bool(meta.get("read_only", False))
            scope = str(meta.get("side_effect_scope") or ("read" if read_only else "process"))
            spec = ToolSpec(
                name=tool_name,
                description=str(meta.get("description") or ""),
                parameters=parameters,
                handler=_handler,
                requires_confirm=bool(meta.get("requires_confirm", False)),
                category=str(meta.get("category") or "plugin"),
                source=f"plugin:{name}",
                read_only=read_only,
                side_effect_scope=scope,
                retry_policy="manual",
                idempotency_support=read_only,
                sandbox_requirement="sandbox" if scope in {"process", "desktop"} else ("workspace" if scope == "workspace_write" else "none"),
                profiles=["all"],
                metadata_complete=True,
                output_schema={"type": "object"},
                path_fields=derive_path_fields(parameters),
            )
            registry.register_spec(spec)
            added.append(tool_name)
        return added

    def load_into(self, registry: Any, *, only_enabled: bool = True) -> dict[str, Any]:
        loaded: list[str] = []
        sandboxed: list[str] = []
        errors: dict[str, str] = {}
        tool_names: list[str] = []
        for entry in self.discover():
            name = entry["name"]
            if only_enabled and not entry.get("enabled"):
                continue
            if not entry.get("compatible"):
                errors[name] = entry.get("reason") or "incompatible"
                continue
            folder = Path(entry["source_path"])
            entry_path = folder / entry["entry"]
            if not entry_path.is_file():
                errors[name] = f"entry not found: {entry['entry']}"
                continue
            try:
                if self._sandbox_enabled(entry):
                    new_tools = self._load_sandboxed(
                        name, folder, str(entry["entry"]), list(entry.get("permissions") or []), registry
                    )
                    loaded.append(name)
                    sandboxed.append(name)
                    tool_names.extend(new_tools)
                    continue
                spec = importlib.util.spec_from_file_location(f"entelechy_plugin_{name.replace('-', '_')}", entry_path)
                if spec is None or spec.loader is None:
                    raise RuntimeError("unable to create module spec")
                module = importlib.util.module_from_spec(spec)
                spec.loader.exec_module(module)  # type: ignore[union-attr]
                before = self._tool_names(registry)
                if callable(getattr(module, "register", None)):
                    module.register(registry)
                elif callable(getattr(module, "get_tools", None)):
                    import dataclasses

                    for tool_spec in module.get_tools() or []:
                        registry.register_spec(dataclasses.replace(tool_spec, source=f"plugin:{name}"))
                after = self._tool_names(registry)
                new_tools = sorted(after - before)
                # mark plugin-sourced registrations if the plugin registered via decorator
                loaded.append(name)
                tool_names.extend(new_tools)
            except Exception as exc:  # noqa: BLE001
                logger.warning("plugin %s load failed: %s", name, exc)
                errors[name] = f"{type(exc).__name__}: {exc}"
        return {"loaded": loaded, "sandboxed": sandboxed, "errors": errors, "tools": sorted(set(tool_names))}
