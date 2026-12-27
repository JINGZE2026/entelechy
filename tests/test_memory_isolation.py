"""Memory must be scoped by project and safe to forget."""
from __future__ import annotations

import pytest

from entelechy.core.memory_bootstrap import build_layered_memory
from entelechy.memory.episodic_store import EpisodicStore
from entelechy.memory.explicit_memory import ExplicitMemoryStore


@pytest.mark.asyncio
async def test_episodic_search_and_layered_memory_are_project_scoped(tmp_path):
    db = tmp_path / "episodes.db"
    store = EpisodicStore(str(db))
    await store.add_episode(
        "xylophone quarterly secret", "ALPHA-PRIVATE", [],
        project="/projects/alpha",
    )
    await store.add_episode(
        "xylophone beta unrelated", "BETA-ANSWER", [],
        project="/projects/beta",
    )

    alpha = await store.search("xylophone", project="/projects/alpha")
    beta = await store.search("xylophone", project="/projects/beta")
    layered = await build_layered_memory(
        "xylophone", db_path=str(db), project="/projects/beta"
    )

    assert {e.response for e in alpha} == {"ALPHA-PRIVATE"}
    assert {e.response for e in beta} == {"BETA-ANSWER"}
    assert "BETA-ANSWER" in layered["text"]
    assert "ALPHA-PRIVATE" not in layered["text"]


@pytest.mark.asyncio
async def test_episodic_fts_accepts_filename_punctuation(tmp_path):
    store = EpisodicStore(str(tmp_path / "episodes.db"))
    await store.add_episode("alpha.txt secret", "FOUND", [], project="/projects/alpha")

    hits = await store.search("alpha.txt", project="/projects/alpha")

    assert [h.response for h in hits] == ["FOUND"]


@pytest.mark.asyncio
async def test_explicit_memory_tools_enforce_project_and_hard_purge(tmp_path, monkeypatch):
    import entelechy.tools.memory_tools as mt

    store = ExplicitMemoryStore(tmp_path / "explicit.db")
    alpha = store.add("preference", "alpha secret", project="/projects/alpha")
    monkeypatch.setattr(mt, "_store", lambda: store)

    cross_delete = await mt.memory_forget(
        memory_id=alpha["id"], context={"workspace": "/projects/beta"}
    )
    cross_write = await mt.memory_remember(
        content="poison", project="/projects/alpha",
        context={"workspace": "/projects/beta"},
    )
    assert cross_delete["success"] is False
    assert cross_write["success"] is False
    assert store.get(alpha["id"]) is not None
    assert store.search("poison", project="/projects/alpha") == []

    purged = await mt.memory_forget(
        memory_id=alpha["id"], hard=True,
        context={"workspace": "/projects/alpha"},
    )
    assert purged["success"] is True
    assert store.get(alpha["id"]) is None
    assert store.versions(alpha["id"]) == []
