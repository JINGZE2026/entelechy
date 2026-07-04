"""Skill memory: skill document CRUD with Markdown + JSON metadata."""
from __future__ import annotations

import json
import logging
import os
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

    def __init__(self, skill_dir: str, llm_adapter=None) -> None:
        self.skill_dir = skill_dir
        self.llm_adapter = llm_adapter
        os.makedirs(self.skill_dir, exist_ok=True)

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

    def _format_skill_md(self, name: str, content: str) -> str:
        if not content.strip().startswith("#"):
            content = f"# Skill: {name}\n\n{content}"
        return content

    def create_skill(self, name: str, content: str, metadata: dict | None = None) -> SkillRecord:
        """Create a new skill with SKILL.md and meta.json."""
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
        """List all skills in the skill directory."""
        skills: list[SkillRecord] = []
        try:
            for entry in os.listdir(self.skill_dir):
                entry_path = os.path.join(self.skill_dir, entry)
                if os.path.isdir(entry_path):
                    skill = self.read_skill(entry)
                    if skill is not None:
                        skills.append(skill)
        except Exception as exc:
            logger.exception("Failed to list skills: %s", exc)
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
