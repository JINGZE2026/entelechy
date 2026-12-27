"""Canonical ToolSpec contract defaults for built-in tools.

The execution kernel (PolicyResolver/HardHarness/Runner) consumes uniform
metadata. This module fills the Phase-1 contract fields for every registered
built-in tool that did not declare them explicitly, so no tool is left with an
undefined contract surface.
"""
from __future__ import annotations

from typing import Any

# Generic tool result envelope produced by Executor/registry dispatch.
DEFAULT_OUTPUT_SCHEMA: dict[str, Any] = {
    "type": "object",
    "properties": {
        "success": {"type": "boolean"},
        "result": {},
        "error": {"type": ["string", "null"]},
    },
    "additionalProperties": True,
}

_PATH_FIELD_CANDIDATES = frozenset({
    "path", "file_path", "filepath", "output_path", "output_dir", "directory",
    "dir", "folder", "source", "sources", "destination", "dest", "target",
    "target_dir", "archive_path", "extract_to", "cwd", "input_path",
    "filename", "data_path", "root_path", "source_path", "destination_path",
})

_CANCELABLE_SCOPES = frozenset({"process", "desktop", "network_read", "network_write"})


def derive_path_fields(parameters: dict[str, Any] | None) -> tuple[str, ...]:
    """Return schema properties that accept filesystem paths."""
    props = (parameters or {}).get("properties") or {}
    if not isinstance(props, dict):
        return ()
    return tuple(str(key) for key in props if key in _PATH_FIELD_CANDIDATES)


def apply_tool_contract(registry: Any) -> None:
    """Fill missing contract fields on every tool in ``registry``."""
    for spec in registry.list_tools():
        if getattr(spec, "output_schema", None) is None:
            spec.output_schema = dict(DEFAULT_OUTPUT_SCHEMA)
        if not getattr(spec, "path_fields", ()):
            spec.path_fields = derive_path_fields(getattr(spec, "parameters", None))
        scope = str(getattr(spec, "side_effect_scope", "") or "")
        if scope in _CANCELABLE_SCOPES:
            spec.cancelable = True
        if getattr(spec, "read_only", False) and getattr(spec, "is_concurrency_safe", None) is None:
            spec.is_concurrency_safe = lambda _args: True
