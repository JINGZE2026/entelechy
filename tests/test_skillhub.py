"""Tests for SkillHub client and skill recommender."""
from __future__ import annotations

import asyncio
import pytest

from entelechy.market.skillhub_client import (
    SkillHubClient,
    SkillInfo,
    SearchResult,
    SearchMethod,
    get_skillhub_client,
    search_skills,
    recommend_skills,
)
from entelechy.market.skill_recommender import (
    SkillRecommender,
    extract_search_terms,
    recommend_for_query,
    get_recommender,
)


# ---------------------------------------------------------------------------
# SkillInfo tests
# ---------------------------------------------------------------------------

class TestSkillInfo:
    def test_display_name_fallback(self):
        s = SkillInfo(name="", slug="my-skill")
        assert s.display_name == "my-skill"

    def test_display_name_primary(self):
        s = SkillInfo(name="PDF Master", slug="pdf-master")
        assert s.display_name == "PDF Master"

    def test_to_dict(self):
        s = SkillInfo(name="Test", slug="test", description="A test skill", category="dev")
        d = s.to_dict()
        assert d["name"] == "Test"
        assert d["slug"] == "test"
        assert d["category"] == "dev"


# ---------------------------------------------------------------------------
# SkillHubClient tests
# ---------------------------------------------------------------------------

class TestSkillHubClient:
    def test_client_init_no_key(self):
        client = SkillHubClient()
        assert client.api_key is None
        assert "Authorization" not in client._headers

    def test_client_init_with_key(self):
        client = SkillHubClient(api_key="sk-test-123")
        assert client.api_key == "sk-test-123"
        assert client._headers["Authorization"] == "Bearer sk-test-123"

    def test_get_install_command_explicit(self):
        client = SkillHubClient()
        s = SkillInfo(name="My Skill", slug="my-skill", install_cmd="skillhub install org/my-skill")
        assert client.get_install_command(s) == "skillhub install org/my-skill"

    def test_get_install_command_generated(self):
        client = SkillHubClient()
        s = SkillInfo(name="PDF Master", slug="pdf-master")
        cmd = client.get_install_command(s)
        assert "pdf-master" in cmd

    def test_parse_api_skill(self):
        data = {
            "name": "Test Skill",
            "slug": "test-skill",
            "description": "A test",
            "category": "development",
            "score": 4.5,
            "stars": 100,
            "installCount": 5000,
        }
        s = SkillHubClient._parse_api_skill(data)
        assert s.name == "Test Skill"
        assert s.slug == "test-skill"
        assert s.score == 4.5
        assert s.downloads == 5000

    def test_parse_api_skill_aliases(self):
        data = {"id": "x", "aiScore": 3.8, "owner": "acme"}
        s = SkillHubClient._parse_api_skill(data)
        assert s.slug == "x"
        assert s.score == 3.8
        assert s.author == "acme"


# ---------------------------------------------------------------------------
# Singleton tests
# ---------------------------------------------------------------------------

class TestSingletons:
    def test_get_client_creates_default(self):
        import entelechy.market.skillhub_client as mod
        mod._default_client = None  # Reset
        client = get_skillhub_client()
        assert isinstance(client, SkillHubClient)

    def test_get_client_with_key(self):
        import entelechy.market.skillhub_client as mod
        mod._default_client = None
        client = get_skillhub_client(api_key="sk-xxx")
        assert client.api_key == "sk-xxx"


# ---------------------------------------------------------------------------
# SkillRecommender tests
# ---------------------------------------------------------------------------

class TestSkillRecommender:
    def test_extract_search_terms_ppt(self):
        terms = extract_search_terms("帮我做一个PPT")
        assert any("ppt" in t for t in terms)

    def test_extract_search_terms_pdf(self):
        terms = extract_search_terms("处理PDF文件")
        assert any("pdf" in t for t in terms)

    def test_extract_search_terms_article(self):
        terms = extract_search_terms("写一篇公众号文章")
        assert len(terms) > 0

    def test_extract_search_terms_no_match(self):
        terms = extract_search_terms("今天天气怎么样")
        assert terms == []

    def test_format_recommendations_cli_empty(self):
        r = SkillRecommender()
        assert r.format_recommendations([], style="cli") == ""

    def test_format_recommendations_cli(self):
        r = SkillRecommender()
        skills = [
            SkillInfo(name="PDF Master", slug="pdf-master", description="Process PDF files"),
        ]
        text = r.format_recommendations(skills, style="cli")
        assert "PDF Master" in text
        assert "SkillHub" in text

    def test_format_recommendations_markdown(self):
        r = SkillRecommender()
        skills = [SkillInfo(name="Test", slug="test", description="A test")]
        text = r.format_recommendations(skills, style="markdown")
        assert "**Test**" in text

    def test_format_recommendations_web(self):
        r = SkillRecommender()
        skills = [SkillInfo(name="Test", slug="test", description="A test")]
        text = r.format_recommendations(skills, style="web")
        assert "skill-recommendations" in text

    def test_add_installed(self):
        r = SkillRecommender()
        r.add_installed("my-skill")
        assert "my-skill" in r.installed_skills

    def test_get_recommender_creates_default(self):
        import entelechy.market.skill_recommender as mod
        mod._recommender = None
        r = get_recommender()
        assert isinstance(r, SkillRecommender)


# ---------------------------------------------------------------------------
# Agent integration test
# ---------------------------------------------------------------------------

class TestAgentIntegration:
    @pytest.mark.asyncio
    async def test_agent_has_recommend_method(self):
        from entelechy.legacy.agent import ReActAgent
        from entelechy.config import AgentConfig
        config = AgentConfig()
        config.llm.api_key = "test-key"
        config.llm.provider = "openai"
        agent = ReActAgent(config)
        assert hasattr(agent, "get_skill_recommendations")
        assert asyncio.iscoroutinefunction(agent.get_skill_recommendations)

    @pytest.mark.asyncio
    async def test_recommend_returns_string(self):
        from entelechy.legacy.agent import ReActAgent
        from entelechy.config import AgentConfig
        config = AgentConfig()
        config.llm.api_key = "test-key"
        config.llm.provider = "openai"
        agent = ReActAgent(config)
        # May return empty string if SkillHub is unreachable, but must not raise
        result = await agent.get_skill_recommendations("帮我做PPT")
        assert isinstance(result, str)


# ---------------------------------------------------------------------------
# SearchMethod enum tests
# ---------------------------------------------------------------------------

class TestSearchMethod:
    def test_hybrid(self):
        assert SearchMethod.HYBRID.value == "hybrid"

    def test_embedding(self):
        assert SearchMethod.EMBEDDING.value == "embedding"

    def test_fulltext(self):
        assert SearchMethod.FULLTEXT.value == "fulltext"
