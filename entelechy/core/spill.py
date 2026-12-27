"""Durable spill storage for large tool results.

The model receives a bounded preview plus a locator; the full source remains
available to ``file_read``/``grep``.  Files are created exclusively with mode
0600 under ``<workspace>/.entelechy/spill``.
"""
from __future__ import annotations

import hashlib
import os
import re
import uuid
from pathlib import Path
from typing import Any


_SAFE_NAME_RE = re.compile(r"[^A-Za-z0-9_.-]+")


class SpillStore:
    def __init__(self, workspace: str | Path | None = None, root: str | Path | None = None) -> None:
        if root is not None:
            self.root = Path(root).expanduser().resolve()
        else:
            if not workspace:
                raise ValueError("workspace is required for SpillStore")
            self.root = (Path(workspace).expanduser().resolve() / ".entelechy" / "spill").resolve()
        self.root.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(self.root, 0o700)
        except OSError:
            pass

    def save_text(
        self,
        session_id: str,
        content: str,
        *,
        suggested_name: str = "result.txt",
    ) -> dict[str, Any]:
        text = str(content or "")
        session_key = hashlib.sha256(str(session_id or "default").encode("utf-8")).hexdigest()[:24]
        folder = (self.root / session_key).resolve()
        if self.root not in folder.parents:
            raise ValueError("spill session path escapes spill root")
        folder.mkdir(parents=True, exist_ok=True, mode=0o700)
        try:
            os.chmod(folder, 0o700)
        except OSError:
            pass
        safe = _SAFE_NAME_RE.sub("_", Path(str(suggested_name or "result.txt")).name).strip("._")
        safe = (safe or "result.txt")[:80]
        path = folder / f"{uuid.uuid4().hex[:12]}-{safe}"
        flags = os.O_WRONLY | os.O_CREAT | os.O_EXCL
        fd = os.open(str(path), flags, 0o600)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(text)
        except Exception:
            try:
                path.unlink(missing_ok=True)
            except OSError:
                pass
            raise
        return {
            "path": str(path),
            "bytes": len(text.encode("utf-8")),
            "session": session_key,
            "retrieval_hint": f"用 file_read/grep 分段读取 {path}",
        }

    def load_text(self, path: str | Path) -> str:
        target = Path(path).expanduser().resolve()
        if target != self.root and self.root not in target.parents:
            raise ValueError("path is outside spill root")
        return target.read_text(encoding="utf-8")
