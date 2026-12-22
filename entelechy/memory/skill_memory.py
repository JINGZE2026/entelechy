"""Skill memory: skill document CRUD with Markdown + JSON metadata."""
from __future__ import annotations

import json
import logging
import os
import re
import shutil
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

    def _version_dir(self, name: str) -> str:
        """Return the version history directory for a skill."""
        return os.path.join(self._skill_path(name), "_versions")

    def _save_version_snapshot(self, name: str, record: SkillRecord) -> int:
        """Save a snapshot of the current skill content + metadata.

        Returns the version number of the saved snapshot.
        """
        version_dir = self._version_dir(name)
        os.makedirs(version_dir, exist_ok=True)

        # Determine next version number
        meta = record.metadata
        versions_list = meta.get("versions", [])
        current_ver = meta.get("version", len(versions_list))
        snapshot_ver = current_ver  # snapshot the current version

        # Save SKILL.md snapshot
        snapshot_md = os.path.join(version_dir, f"v{snapshot_ver}.md")
        with open(snapshot_md, "w", encoding="utf-8") as f:
            f.write(record.content)

        # Save metadata snapshot
        snapshot_meta = os.path.join(version_dir, f"v{snapshot_ver}.json")
        with open(snapshot_meta, "w", encoding="utf-8") as f:
            json.dump(meta, f, indent=2, ensure_ascii=False)

        logger.info("SkillMemory: saved version %d snapshot for %s", snapshot_ver, name)
        return snapshot_ver

    def update_skill(
        self,
        name: str,
        content: str | None = None,
        metadata_updates: dict | None = None,
    ) -> SkillRecord:
        """Update an existing skill's content and/or metadata.

        Automatically saves a version snapshot before overwriting.
        """
        try:
            record = self.read_skill(name)
            if record is None:
                raise FileNotFoundError(f"Skill not found: {name}")

            # Save snapshot of current version before overwriting
            self._save_version_snapshot(name, record)
            previous_ver = int(record.metadata.get("version", 1))

            if content is not None:
                md_content = self._format_skill_md(name, content)
                with open(self._skill_md_path(name), "w", encoding="utf-8") as f:
                    f.write(md_content)
                record.content = md_content
            if metadata_updates:
                meta = record.metadata
                meta.update(metadata_updates)

            # Increment version number after saving snapshot
            meta = record.metadata
            requested_ver = (metadata_updates or {}).get("version")
            new_ver = int(requested_ver) if requested_ver is not None else previous_ver + 1
            if new_ver <= previous_ver:
                new_ver = previous_ver + 1
            now = datetime.now(timezone.utc).isoformat()
            meta["version"] = new_ver
            versions_list = meta.get("versions", [])
            if not any(int(item.get("version", -1)) == new_ver for item in versions_list):
                versions_list.append({"version": new_ver, "created_at": now, "score": 0})
            meta["versions"] = versions_list

            with open(self._skill_meta_path(name), "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=2, ensure_ascii=False)
            record.metadata = meta
            return record
        except Exception as exc:
            logger.exception("Failed to update skill %s: %s", name, exc)
            raise

    def rollback_skill(self, name: str, version: int | None = None) -> SkillRecord:
        """Roll back a skill to a previous version.

        Args:
            name: Skill name.
            version: Target version number. If None, rolls back to the
                     previous version (current version - 1).

        Returns:
            The restored SkillRecord.

        Raises:
            FileNotFoundError: If the skill or target version snapshot doesn't exist.
            ValueError: If no version history is available.
        """
        record = self.read_skill(name)
        if record is None:
            raise FileNotFoundError(f"Skill not found: {name}")

        # Determine target version
        meta = record.metadata
        versions_list = meta.get("versions", [])
        current_ver = meta.get("version", len(versions_list))

        if version is None:
            # Roll back to previous version
            version = current_ver - 1

        if version < 1:
            raise ValueError(f"Cannot rollback to version {version}: version must be >= 1")
        if version >= current_ver:
            raise ValueError(
                f"Cannot rollback to version {version}: current version is {current_ver}. "
                f"Use a version number < {current_ver}."
            )

        # Save snapshot of current version before rollback (so we can undo the rollback)
        self._save_version_snapshot(name, record)

        # Load the target version snapshot
        version_dir = self._version_dir(name)
        snapshot_md = os.path.join(version_dir, f"v{version}.md")
        snapshot_meta = os.path.join(version_dir, f"v{version}.json")

        if not os.path.exists(snapshot_md):
            raise FileNotFoundError(
                f"Version {version} snapshot not found for skill {name}. "
                f"Available versions may have been created before version tracking was enabled."
            )

        # Restore content
        with open(snapshot_md, "r", encoding="utf-8") as f:
            old_content = f.read()
        with open(self._skill_md_path(name), "w", encoding="utf-8") as f:
            f.write(old_content)

        # Restore metadata
        old_meta: dict = {}
        if os.path.exists(snapshot_meta):
            with open(snapshot_meta, "r", encoding="utf-8") as f:
                old_meta = json.load(f)

        # Update metadata: keep version history but set current version
        old_meta["rolled_back_from"] = current_ver
        old_meta["rollback_at"] = datetime.now(timezone.utc).isoformat()
        with open(self._skill_meta_path(name), "w", encoding="utf-8") as f:
            json.dump(old_meta, f, indent=2, ensure_ascii=False)

        logger.info("SkillMemory: rolled back %s from v%d to v%d", name, current_ver, version)

        return SkillRecord(
            name=name,
            content=old_content,
            metadata=old_meta,
            path=self._skill_path(name),
        )

    def list_versions(self, name: str) -> list[dict]:
        """List available version snapshots for a skill.

        Returns a list of dicts with version number and timestamp.
        """
        version_dir = self._version_dir(name)
        if not os.path.isdir(version_dir):
            return []

        versions: list[dict] = []
        for fname in os.listdir(version_dir):
            if fname.endswith(".md") and fname.startswith("v"):
                ver_str = fname[1:-3]  # strip 'v' and '.md'
                try:
                    ver_num = int(ver_str)
                except ValueError:
                    continue

                meta_path = os.path.join(version_dir, f"v{ver_num}.json")
                timestamp = ""
                if os.path.exists(meta_path):
                    try:
                        with open(meta_path, "r", encoding="utf-8") as f:
                            m = json.load(f)
                        timestamp = m.get("created_at", "")
                    except Exception:
                        pass

                versions.append({
                    "version": ver_num,
                    "timestamp": timestamp,
                    "snapshot_file": fname,
                })

        versions.sort(key=lambda v: v["version"])
        return versions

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

    def _tokens(self, text: str) -> set[str]:
        """Extract matchable tokens: Latin words (>=3 chars) + CJK bigrams.

        CJK bigrams let a Chinese query such as ``数据分析报表`` overlap a skill
        named ``数据分析`` (shared bigrams 数据/据分/分析), which a naive
        whole-string or single-character match would miss.
        """
        text = (text or "").lower()
        toks: set[str] = set(re.findall(r"[a-z0-9]{3,}", text))
        cjk = "".join(re.findall(r"[\u4e00-\u9fff]", text))
        for i in range(len(cjk) - 1):
            toks.add(cjk[i : i + 2])
        return toks

    def search_skills(self, query: str) -> list[SkillRecord]:
        """Token-based skill search (relevance + real-time surfacing).

        Matches when the query shares a meaningful token with a skill's name or
        content (Latin words >=3 chars, or shared CJK bigrams). Replaces the old
        whole-query-substring test, which almost never matched and left the
        Inspector's 技能 tab stuck at 0. Token overlap is the trigger for
        ``record_usage``.
        """
        results: list[SkillRecord] = []
        try:
            q_tokens = self._tokens(query)
            if not q_tokens:
                return results
            for skill in self.list_skills():
                name_l = skill.name.lower()
                text = (name_l + " " + skill.content).lower()
                if (q_tokens & self._tokens(text)) or (name_l and name_l in (query or "").lower()):
                    results.append(skill)
        except Exception as exc:
            logger.exception("Failed to search skills: %s", exc)
        return results

    def record_usage(self, name: str, success: bool = True) -> None:
        """Increment a skill's ``use_count`` and update its ``success_rate`` (EMA).

        Called when a skill is surfaced to / used by the agent so the Inspector's
        技能 tab reflects real activity instead of staying static at 0. Best-effort:
        missing or malformed skills are silently ignored.
        """
        try:
            rec = self.read_skill(name)
            if rec is None:
                return
            meta = rec.metadata
            count = int(meta.get("use_count", 0)) + 1
            prev_rate = float(meta.get("success_rate", 1.0))
            target = 1.0 if success else 0.0
            new_rate = max(0.0, min(1.0, prev_rate + (target - prev_rate) / count))
            meta["use_count"] = count
            meta["success_rate"] = round(new_rate, 3)
            with open(self._skill_meta_path(name), "w", encoding="utf-8") as f:
                json.dump(meta, f, indent=2, ensure_ascii=False)
        except Exception as exc:
            logger.debug("SkillMemory.record_usage failed for %s: %s", name, exc)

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
