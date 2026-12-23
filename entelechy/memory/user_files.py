"""P1-6: MEMORY.md / USER.md 长期记忆文件（Hermes 风格，人类可读可编辑）。

- ``MEMORY.md``：项目/任务长期经验与教训（失败项、有效做法），自动去重并限长；
- ``USER.md``：用户画像与稳定偏好（称呼、语言、格式偏好等）；
- 默认目录 ``~/.entelechy/memory``（可用 ``ENTELECHY_MEMORY_DIR`` 或构造参数覆盖）；
- 原子写入（临时文件 + rename），单条记忆以 ``- `` 开头，超出上限时淘汰最旧条目。
"""
from __future__ import annotations

import os
import tempfile
import time
from pathlib import Path
from typing import Any

DEFAULT_MEMORY_MAX_CHARS = 4000
DEFAULT_USER_MAX_CHARS = 2000


class UserMemoryFiles:
    """Read/append/curate MEMORY.md and USER.md."""

    def __init__(self, root: str | Path | None = None) -> None:
        if root is None:
            root = os.environ.get("ENTELECHY_MEMORY_DIR") or str(Path.home() / ".entelechy" / "memory")
        self.root = Path(root).expanduser()
        self.memory_path = self.root / "MEMORY.md"
        self.user_path = self.root / "USER.md"

    # ---- low-level -------------------------------------------------------
    @staticmethod
    def _read(path: Path, max_chars: int) -> str:
        try:
            text = path.read_text(encoding="utf-8").strip()
        except OSError:
            return ""
        return text[-max_chars:] if len(text) > max_chars else text

    @staticmethod
    def _atomic_write(path: Path, text: str) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(prefix=".mem-", dir=str(path.parent))
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.replace(tmp_name, path)
        finally:
            try:
                if os.path.exists(tmp_name):
                    os.unlink(tmp_name)
            except OSError:
                pass

    @staticmethod
    def _append_line(existing: str, line: str, max_chars: int) -> str:
        clean = " ".join(str(line or "").split()).strip()
        if not clean:
            return existing
        if not clean.startswith("- "):
            clean = "- " + clean
        lines = [l for l in existing.splitlines() if l.strip()]
        if clean in lines:
            return existing
        lines.append(clean)
        while len("\n".join(lines)) > max_chars and len(lines) > 1:
            lines.pop(0)
        text = "\n".join(lines)
        return text[-max_chars:]

    # ---- MEMORY.md -------------------------------------------------------
    def read_memory(self, max_chars: int = DEFAULT_MEMORY_MAX_CHARS) -> str:
        return self._read(self.memory_path, max_chars)

    def append_memory(self, line: str, *, max_chars: int = DEFAULT_MEMORY_MAX_CHARS) -> str:
        existing = self.read_memory(max_chars=max_chars * 2)
        updated = self._append_line(existing, line, max_chars)
        if updated != existing:
            self._atomic_write(self.memory_path, updated + "\n")
        return updated

    def replace_memory(self, text: str) -> None:
        self._atomic_write(self.memory_path, str(text or "").strip() + "\n")

    # ---- USER.md ---------------------------------------------------------
    def read_user(self, max_chars: int = DEFAULT_USER_MAX_CHARS) -> str:
        return self._read(self.user_path, max_chars)

    def append_user(self, line: str, *, max_chars: int = DEFAULT_USER_MAX_CHARS) -> str:
        existing = self.read_user(max_chars=max_chars * 2)
        updated = self._append_line(existing, line, max_chars)
        if updated != existing:
            self._atomic_write(self.user_path, updated + "\n")
        return updated

    def replace_user(self, text: str) -> None:
        self._atomic_write(self.user_path, str(text or "").strip() + "\n")

    # ---- combined --------------------------------------------------------
    def render(self, *, memory_max_chars: int = DEFAULT_MEMORY_MAX_CHARS, user_max_chars: int = DEFAULT_USER_MAX_CHARS) -> str:
        parts: list[str] = []
        memory = self.read_memory(max_chars=memory_max_chars)
        user = self.read_user(max_chars=user_max_chars)
        if memory:
            parts.append("【长期记忆 MEMORY.md（经验与教训，可参考但需重新验证）】\n" + memory)
        if user:
            parts.append("【用户画像 USER.md（稳定偏好）】\n" + user)
        return "\n\n".join(parts)

    def curate(self, *, max_lines: int = 80, dedupe: bool = True) -> dict[str, Any]:
        """Trim both files: drop blank/duplicate lines and keep the newest ``max_lines``."""
        removed = 0
        for path in (self.memory_path, self.user_path):
            if not path.exists():
                continue
            raw = path.read_text(encoding="utf-8")
            lines = [l.strip() for l in raw.splitlines() if l.strip()]
            if dedupe:
                seen: set[str] = set()
                kept: list[str] = []
                for line in lines:
                    if line in seen:
                        removed += 1
                        continue
                    seen.add(line)
                    kept.append(line)
                lines = kept
            if len(lines) > max_lines:
                removed += len(lines) - max_lines
                lines = lines[-max_lines:]
            new_text = "\n".join(lines)
            if new_text != raw.strip():
                self._atomic_write(path, new_text + ("\n" if new_text else ""))
        return {"removed": removed, "memory_lines": len(self.read_memory(max_chars=1_000_000).splitlines()), "user_lines": len(self.read_user(max_chars=1_000_000).splitlines())}

    def stats(self) -> dict[str, Any]:
        return {
            "root": str(self.root),
            "memory_chars": len(self.read_memory(max_chars=1_000_000)),
            "user_chars": len(self.read_user(max_chars=1_000_000)),
            "updated_at": time.time(),
        }
