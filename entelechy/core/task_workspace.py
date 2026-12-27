"""Per-task deliverable workspace for brief, verification and manifest data.

The canonical run remains in ``RunStore``; this stores the human-auditable
task artifacts under ``<workspace>/.entelechy/tasks/<run_id>/`` so a resumed
run or a user can inspect why a deliverable passed/failed without parsing the
event log.  It intentionally does not replace ArtifactStore or RunStore.
"""
from __future__ import annotations

import contextlib
import json
import os
import re
import time
from dataclasses import asdict, is_dataclass
from pathlib import Path
from typing import Any

_SAFE_RUN_ID_RE = re.compile(r"[^0-9A-Za-z_.-]+")


class TaskWorkspace:
    def __init__(self, workspace: str | Path | None, run_id: str) -> None:
        if not workspace:
            raise ValueError("workspace is required for TaskWorkspace")
        self.workspace = Path(str(workspace)).expanduser().resolve()
        safe = _SAFE_RUN_ID_RE.sub("_", str(run_id or "")).strip("._")[:96]
        if not safe:
            raise ValueError("run_id is required for TaskWorkspace")
        self.run_id = safe
        self.root = (self.workspace / ".entelechy" / "tasks" / safe).resolve()
        if self.workspace not in self.root.parents:
            raise ValueError("task workspace escapes the session workspace")

    @property
    def brief_path(self) -> Path:
        return self.root / "brief.json"

    @property
    def verification_path(self) -> Path:
        return self.root / "verification.json"

    @property
    def manifest_path(self) -> Path:
        return self.root / "manifest.json"

    @staticmethod
    def _as_dict(value: Any) -> dict[str, Any]:
        if is_dataclass(value) and not isinstance(value, type):
            return asdict(value)
        if isinstance(value, dict):
            return dict(value)
        if hasattr(value, "to_dict") and callable(value.to_dict):
            return dict(value.to_dict())
        raise TypeError(f"cannot serialize {type(value).__name__}")

    def _write_json(self, path: Path, payload: dict[str, Any]) -> Path:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_name(f".{path.name}.{os.getpid()}.tmp")
        try:
            tmp.write_text(
                json.dumps(payload, ensure_ascii=False, indent=2, default=str) + "\n",
                encoding="utf-8",
            )
            os.replace(tmp, path)
        finally:
            with contextlib.suppress(OSError):
                tmp.unlink(missing_ok=True)
        return path

    def load_json(self, name: str) -> dict[str, Any] | None:
        if name not in {"brief.json", "verification.json", "manifest.json"}:
            raise ValueError("unsupported task workspace file")
        path = self.root / name
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            return data if isinstance(data, dict) else None
        except (OSError, ValueError):
            return None

    def save_brief(self, brief: Any) -> Path:
        return self._write_json(self.brief_path, self._as_dict(brief))

    def save_verification(self, report: Any) -> Path:
        payload = self._as_dict(report)
        payload.setdefault("recorded_at", time.time())
        return self._write_json(self.verification_path, payload)

    def save_manifest(
        self,
        *,
        deliverables: list[dict[str, Any]] | None = None,
        quality: dict[str, Any] | None = None,
        status: str = "succeeded",
    ) -> Path:
        payload = {
            "run_id": self.run_id,
            "status": str(status),
            "updated_at": time.time(),
            "deliverables": [
                dict(item) for item in (deliverables or []) if isinstance(item, dict)
            ],
            "quality": dict(quality) if isinstance(quality, dict) else None,
        }
        return self._write_json(self.manifest_path, payload)
