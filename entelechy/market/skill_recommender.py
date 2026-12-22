"""Skill recommender — suggest relevant skills from SkillHub based on user queries.

When a user issues a command that the agent can't fully handle with existing tools,
the recommender queries SkillHub for matching skills and presents them.

Integration points:
- CLI: after agent response, show recommendation hint
- Web UI: show recommendation cards below response
- Agent: hook into _needs_tools / run flow
"""
from __future__ import annotations

import asyncio
import logging
import re
from typing import Any

from entelechy.market.skillhub_client import (
    SkillHubClient,
    SkillInfo,
    SearchResult,
    get_skillhub_client,
)

logger = logging.getLogger(__name__)

# ------------------------------------------------------------------
# Query → SkillHub search term mapping
# ------------------------------------------------------------------

# Patterns that suggest the user might benefit from a skill
_SKILL_PATTERNS: list[tuple[re.Pattern, str]] = []

# Common task → search keyword mappings
_TASK_KEYWORDS: dict[str, str] = {
    # Content creation
    "写文章": "content writing",
    "写文案": "copywriting",
    "公众号": "wechat article",
    "小红书": "xiaohongshu",
    "排版": "formatting publish",
    "PPT": "ppt generation",
    "做PPT": "ppt generation",
    "生成PPT": "ppt generation",
    # Data processing
    "处理PDF": "pdf processing",
    "合并PDF": "pdf merge",
    "PDF转": "pdf convert",
    "处理Excel": "excel data",
    "数据清洗": "data cleaning",
    "数据分析": "data analysis",
    "可视化": "data visualization chart",
    # Development
    "代码审查": "code review",
    "写测试": "testing",
    "部署": "deployment",
    "监控": "monitoring observability",
    # Research
    "论文": "academic paper research",
    "文献": "literature search",
    "翻译": "translation",
    # Business
    "合同": "contract legal",
    "邮件": "email assistant",
    "会议纪要": "meeting summary",
    "周报": "report writing",
    "月报": "report writing",
}


def _init_patterns() -> None:
    """Compile regex patterns for task keyword matching."""
    global _SKILL_PATTERNS
    if _SKILL_PATTERNS:
        return
    for cn_key, search_term in _TASK_KEYWORDS.items():
        _SKILL_PATTERNS.append((re.compile(re.escape(cn_key), re.I), search_term))


def extract_search_terms(query: str) -> list[str]:
    """Extract SkillHub search terms from a user query.

    Returns list of search terms (may be empty if query matches existing tools).
    """
    _init_patterns()
    terms = []
    seen = set()
    for pattern, search_term in _SKILL_PATTERNS:
        if pattern.search(query) and search_term not in seen:
            terms.append(search_term)
            seen.add(search_term)
    return terms


# ------------------------------------------------------------------
# Skill Recommender
# ------------------------------------------------------------------

class SkillRecommender:
    """Recommends skills from SkillHub based on user queries.

    Usage:
        recommender = SkillRecommender(api_key="sk-sh-xxx")
        recs = await recommender.recommend("帮我写一篇公众号文章")
        for r in recs:
            print(f"  {r.name}: {r.description[:50]}")
            print(f"  Install: {recommender.get_install_cmd(r)}")
    """

    def __init__(
        self,
        api_key: str | None = None,
        max_recommendations: int = 3,
        installed_skills: list[str] | None = None,
    ):
        self.client = get_skillhub_client(api_key)
        self.max_recommendations = max_recommendations
        self.installed_skills = list(installed_skills or [])

    async def recommend(self, query: str) -> list[SkillInfo]:
        """Get skill recommendations for a user query.

        Extracts search terms from the query, searches SkillHub,
        filters out installed skills, and returns top recommendations.
        """
        terms = extract_search_terms(query)
        if not terms:
            # No specific keywords found — try the raw query
            terms = [query]

        all_skills: list[SkillInfo] = []
        seen_slugs: set[str] = set()

        for term in terms:
            try:
                result = await self.client.search(term, limit=5)
                for skill in result.skills:
                    if skill.slug not in seen_slugs:
                        seen_slugs.add(skill.slug)
                        all_skills.append(skill)
            except Exception as exc:
                logger.debug("SkillHub search for '%s' failed: %s", term, exc)

        # Filter out already installed
        installed_set = set(self.installed_skills)
        filtered = [
            s for s in all_skills
            if s.slug not in installed_set and s.name not in installed_set
        ]

        # Sort by score/downloads, take top N
        filtered.sort(key=lambda s: (s.score, s.downloads), reverse=True)
        return filtered[:self.max_recommendations]

    def format_recommendations(
        self,
        recommendations: list[SkillInfo],
        style: str = "cli",
    ) -> str:
        """Format recommendations for display.

        Args:
            recommendations: List of recommended skills.
            style: "cli" for terminal, "web" for HTML, "markdown" for MD.

        Returns:
            Formatted string.
        """
        if not recommendations:
            return ""

        if style == "cli":
            lines = ["\n💡 [SkillHub推荐] 以下技能可能帮你更好地完成此任务:"]
            for i, s in enumerate(recommendations, 1):
                install = self.get_install_cmd(s)
                desc = s.description[:60] if s.description else ""
                lines.append(f"  {i}. {s.display_name}  {desc}")
                lines.append(f"     安装: {install}")
            lines.append("  (查看更多: https://skillhub.cn)")
            return "\n".join(lines)

        elif style == "web":
            parts = ['<div class="skill-recommendations">']
            parts.append('<p>💡 <strong>SkillHub推荐</strong> 以下技能可能帮你更好地完成此任务:</p>')
            for s in recommendations:
                install = self.get_install_cmd(s)
                parts.append(
                    f'<div class="skill-card">'
                    f'<strong>{s.display_name}</strong> '
                    f'<span>{s.description[:80]}</span><br/>'
                    f'<code>{install}</code>'
                    f'</div>'
                )
            parts.append('</div>')
            return "\n".join(parts)

        else:  # markdown
            lines = ["💡 **SkillHub推荐** 以下技能可能帮你更好地完成此任务:"]
            for s in recommendations:
                install = self.get_install_cmd(s)
                lines.append(f"- **{s.display_name}**: {s.description[:60]} — `{install}`")
            return "\n".join(lines)

    def get_install_cmd(self, skill: SkillInfo) -> str:
        """Generate install command for a skill."""
        return self.client.get_install_command(skill)

    def add_installed(self, skill_name: str) -> None:
        """Mark a skill as installed (to avoid re-recommending)."""
        if skill_name not in self.installed_skills:
            self.installed_skills.append(skill_name)


# ---------------------------------------------------------------------------
# Singleton for convenience
# ---------------------------------------------------------------------------

_recommender: SkillRecommender | None = None


def get_recommender(
    api_key: str | None = None,
    installed: list[str] | None = None,
) -> SkillRecommender:
    """Get or create the default skill recommender."""
    global _recommender
    if _recommender is None:
        _recommender = SkillRecommender(
            api_key=api_key,
            installed_skills=installed,
        )
    return _recommender


async def recommend_for_query(
    query: str,
    api_key: str | None = None,
    installed: list[str] | None = None,
    style: str = "cli",
) -> str:
    """One-shot: get formatted recommendations for a query."""
    recommender = get_recommender(api_key, installed)
    recs = await recommender.recommend(query)
    return recommender.format_recommendations(recs, style=style)
