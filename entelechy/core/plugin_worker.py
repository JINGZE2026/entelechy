"""Standalone stdlib-only worker for sandboxed local plugins.

Protocol:
  python plugin_worker.py --plugin DIR --entry plugin.py --mode inspect
      -> {"ok": true, "tools": [{name, description, parameters, ...}]}
  python plugin_worker.py --plugin DIR --entry plugin.py --mode call --tool NAME
      (JSON arguments on stdin) -> {"ok": true, "result": ...} | {"ok": false, "error": ...}

Plugin stdout is redirected to stderr so noisy prints never corrupt the JSON
response.
"""
from __future__ import annotations

import argparse
import asyncio
import importlib.util
import inspect
import json
import os
import sys
import traceback
from types import SimpleNamespace
from typing import Any


class _FakeRegistry:
    def __init__(self) -> None:
        self.specs: dict[str, dict[str, Any]] = {}

    def register(self, **meta: Any):
        name = str(meta.get("name") or "").strip()
        if not name:
            raise ValueError("plugin tool registration requires name")

        def _decorator(fn):
            self.specs[name] = {
                "name": name,
                "description": str(meta.get("description") or ""),
                "parameters": meta.get("parameters") if isinstance(meta.get("parameters"), dict) else {"type": "object", "properties": {}},
                "read_only": bool(meta.get("read_only", False)),
                "side_effect_scope": str(meta.get("side_effect_scope") or ("read" if meta.get("read_only") else "process")),
                "requires_confirm": bool(meta.get("requires_confirm", False)),
                "category": str(meta.get("category") or "plugin"),
                "handler": fn,
            }
            return fn

        return _decorator

    def register_spec(self, spec: Any) -> None:
        name = str(getattr(spec, "name", "") or "").strip()
        if not name:
            raise ValueError("plugin tool spec requires name")
        self.specs[name] = {
            "name": name,
            "description": str(getattr(spec, "description", "") or ""),
            "parameters": getattr(spec, "parameters", None) if isinstance(getattr(spec, "parameters", None), dict) else {"type": "object", "properties": {}},
            "read_only": bool(getattr(spec, "read_only", False)),
            "side_effect_scope": str(getattr(spec, "side_effect_scope", "") or "process"),
            "requires_confirm": bool(getattr(spec, "requires_confirm", False)),
            "category": str(getattr(spec, "category", "plugin") or "plugin"),
            "handler": getattr(spec, "handler", None),
        }

    def list_tools(self):
        return [SimpleNamespace(name=name, description=meta["description"]) for name, meta in self.specs.items()]

    def get(self, name: str):
        meta = self.specs.get(name)
        if meta is None:
            raise KeyError(name)
        return SimpleNamespace(**{k: v for k, v in meta.items() if k != "handler"})


def _load_plugin(folder: str, entry: str, registry: _FakeRegistry) -> None:
    entry_path = os.path.join(folder, entry)
    if not os.path.isfile(entry_path):
        raise FileNotFoundError(f"entry not found: {entry}")
    spec = importlib.util.spec_from_file_location("entelechy_sandboxed_plugin", entry_path)
    if spec is None or spec.loader is None:
        raise RuntimeError("unable to create plugin module spec")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)  # type: ignore[union-attr]
    register = getattr(module, "register", None)
    if callable(register):
        register(registry)
        return
    get_tools = getattr(module, "get_tools", None)
    if callable(get_tools):
        for tool_spec in get_tools() or []:
            registry.register_spec(tool_spec)
        return
    raise RuntimeError("plugin must define register(registry) or get_tools()")


def _call_handler(fn: Any, args: dict[str, Any]) -> Any:
    try:
        sig = inspect.signature(fn)
        params = sig.parameters
        accepts_context = "context" in params or any(p.kind == inspect.Parameter.VAR_KEYWORD for p in params.values())
    except (TypeError, ValueError):
        accepts_context = False
    if accepts_context:
        result = fn(**args, context={})
    else:
        result = fn(**args)
    if inspect.isawaitable(result):
        result = asyncio.run(result)
    return result


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--plugin", required=True)
    parser.add_argument("--entry", default="plugin.py")
    parser.add_argument("--mode", choices=["inspect", "call"], required=True)
    parser.add_argument("--tool", default="")
    args = parser.parse_args()

    real_stdout = os.fdopen(os.dup(1), "w", encoding="utf-8")
    try:
        os.dup2(2, 1)
    except OSError:
        pass
    sys.stdout = sys.stderr

    def _emit(payload: dict[str, Any]) -> int:
        real_stdout.write(json.dumps(payload, ensure_ascii=False, default=str))
        real_stdout.flush()
        return 0

    try:
        registry = _FakeRegistry()
        _load_plugin(args.plugin, args.entry, registry)
        if args.mode == "inspect":
            tools = [
                {k: v for k, v in meta.items() if k != "handler"}
                for meta in registry.specs.values()
            ]
            return _emit({"ok": True, "tools": tools})
        meta = registry.specs.get(args.tool)
        if meta is None or not callable(meta.get("handler")):
            return _emit({"ok": False, "error": f"plugin tool not found: {args.tool}"})
        raw = sys.stdin.read() or "{}"
        kwargs = json.loads(raw)
        if not isinstance(kwargs, dict):
            raise ValueError("plugin tool arguments must be a JSON object")
        result = _call_handler(meta["handler"], kwargs)
        return _emit({"ok": True, "result": result})
    except Exception as exc:  # noqa: BLE001
        return _emit({"ok": False, "error": f"{type(exc).__name__}: {exc}", "traceback": traceback.format_exc()[-1500:]})


if __name__ == "__main__":
    raise SystemExit(main())
