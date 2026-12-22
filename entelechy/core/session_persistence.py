"""Session persistence — save and restore agent state across restarts."""
from __future__ import annotations

import json
import logging
import os
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)

# Default session storage directory (resolved lazily via DataPaths below)
_DEFAULT_SESSION_DIR: str | None = None


@dataclass
class SessionMeta:
    """Metadata for a saved session."""
    session_id: str
    created_at: float
    updated_at: float
    message_count: int
    tool_calls_count: int
    model: str
    provider: str
    tags: list[str] = field(default_factory=list)


class SessionPersistence:
    """Save and restore agent sessions to disk.

    Sessions are stored as JSON files in ~/.entelechy/sessions/.
    Each session contains:
    - meta: session metadata
    - messages: conversation history (serializable Message dicts)
    - tool_cache: cached tool results
    - config_snapshot: relevant config at save time
    """

    def __init__(self, session_dir: str | None = None) -> None:
        if session_dir:
            resolved = Path(session_dir)
        else:
            from entelechy.config import get_data_paths

            resolved = get_data_paths().sessions_dir
        self.session_dir = resolved
        self.session_dir.mkdir(parents=True, exist_ok=True)

    def save_session(
        self,
        session_id: str,
        messages: list[dict],
        tool_cache: dict | None = None,
        config_snapshot: dict | None = None,
        tags: list[str] | None = None,
    ) -> str:
        """Save a session to disk.

        Args:
            session_id: Unique session identifier.
            messages: List of serialized Message dicts (role, content, etc.).
            tool_cache: Optional tool result cache.
            config_snapshot: Optional config state.
            tags: Optional tags for categorization.

        Returns:
            Path to the saved session file.
        """
        now = time.time()
        session_path = self.session_dir / f"{session_id}.json"

        # Load existing meta if overwriting
        existing_meta = None
        if session_path.exists():
            try:
                with open(session_path, "r", encoding="utf-8") as f:
                    existing = json.load(f)
                existing_meta = existing.get("meta")
            except (json.JSONDecodeError, OSError):
                pass

        meta = SessionMeta(
            session_id=session_id,
            created_at=existing_meta.get("created_at", now) if existing_meta else now,
            updated_at=now,
            message_count=len(messages),
            tool_calls_count=sum(1 for m in messages if m.get("role") == "tool"),
            model=config_snapshot.get("model", "unknown") if config_snapshot else "unknown",
            provider=config_snapshot.get("provider", "unknown") if config_snapshot else "unknown",
            tags=tags or [],
        )

        session_data = {
            "version": 1,
            "meta": {
                "session_id": meta.session_id,
                "created_at": meta.created_at,
                "updated_at": meta.updated_at,
                "message_count": meta.message_count,
                "tool_calls_count": meta.tool_calls_count,
                "model": meta.model,
                "provider": meta.provider,
                "tags": meta.tags,
            },
            "messages": messages,
            "tool_cache": tool_cache or {},
            "config_snapshot": config_snapshot or {},
        }

        # Write atomically via temp file
        tmp_path = session_path.with_suffix(".tmp")
        try:
            with open(tmp_path, "w", encoding="utf-8") as f:
                json.dump(session_data, f, ensure_ascii=False, indent=2)
            # Atomic rename
            tmp_path.replace(session_path)
            logger.info("Session saved: %s (%d messages)", session_id, len(messages))
        except OSError as exc:
            logger.error("Failed to save session %s: %s", session_id, exc)
            if tmp_path.exists():
                tmp_path.unlink()
            raise

        return str(session_path)

    def load_session(self, session_id: str) -> dict[str, Any] | None:
        """Load a session from disk.

        Args:
            session_id: Session identifier.

        Returns:
            Session data dict, or None if not found.
        """
        session_path = self.session_dir / f"{session_id}.json"
        if not session_path.exists():
            logger.debug("Session not found: %s", session_id)
            return None

        try:
            with open(session_path, "r", encoding="utf-8") as f:
                data = json.load(f)
            logger.info("Session loaded: %s (%d messages)", session_id, len(data.get("messages", [])))
            return data
        except (json.JSONDecodeError, OSError) as exc:
            logger.error("Failed to load session %s: %s", session_id, exc)
            return None

    def list_sessions(self) -> list[SessionMeta]:
        """List all saved sessions, sorted by update time (newest first)."""
        sessions = []
        for path in self.session_dir.glob("*.json"):
            try:
                with open(path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                meta = data.get("meta", {})
                sessions.append(SessionMeta(
                    session_id=meta.get("session_id", path.stem),
                    created_at=meta.get("created_at", 0),
                    updated_at=meta.get("updated_at", 0),
                    message_count=meta.get("message_count", 0),
                    tool_calls_count=meta.get("tool_calls_count", 0),
                    model=meta.get("model", ""),
                    provider=meta.get("provider", ""),
                    tags=meta.get("tags", []),
                ))
            except (json.JSONDecodeError, OSError):
                continue

        sessions.sort(key=lambda s: s.updated_at, reverse=True)
        return sessions

    def delete_session(self, session_id: str) -> bool:
        """Delete a saved session.

        Returns:
            True if deleted, False if not found.
        """
        session_path = self.session_dir / f"{session_id}.json"
        if session_path.exists():
            session_path.unlink()
            logger.info("Session deleted: %s", session_id)
            return True
        return False

    def auto_save(
        self,
        session_id: str,
        messages: list[dict],
        tool_cache: dict | None = None,
        config_snapshot: dict | None = None,
    ) -> str | None:
        """Auto-save session if enough new content since last save.

        Only saves if there are new messages since the last save.

        Returns:
            Path if saved, None if skipped.
        """
        existing = self.load_session(session_id)
        if existing:
            existing_count = existing.get("meta", {}).get("message_count", 0)
            if len(messages) <= existing_count:
                return None  # No new content

        return self.save_session(session_id, messages, tool_cache, config_snapshot)

    @staticmethod
    def serialize_messages(messages: list) -> list[dict]:
        """Serialize Message objects to dicts for JSON storage."""
        from entelechy.models.llm_adapter import Message, ToolCall

        result = []
        for m in messages:
            msg_dict = {"role": m.role, "content": m.content}
            if m.name:
                msg_dict["name"] = m.name
            if m.tool_call_id:
                msg_dict["tool_call_id"] = m.tool_call_id
            if m.tool_calls:
                msg_dict["tool_calls"] = [
                    {"id": tc.id, "name": tc.name, "arguments": tc.arguments}
                    for tc in m.tool_calls
                ]
            result.append(msg_dict)
        return result

    @staticmethod
    def deserialize_messages(msg_dicts: list[dict]) -> list:
        """Deserialize message dicts back to Message objects."""
        from entelechy.models.llm_adapter import Message, ToolCall

        messages = []
        for d in msg_dicts:
            tool_calls = None
            if "tool_calls" in d:
                tool_calls = [
                    ToolCall(id=tc["id"], name=tc["name"], arguments=tc["arguments"])
                    for tc in d["tool_calls"]
                ]
            messages.append(Message(
                role=d["role"],
                content=d.get("content", ""),
                name=d.get("name"),
                tool_calls=tool_calls,
                tool_call_id=d.get("tool_call_id"),
            ))
        return messages
