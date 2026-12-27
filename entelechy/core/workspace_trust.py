"""Workspace trust state (W03).

Trust is deliberately separate from content-level untrusted-input handling:
opening a workspace is ``unknown`` until the user explicitly trusts or
untrusts it.  Project instructions/skills and unattended execution require an
explicit ``trusted`` state; an explicitly ``untrusted`` workspace is denied
high-risk execution immediately.
"""
from __future__ import annotations

import json
import os
import threading
import time
from pathlib import Path
from typing import Any

from entelechy.config import default_workspace_dir, get_data_paths

STATUS_TRUSTED = "trusted"
STATUS_UNTRUSTED = "untrusted"
STATUS_UNKNOWN = "unknown"


class WorkspaceTrustStore:
    """Persist per-workspace trust decisions in the unified config directory."""

    def __init__(self, path: str | Path | None = None) -> None:
        self.path = Path(path).expanduser() if path else get_data_paths().config_dir / "workspace_trust.json"
        self._lock = threading.RLock()

    @staticmethod
    def normalize(workspace: str | Path) -> str:
        return str(Path(workspace).expanduser().resolve())

    def _load(self) -> dict[str, Any]:
        try:
            if not self.path.exists():
                return {}
            data = json.loads(self.path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    def _save(self, data: dict[str, Any]) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp = self.path.with_suffix(self.path.suffix + ".tmp")
        tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
        os.replace(tmp, self.path)

    def status(self, workspace: str | Path | None) -> str:
        if not workspace:
            return STATUS_UNKNOWN
        key = self.normalize(workspace)
        with self._lock:
            entry = self._load().get(key)
        if not isinstance(entry, dict) or "trusted" not in entry:
            # The app-managed default workspace (used when the user has not
            # picked a project folder) is safe by construction and needs no
            # manual trust prompt; explicit untrust decisions still win.
            try:
                if key == self.normalize(default_workspace_dir()):
                    return STATUS_TRUSTED
            except OSError:
                pass
            return STATUS_UNKNOWN
        return STATUS_TRUSTED if entry.get("trusted") else STATUS_UNTRUSTED

    def is_trusted(self, workspace: str | Path | None, *, default: bool = False) -> bool:
        current = self.status(workspace)
        if current == STATUS_UNKNOWN:
            return default
        return current == STATUS_TRUSTED

    def trust(self, workspace: str | Path) -> dict[str, Any]:
        key = self.normalize(workspace)
        with self._lock:
            data = self._load()
            entry = dict(data.get(key) or {})
            entry.update({"trusted": True, "updated_at": time.time()})
            data[key] = entry
            self._save(data)
        return {"workspace": key, "status": STATUS_TRUSTED, "trusted": True}

    def untrust(self, workspace: str | Path) -> dict[str, Any]:
        key = self.normalize(workspace)
        with self._lock:
            data = self._load()
            entry = dict(data.get(key) or {})
            entry.update({"trusted": False, "updated_at": time.time()})
            data[key] = entry
            self._save(data)
        return {"workspace": key, "status": STATUS_UNTRUSTED, "trusted": False}

    def allowed_tools(self, workspace: str | Path) -> set[str]:
        """Return the tools explicitly allowed for this workspace only."""
        key = self.normalize(workspace)
        with self._lock:
            entry = self._load().get(key)
        if not isinstance(entry, dict):
            return set()
        values = entry.get("allowed_tools") or []
        if not isinstance(values, list):
            return set()
        return {str(v).strip() for v in values if str(v).strip()}

    def allow_tool(self, workspace: str | Path, tool_name: str) -> dict[str, Any]:
        """Persist a workspace-scoped tool allow without changing trust state."""
        key = self.normalize(workspace)
        tool = str(tool_name or "").strip()
        if not tool:
            raise ValueError("tool_name is required")
        with self._lock:
            data = self._load()
            entry = dict(data.get(key) or {})
            current = entry.get("allowed_tools") or []
            if not isinstance(current, list):
                current = []
            entry["allowed_tools"] = sorted(
                {str(v).strip() for v in current if str(v).strip()} | {tool}
            )
            entry["updated_at"] = time.time()
            data[key] = entry
            self._save(data)
        return {"workspace": key, "allowed_tools": list(entry["allowed_tools"])}

    def remove(self, workspace: str | Path) -> bool:
        key = self.normalize(workspace)
        with self._lock:
            data = self._load()
            removed = data.pop(key, None) is not None
            if removed:
                self._save(data)
        return removed

    def project_instructions_allowed(self, workspace: str | Path | None) -> bool:
        """Only explicitly trusted workspaces may load project instructions/skills."""
        return self.status(workspace) == STATUS_TRUSTED

    def auto_execution_allowed(self, workspace: str | Path | None) -> bool:
        """Unattended/auto-confirmed execution requires explicit trust."""
        return self.status(workspace) == STATUS_TRUSTED

    def list_entries(self) -> list[dict[str, Any]]:
        with self._lock:
            data = self._load()
        entries = []
        for workspace, entry in sorted(data.items()):
            if isinstance(entry, dict):
                entries.append({
                    "workspace": workspace,
                    "status": STATUS_TRUSTED if entry.get("trusted") else STATUS_UNTRUSTED,
                    "trusted": bool(entry.get("trusted")),
                    "updated_at": entry.get("updated_at"),
                })
        return entries
