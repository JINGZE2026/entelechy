"""Unified 5-layer memory facade."""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass

from entelechy.config import MemoryConfig
from entelechy.memory.episodic_store import EpisodicStore
from entelechy.memory.graph_memory import GraphMemory
from entelechy.memory.meta_cognitive import MetaCognitiveMemory, KnowledgeGap
from entelechy.memory.skill_memory import SkillMemory
from entelechy.memory.working_memory import WorkingMemory

logger = logging.getLogger(__name__)


@dataclass
class MemoryContext:
    """All 5 layers combined into a single context string for prompt injection."""

    working_summary: str
    episodic_snippets: list[str]
    entity_context: str
    skill_context: str
    meta_notes: str
    combined: str


class AgentMemory:
    """Unified 5-layer memory facade."""

    def __init__(self, config: MemoryConfig, skill_dir: str | "os.PathLike[str]" | None = None) -> None:
        from entelechy.config import get_data_paths

        self.config = config
        self.working = WorkingMemory(window_size=config.working_window)
        self.episodic = EpisodicStore(db_path=config.db_path)
        self.graph = GraphMemory(db_path=config.db_path)
        resolved_skill_dir = (
            os.fspath(skill_dir) if skill_dir is not None else str(get_data_paths().skills_dir)
        )
        self.skills = SkillMemory(skill_dir=resolved_skill_dir)
        self.meta_cognitive = MetaCognitiveMemory(db_path=config.db_path)
        # Link episodic store to graph memory for entity extraction
        self.episodic.graph_memory = self.graph

    def get_working_memory(self) -> WorkingMemory:
        return self.working

    async def add_episode(self, query: str, response: str, trace: list[dict], success: bool) -> int:
        return await self.episodic.add_episode_with_entities(query, response, trace, success)

    async def search_episodes(self, query: str, top_k: int | None = None) -> list:
        k = top_k or self.config.recall_top_k
        return await self.episodic.search(query, top_k=k)

    async def extract_entities(self, text: str, episode_id: int) -> list:
        from entelechy.memory.graph_memory import Entity
        return await self.graph.extract_entities(text, episode_id)

    async def query_entity_graph(self, entity_name: str):
        from entelechy.memory.graph_memory import EntityGraph
        return await self.graph.query(entity_name)

    def get_skill_memory(self) -> SkillMemory:
        return self.skills

    async def track_uncertainty(self, query: str, answer: str, confidence: float, episode_id: int) -> None:
        await self.meta_cognitive.track_uncertainty(query, answer, confidence, episode_id)

    async def get_knowledge_gaps(self, top_k: int = 5) -> list[KnowledgeGap]:
        return await self.meta_cognitive.get_knowledge_gaps(top_k)

    async def retrieve(self, query: str, context: dict | None = None) -> MemoryContext:
        """Orchestrate all 5 layers into a single MemoryContext."""
        # L1: Working memory summary
        working_summary = self.working.get_summary(max_chars=2000)

        # L2: Search episodic memory
        episodes = await self.episodic.search(query, top_k=self.config.recall_top_k)
        episodic_snippets = [f"Q: {ep.query}\nA: {ep.response}" for ep in episodes[:3]]

        # L3: Extract entities from query, query entity graph
        entity_context = ""
        try:
            entities = await self.graph.extract_entities(query, episode_id=-1)
            if entities:
                for entity in entities[:2]:
                    graph = await self.graph.query(entity.name)
                    if graph:
                        entity_context = f"Entity: {graph.entity.name} ({graph.entity.type})\n"
                        rels = [f"{r.source} --{r.relation}--> {r.target}" for r in graph.relations[:5]]
                        if rels:
                            entity_context += "\n".join(rels)
                        break
        except Exception as exc:
            logger.warning("Entity context extraction failed: %s", exc)

        # L4: Skill context (tiered loading)
        skill_context = self.skills.get_skill_context_tiered(query, max_tokens=1000)

        # L5: Meta-cognitive notes
        meta_notes = ""
        try:
            topic = self.meta_cognitive._extract_topic(query)
            uncertainty = await self.meta_cognitive.get_uncertainty(topic)
            if uncertainty and uncertainty.avg_confidence < 0.5:
                meta_notes = f"WARNING: Low confidence ({uncertainty.avg_confidence:.2f}) on topic '{topic}'. "
                gaps = await self.meta_cognitive.get_knowledge_gaps(top_k=3)
                if gaps:
                    meta_notes += "Knowledge gaps: " + ", ".join(g.topic for g in gaps)
            else:
                meta_notes = "Confidence is adequate for this topic."
        except Exception as exc:
            logger.warning("Meta-cognitive check failed: %s", exc)
            meta_notes = "Meta-cognitive check unavailable."

        # Combine all layers
        combined = self._format_combined(
            working_summary, episodic_snippets, entity_context, skill_context, meta_notes
        )

        return MemoryContext(
            working_summary=working_summary,
            episodic_snippets=episodic_snippets,
            entity_context=entity_context,
            skill_context=skill_context,
            meta_notes=meta_notes,
            combined=combined,
        )

    def _format_combined(
        self,
        working_summary: str,
        episodic_snippets: list[str],
        entity_context: str,
        skill_context: str,
        meta_notes: str,
    ) -> str:
        parts = []
        parts.append("=== WORKING MEMORY ===")
        parts.append(working_summary or "(empty)")
        parts.append("")
        parts.append("=== EPISODIC MEMORY ===")
        if episodic_snippets:
            parts.extend(episodic_snippets)
        else:
            parts.append("(no relevant episodes)")
        parts.append("")
        parts.append("=== SEMANTIC MEMORY (ENTITY GRAPH) ===")
        parts.append(entity_context or "(no entities found)")
        parts.append("")
        parts.append("=== PROCEDURAL MEMORY (SKILLS) ===")
        parts.append(skill_context or "(no relevant skills)")
        parts.append("")
        parts.append("=== META-COGNITIVE NOTES ===")
        parts.append(meta_notes or "(no meta notes)")
        return "\n".join(parts)
