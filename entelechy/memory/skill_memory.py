"""Skill memory: skill document CRUD with Markdown + JSON metadata."""
from __future__ import annotations

import json
import logging
import os
import re
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


@dataclass
class SkillRecord:
    name: str
    content: str  # Markdown content
    metadata: dict  # From meta.json
    path: str


class SkillMemory:
    """Manages skill documents (Markdown + meta.json) in a directory."""

    def __init__(self, skill_dir: str, llm_adapter=None, market_dir: str | None = None) -> None:
        self.skill_dir = skill_dir
        self.llm_adapter = llm_adapter
        self.market_dir = market_dir
        self._market_skills: set[str] = set()
        os.makedirs(self.skill_dir, exist_ok=True)

    def _market_skill_path(self, name: str) -> str | None:
        if not self.market_dir:
            return None
        return os.path.join(self.market_dir, name)

    def _market_skill_md_path(self, name: str) -> str | None:
        market_path = self._market_skill_path(name)
        if market_path is None:
            return None
        return os.path.join(market_path, "SKILL.md")

    def install_from_market(self, market_skill) -> SkillRecord:
        """Install a skill from the market into the skill memory.

        Reads SKILL.md from the market directory and registers it.
        """
        from entelechy.market import MarketSkill
        if not isinstance(market_skill, MarketSkill):
            raise TypeError("market_skill must be a MarketSkill instance")
        name = market_skill.name
        md_path = self._market_skill_md_path(name)
        if md_path is None or not os.path.exists(md_path):
            raise FileNotFoundError(f"Market skill {name} not found")
        with open(md_path, "r", encoding="utf-8") as f:
            content = f.read()
        meta = self._default_meta(name)
        meta["source"] = "market"
        meta["repo_url"] = market_skill.repo_url
        meta["version"] = market_skill.version
        meta["author"] = market_skill.author
        meta["security_score"] = market_skill.security_score
        self._market_skills.add(name)
        return SkillRecord(
            name=name,
            content=content,
            metadata=meta,
            path=md_path,
        )

    def _skill_path(self, name: str) -> str:
        return os.path.join(self.skill_dir, name)

    def _skill_md_path(self, name: str) -> str:
        return os.path.join(self._skill_path(name), "SKILL.md")

    def _skill_meta_path(self, name: str) -> str:
        return os.path.join(self._skill_path(name), "meta.json")

    def _default_meta(self, name: str) -> dict:
        now = datetime.now(timezone.utc).isoformat()
        return {
            "name": name,
            "created_at": now,
            "version": 1,
            "use_count": 0,
            "success_rate": 1.0,
            "avg_tokens": 0,
            "versions": [{"version": 1, "created_at": now, "score": 0}],
        }

    def _format_skill_md(self, name: str, content: str | dict) -> str:
        if isinstance(content, dict):
            parts = [f"# Skill: {name}\n"]
            for level in [1, 2, 3]:
                key = f"level_{level}"
                if key in content:
                    parts.append(f"## Level {level}\n\n{content[key]}\n")
            return "\n".join(parts)

        if not content.strip().startswith("#"):
            content = f"# Skill: {name}\n\n{content}"
        return content

    def create_skill(self, name: str, content: str | dict, metadata: dict | None = None) -> SkillRecord:
        """Create a new skill with SKILL.md and meta.json.

        *content* may be a full markdown string or a dict with keys
        ``level_1``, ``level_2``, and ``level_3`` which will be
        auto-assembled into the SKILL.md format.
        """
        try:
            os.makedirs(self._skill_path(name), exist_ok=True)
            meta = self._default_meta(name)
            if metadata:
                meta.update(metadata)
            md_content = self._format_skill_md(name, content)
            with open(self._skill_md_path(name), "w", encoding="utf-8") as f:
                f.write(md_content)
            with open(self._skill_meta_path(name), "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=2, ensure_ascii=False)
            return SkillRecord(
                name=name,
                content=md_content,
                metadata=meta,
                path=self._skill_path(name),
            )
        except Exception as exc:
            logger.exception("Failed to create skill %s: %s", name, exc)
            raise

    def read_skill(self, name: str) -> SkillRecord | None:
        """Read a skill by name. Returns None if not found."""
        md_path = self._skill_md_path(name)
        meta_path = self._skill_meta_path(name)
        if not os.path.exists(md_path):
            return None
        try:
            with open(md_path, "r", encoding="utf-8") as f:
                content = f.read()
            meta = {}
            if os.path.exists(meta_path):
                with open(meta_path, "r", encoding="utf-8") as f:
                    meta = json.load(f)
            return SkillRecord(
                name=name,
                content=content,
                metadata=meta,
                path=self._skill_path(name),
            )
        except Exception as exc:
            logger.exception("Failed to read skill %s: %s", name, exc)
            return None

    def update_skill(
        self,
        name: str,
        content: str | None = None,
        metadata_updates: dict | None = None,
    ) -> SkillRecord:
        """Update an existing skill's content and/or metadata."""
        try:
            record = self.read_skill(name)
            if record is None:
                raise FileNotFoundError(f"Skill not found: {name}")
            if content is not None:
                md_content = self._format_skill_md(name, content)
                with open(self._skill_md_path(name), "w", encoding="utf-8") as f:
                    f.write(md_content)
                record.content = md_content
            if metadata_updates:
                meta = record.metadata
                meta.update(metadata_updates)
                with open(self._skill_meta_path(name), "w", encoding="utf-8") as f:
                    json.dump(meta, f, indent=2, ensure_ascii=False)
                record.metadata = meta
            return record
        except Exception as exc:
            logger.exception("Failed to update skill %s: %s", name, exc)
            raise

    def list_skills(self) -> list[SkillRecord]:
        """List all skills in the skill directory, including market-installed skills."""
        skills: list[SkillRecord] = []
        seen: set[str] = set()
        try:
            for entry in os.listdir(self.skill_dir):
                entry_path = os.path.join(self.skill_dir, entry)
                if os.path.isdir(entry_path):
                    skill = self.read_skill(entry)
                    if skill is not None:
                        skills.append(skill)
                        seen.add(skill.name)
        except Exception as exc:
            logger.exception("Failed to list native skills: %s", exc)

        # Include market-installed skills
        if self.market_dir and os.path.isdir(self.market_dir):
            for name in self._market_skills:
                if name in seen:
                    continue
                md_path = self._market_skill_md_path(name)
                if md_path and os.path.exists(md_path):
                    try:
                        with open(md_path, "r", encoding="utf-8") as f:
                            content = f.read()
                        meta = self._default_meta(name)
                        meta["source"] = "market"
                        skills.append(
                            SkillRecord(
                                name=name,
                                content=content,
                                metadata=meta,
                                path=md_path,
                            )
                        )
                    except Exception as exc:
                        logger.exception("Failed to read market skill %s: %s", name, exc)
        return skills

    def search_skills(self, query: str) -> list[SkillRecord]:
        """Simple keyword search in skill content and name."""
        results: list[SkillRecord] = []
        try:
            query_lower = query.lower()
            for skill in self.list_skills():
                if query_lower in skill.content.lower() or query_lower in skill.name.lower():
                    results.append(skill)
        except Exception as exc:
            logger.exception("Failed to search skills: %s", exc)
        return results

    def get_skill_level(self, name: str, level: int) -> str:
        """Parse SKILL.md and extract content between ``## Level {level}`` and next ``## Level`` or EOF."""
        try:
            record = self.read_skill(name)
            if record is None:
                return ""
            pattern = rf"##\s*Level\s*{level}\s*\n\n?(.*?)(?=\n##\s*Level\s*\d+|$)"
            match = re.search(pattern, record.content, re.DOTALL)
            if match:
                return match.group(1).strip()
            return ""
        except Exception as exc:
            logger.exception("Failed to get skill level %s for %s: %s", level, name, exc)
            return ""

    def get_skill_context_tiered(self, query: str, max_tokens: int = 1000) -> str:
        """Return formatted skill context respecting a token budget.

        Algorithm:
        1. Search relevant skills (keyword match).
        2. Inject Level 1 only for each (~20 tokens each).
        3. If under budget, add Level 2 for top skills.
        4. If still under, add Level 3 for most relevant.
        """
        try:
            skills = self.search_skills(query)
            if not skills:
                return ""

            # Rough token estimate: 1 token ≈ 4 characters
            max_chars = max_tokens * 4
            budget = max_chars
            parts: list[str] = []

            # Phase 1: Level 1 for all skills
            l1_parts: list[str] = []
            for skill in skills:
                l1 = self.get_skill_level(skill.name, 1)
                if l1:
                    text = f"--- Skill: {skill.name} ---\n## Level 1\n{l1}\n"
                    l1_parts.append(text)
            l1_total = sum(len(p) for p in l1_parts)
            if l1_total <= budget:
                parts.extend(l1_parts)
                budget -= l1_total
            else:
                # Can't even fit all level 1s; include what fits
                for part in l1_parts:
                    if len(part) <= budget:
                        parts.append(part)
                        budget -= len(part)
                    else:
                        break
                return "\n".join(parts)

            # Phase 2: Level 2 for top skills
            if budget > 0:
                for skill in skills:
                    l2 = self.get_skill_level(skill.name, 2)
                    if l2:
                        text = f"## Level 2\n{l2}\n"
                        if len(text) > budget:
                            break
                        parts.append(text)
                        budget -= len(text)

            # Phase 3: Level 3 for most relevant
            if budget > 0:
                for skill in skills:
                    l3 = self.get_skill_level(skill.name, 3)
                    if l3:
                        text = f"## Level 3\n{l3}\n"
                        if len(text) > budget:
                            break
                        parts.append(text)
                        budget -= len(text)

            return "\n".join(parts)
        except Exception as exc:
            logger.exception("Failed to get tiered skill context: %s", exc)
            return ""

    def get_skill_context(self, query: str, max_skills: int = 3) -> str:
        """Return formatted skill context for prompt injection."""
        try:
            skills = self.search_skills(query)[:max_skills]
            if not skills:
                return ""
            parts: list[str] = []
            for skill in skills:
                parts.append(f"--- Skill: {skill.name} ---\n{skill.content}\n")
            return "\n".join(parts)
        except Exception as exc:
            logger.exception("Failed to get skill context: %s", exc)
            return ""
