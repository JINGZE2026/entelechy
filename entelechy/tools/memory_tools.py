"""C2: model-callable memory editing tools (self-editing explicit memory)."""
from __future__ import annotations

import contextlib
import logging
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _store():
    from entelechy.memory.explicit_memory import ExplicitMemoryStore

    return ExplicitMemoryStore()


def _project(context: dict[str, Any] | None, explicit: str = "") -> str:
    ws = str((context or {}).get("workspace") or "").strip()
    if ws:
        with contextlib.suppress(OSError):
            ws = str(Path(ws).expanduser().resolve())
    if explicit:
        explicit_norm = str(explicit).strip()
        if explicit_norm not in {"*"} and (
            explicit_norm.startswith(("~", "/")) or "/" in explicit_norm or "\\" in explicit_norm
        ):
            with contextlib.suppress(OSError):
                explicit_norm = str(Path(explicit_norm).expanduser().resolve())
        if ws and explicit_norm not in {ws, "*"}:
            if explicit_norm != ws:
                raise PermissionError("project must match the current workspace")
        return ws or explicit_norm
    if ws:
        return ws
    return "*"


async def memory_remember(
    content: str = "",
    kind: str = "preference",
    project: str = "",
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Create/update an explicit memory (preference / correction / project_context)."""
    text = str(content or "").strip()
    if not text:
        return {"success": False, "error": "content 不能为空"}
    kind_norm = str(kind or "preference").strip().lower()
    if kind_norm not in {"preference", "correction", "project_context"}:
        kind_norm = "preference"
    try:
        item = _store().add(
            kind_norm,
            text[:1000],
            project=_project(context, project),
            source="agent",
            source_ref=str((context or {}).get("run_id") or ""),
        )
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "success": True,
        "memory_id": item.get("id"),
        "kind": item.get("kind"),
        "content": item.get("content"),
        "project": item.get("project"),
        "note": "已写入显式记忆，后续同一工作区的会话会自动带回该条记忆。",
    }


async def memory_forget(
    memory_id: str = "",
    query: str = "",
    hard: bool = False,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Delete an explicit memory by id (or the best match for ``query``)."""
    try:
        store = _store()
        target_id = str(memory_id or "").strip()
        if not target_id and query:
            hits = store.search(query, project=_project(context), top_k=1)
            if hits:
                target_id = str(hits[0].get("id") or "")
        if not target_id:
            return {"success": False, "error": "未找到要删除的记忆：请提供 memory_id 或更明确的 query"}
        current_project = _project(context)
        item = store.get(target_id)
        if (
            item is not None
            and current_project != "*"
            and str(item.get("project") or "") not in {current_project, "*"}
        ):
            return {"success": False, "error": "不能删除其他项目的记忆"}
        if hard:
            purged = store.purge(target_id)
            return {"success": bool(purged), "memory_id": target_id, "purged": purged}
        deleted = store.delete(target_id)
        return {"success": True, "memory_id": target_id, "deleted": deleted}
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"{type(exc).__name__}: {exc}"}


async def memory_search(
    query: str = "",
    limit: int = 5,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Search explicit memories for the current workspace."""
    try:
        hits = _store().search(
            str(query or ""),
            project=_project(context),
            top_k=max(1, min(int(limit or 5), 20)),
        )
    except Exception as exc:  # noqa: BLE001
        return {"success": False, "error": f"{type(exc).__name__}: {exc}"}
    return {
        "success": True,
        "count": len(hits),
        "memories": [
            {"id": h.get("id"), "kind": h.get("kind"), "content": h.get("content")} for h in hits
        ],
    }
