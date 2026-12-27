"""C2: layered memory bootstrap for the canonical runner.

Combines three layers for a run's task:

* **explicit / semantic** — user-scoped memories (``ExplicitMemoryStore``)
* **episodic** — past task Q→A episodes retrieved by relevance (FTS)
* **reflection** — distilled lessons from earlier runs

The result is a bounded context block injected into the first user turn so
the runner path actually remembers instead of only exposing memory tools.
"""
from __future__ import annotations

import logging
from typing import Any

logger = logging.getLogger(__name__)

_MEMORY_TEXT_LIMIT = 3000


def _resolve_db_path() -> str | None:
    try:
        from entelechy.config import get_data_paths

        return str(get_data_paths().db_path)
    except Exception:  # noqa: BLE001
        return None


async def build_layered_memory(
    task: str,
    *,
    explicit_text: str = "",
    session_id: str = "",
    db_path: str | None = None,
    top_k: int = 3,
    memory_dir: str | None = None,
    project: str | None = None,
) -> dict[str, Any]:
    """Return ``{"text", "explicit_chars", "episodes", "reflections", "user_memory_chars"}``."""
    query = str(task or "").strip()
    parts: list[str] = []
    counts = {"episodes": 0, "reflections": 0, "user_memory_chars": 0}
    if explicit_text and str(explicit_text).strip():
        parts.append("【显式记忆 / 用户偏好】\n" + str(explicit_text).strip()[:1200])
    # P1-6: human-readable MEMORY.md / USER.md long-term memory files.
    # Only read when an explicit memory_dir is supplied (production main path
    # passes the configured data dir); avoids leaking host home files into
    # isolated runs/tests.
    if memory_dir:
        try:
            from entelechy.memory.user_files import UserMemoryFiles

            files_text = UserMemoryFiles(memory_dir).render()
            counts["user_memory_chars"] = len(files_text)
            if files_text:
                parts.append(files_text)
        except Exception as exc:  # noqa: BLE001
            logger.debug("MEMORY.md/USER.md load skipped: %s", exc)
    if query:
        db = db_path or _resolve_db_path()
        if db:
            try:
                from entelechy.memory.episodic_store import EpisodicStore

                store = EpisodicStore(db)
                episodes = await store.search(query, top_k=top_k, project=project)
                snippets: list[str] = []
                for ep in episodes[:top_k]:
                    answer = str(getattr(ep, "response", "") or "").strip().replace("\n", " ")
                    q = str(getattr(ep, "query", "") or "").strip().replace("\n", " ")
                    if not answer:
                        continue
                    snippets.append(f"- 任务：{q[:120]} → 结果：{answer[:260]}")
                counts["episodes"] = len(snippets)
                if snippets:
                    parts.append("【情景记忆（历史同类任务，可参考做法但需重新验证事实）】\n" + "\n".join(snippets))
                reflections = await store.get_reflections(query, top_k=2, project=project)
                notes: list[str] = []
                for ref in reflections or []:
                    text = str(getattr(ref, "reflection", "") or getattr(ref, "content", "") or "").strip()
                    if text:
                        notes.append(f"- {text[:220]}")
                counts["reflections"] = len(notes)
                if notes:
                    parts.append("【经验反思】\n" + "\n".join(notes))
            except Exception as exc:  # noqa: BLE001
                logger.debug("layered memory retrieval skipped: %s", exc)
    text = "\n\n".join(parts)
    if len(text) > _MEMORY_TEXT_LIMIT:
        text = text[:_MEMORY_TEXT_LIMIT] + "\n…（记忆上下文已截断）"
    return {
        "text": text,
        "explicit_chars": len(str(explicit_text or "")),
        "episodes": counts["episodes"],
        "reflections": counts["reflections"],
        "user_memory_chars": counts["user_memory_chars"],
    }


async def record_episode(
    task: str,
    answer: str,
    *,
    success: bool = True,
    trace: list[dict[str, Any]] | None = None,
    project: str = "default",
    db_path: str | None = None,
) -> int | None:
    """Persist a finished task as an episode for future retrieval."""
    if not str(task or "").strip() or not str(answer or "").strip():
        return None
    db = db_path or _resolve_db_path()
    if not db:
        return None
    try:
        from entelechy.memory.episodic_store import EpisodicStore

        store = EpisodicStore(db)
        return await store.add_episode(
            str(task)[:2000],
            str(answer)[:4000],
            list(trace or [])[:50],
            success=bool(success),
            project=project or "default",
        )
    except Exception as exc:  # noqa: BLE001
        logger.debug("episode recording skipped: %s", exc)
        return None
