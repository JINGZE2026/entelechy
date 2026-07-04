"""Phase 3 tests for memory system: working, episodic, and skill memory."""
from __future__ import annotations

import os
import pytest
import tempfile
import shutil

from entelechy.memory.working_memory import WorkingMemory
from entelechy.memory.episodic_store import EpisodicStore, EpisodeRecord, ReflectionRecord
from entelechy.memory.skill_memory import SkillMemory, SkillRecord


# ---- WorkingMemory Tests ----

class TestWorkingMemory:
    def test_add_turn_and_get_context(self):
        wm = WorkingMemory(window_size=3)
        wm.add_turn("user", "hello")
        wm.add_turn("assistant", "hi there")
        ctx = wm.get_context()
        assert len(ctx) == 2
        assert ctx[0]["role"] == "user"
        assert ctx[1]["role"] == "assistant"

    def test_sliding_window_discards_old(self):
        wm = WorkingMemory(window_size=3)
        wm.add_turn("user", "1")
        wm.add_turn("assistant", "2")
        wm.add_turn("user", "3")
        wm.add_turn("assistant", "4")
        ctx = wm.get_context()
        assert len(ctx) == 3
        assert ctx[0]["content"] == "2"
        assert ctx[1]["content"] == "3"
        assert ctx[2]["content"] == "4"

    def test_get_summary_format_and_truncate(self):
        wm = WorkingMemory(window_size=2)
        wm.add_turn("user", "short")
        wm.add_turn("assistant", "response")
        summary = wm.get_summary(max_chars=1000)
        assert "[user] short" in summary
        assert "[assistant] response" in summary

    def test_clear(self):
        wm = WorkingMemory(window_size=5)
        wm.add_turn("user", "hello")
        wm.clear()
        assert wm.get_context() == []

    def test_metadata_optional(self):
        wm = WorkingMemory(window_size=2)
        wm.add_turn("user", "hello", metadata={"tool": "search"})
        ctx = wm.get_context()
        assert ctx[0]["metadata"]["tool"] == "search"


# ---- EpisodicStore Tests ----

class TestEpisodicStore:
    @pytest.fixture(autouse=True)
    def setup_db(self, tmp_path):
        self.db_path = str(tmp_path / "test_episodes.db")
        self.store = EpisodicStore(self.db_path)
        yield
        # cleanup
        if os.path.exists(self.db_path):
            os.unlink(self.db_path)

    @pytest.mark.asyncio
    async def test_add_and_search_episodes(self):
        ep_id = await self.store.add_episode(
            query="how to bake bread",
            response="mix flour and water, then bake",
            trace=[{"step": 1, "action": "mix"}],
            success=True,
        )
        assert ep_id > 0

        results = await self.store.search("bake bread", top_k=5)
        assert len(results) > 0
        assert isinstance(results[0], EpisodeRecord)
        assert "bread" in results[0].query.lower()
        assert results[0].success is True

    @pytest.mark.asyncio
    async def test_search_returns_relevant_results(self):
        await self.store.add_episode(
            query="how to bake sourdough bread",
            response="use starter and flour",
            trace=[],
            success=True,
        )
        await self.store.add_episode(
            query="how to drive a car",
            response="turn key and press gas",
            trace=[],
            success=True,
        )
        await self.store.add_episode(
            query="python list comprehension",
            response="[x for x in items]",
            trace=[],
            success=True,
        )

        results = await self.store.search("bake bread", top_k=5)
        assert len(results) >= 1
        # The bread episode should be the most relevant
        assert "bread" in results[0].query.lower()

    @pytest.mark.asyncio
    async def test_add_reflection_and_get(self):
        ep_id = await self.store.add_episode(
            query="q", response="r", trace=[], success=False
        )
        await self.store.add_reflection(
            episode_id=ep_id,
            failure_point="timeout",
            root_cause="network slow",
            strategy="add retry",
            linked_skill="web_search",
        )
        refs = await self.store.get_reflections("timeout", top_k=5)
        assert len(refs) == 1
        assert isinstance(refs[0], ReflectionRecord)
        assert refs[0].failure_point == "timeout"
        assert refs[0].linked_skill == "web_search"

    @pytest.mark.asyncio
    async def test_user_profile_persist(self):
        await self.store.update_user_profile({"style": "concise", "prefs": {"theme": "dark"}})
        profile = await self.store.get_user_profile()
        assert profile.get("style") == "concise"
        assert profile.get("prefs") == {"theme": "dark"}

    @pytest.mark.asyncio
    async def test_user_profile_upsert(self):
        await self.store.update_user_profile({"name": "Alice"})
        await self.store.update_user_profile({"name": "Bob"})
        profile = await self.store.get_user_profile()
        assert profile["name"] == "Bob"


# ---- SkillMemory Tests ----

class TestSkillMemory:
    @pytest.fixture(autouse=True)
    def setup_skills(self, tmp_path):
        self.skill_dir = str(tmp_path / "skills")
        self.memory = SkillMemory(self.skill_dir)
        yield
        if os.path.exists(self.skill_dir):
            shutil.rmtree(self.skill_dir)

    def test_create_and_read_skill(self):
        record = self.memory.create_skill(
            name="test_skill",
            content="## Description\nA test skill.\n\n## Trigger Conditions\nAlways.\n",
            metadata={"author": "tester"},
        )
        assert record.name == "test_skill"
        assert "A test skill" in record.content
        assert record.metadata["author"] == "tester"
        assert record.metadata["version"] == 1

        read = self.memory.read_skill("test_skill")
        assert read is not None
        assert read.content == record.content
        assert read.metadata["name"] == "test_skill"

    def test_read_nonexistent_skill(self):
        assert self.memory.read_skill("missing") is None

    def test_update_skill(self):
        self.memory.create_skill("updatable", "original content")
        updated = self.memory.update_skill(
            "updatable",
            content="updated content",
            metadata_updates={"version": 2},
        )
        assert "updated content" in updated.content
        assert updated.metadata["version"] == 2

    def test_list_skills(self):
        self.memory.create_skill("skill_a", "content a")
        self.memory.create_skill("skill_b", "content b")
        skills = self.memory.list_skills()
        names = {s.name for s in skills}
        assert "skill_a" in names
        assert "skill_b" in names

    def test_search_skills(self):
        self.memory.create_skill("web_search", "Search the web for information.")
        self.memory.create_skill("file_read", "Read files from disk.")
        self.memory.create_skill("code_exec", "Execute Python code.")

        results = self.memory.search_skills("web")
        assert len(results) == 1
        assert results[0].name == "web_search"

        results = self.memory.search_skills("code")
        assert len(results) == 1
        assert results[0].name == "code_exec"

    def test_get_skill_context(self):
        self.memory.create_skill("web_search", "Search the web.\n\n## Standard Procedure\n1. Query\n2. Parse")
        ctx = self.memory.get_skill_context("web", max_skills=3)
        assert "Skill: web_search" in ctx
        assert "Search the web" in ctx

    def test_skill_auto_header(self):
        record = self.memory.create_skill("no_header", "just some content")
        assert record.content.startswith("# Skill: no_header")
