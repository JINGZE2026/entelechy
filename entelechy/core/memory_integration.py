"""P3-D5: Deep integration between GraphMemory and EpisodicStore.

Provides a unified memory layer that cross-references entities from
GraphMemory with episodes from EpisodicStore, enabling queries that
span both structured knowledge and experiential memory.

Design:
- MemoryIntegrationLayer: Unified query and cross-referencing engine
- EntityEpisodeLink: Bidirectional link between entities and episodes
- UnifiedQuery: Cross-store query with ranking
- MemorySync: Background synchronization between stores
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Link types
# ---------------------------------------------------------------------------

class LinkType(str, Enum):
    """Types of entity-episode relationships."""
    MENTIONED = "mentioned"         # Entity mentioned in episode
    ACTED_UPON = "acted_upon"       # Entity was the object of an action
    CAUSED = "caused"               # Entity caused the episode
    CONTEXT = "context"             # Entity provides context
    OUTCOME = "outcome"             # Entity was an outcome of the episode
    PARTICIPANT = "participant"     # Entity participated in the episode


@dataclass
class EntityEpisodeLink:
    """Bidirectional link between a GraphMemory entity and an EpisodicStore episode."""
    entity_name: str
    episode_id: str
    link_type: LinkType = LinkType.MENTIONED
    confidence: float = 1.0
    created_at: float = 0.0
    metadata: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        if not self.created_at:
            self.created_at = time.time()

    def to_dict(self) -> dict[str, Any]:
        return {
            "entity_name": self.entity_name,
            "episode_id": self.episode_id,
            "link_type": self.link_type.value,
            "confidence": self.confidence,
            "created_at": self.created_at,
            "metadata": self.metadata,
        }

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> EntityEpisodeLink:
        return cls(
            entity_name=d["entity_name"],
            episode_id=d["episode_id"],
            link_type=LinkType(d.get("link_type", "mentioned")),
            confidence=d.get("confidence", 1.0),
            created_at=d.get("created_at", 0.0),
            metadata=d.get("metadata", {}),
        )


# ---------------------------------------------------------------------------
# Unified query result
# ---------------------------------------------------------------------------

class ResultSource(str, Enum):
    """Which memory store a result came from."""
    GRAPH = "graph"
    EPISODIC = "episodic"
    BOTH = "both"


@dataclass
class UnifiedResult:
    """A single result from a unified memory query."""
    source: ResultSource
    entity_name: str = ""
    entity_type: str = ""
    episode_id: str = ""
    episode_summary: str = ""
    score: float = 0.0
    link_type: LinkType | None = None
    data: dict[str, Any] = field(default_factory=dict)

    def to_dict(self) -> dict[str, Any]:
        return {
            "source": self.source.value,
            "entity_name": self.entity_name,
            "entity_type": self.entity_type,
            "episode_id": self.episode_id,
            "episode_summary": self.episode_summary,
            "score": self.score,
            "link_type": self.link_type.value if self.link_type else None,
            "data": self.data,
        }


# ---------------------------------------------------------------------------
# Memory integration layer
# ---------------------------------------------------------------------------

class MemoryIntegrationLayer:
    """Unified memory layer bridging GraphMemory and EpisodicStore.

    Provides:
    1. Cross-referencing: Link entities to episodes and vice versa
    2. Unified query: Search across both stores simultaneously
    3. Auto-linking: Automatically create links when entities are
       mentioned in episodes
    4. Entity enrichment: Augment entity data with related episodes
    5. Episode enrichment: Augment episode data with related entities
    """

    def __init__(self) -> None:
        self._links: list[EntityEpisodeLink] = []
        self._entity_index: dict[str, list[int]] = {}   # entity_name → [link indices]
        self._episode_index: dict[str, list[int]] = {}   # episode_id → [link indices]

    # ------------------------------------------------------------------
    # Link management
    # ------------------------------------------------------------------

    def add_link(self, link: EntityEpisodeLink) -> None:
        """Add a link between an entity and an episode."""
        idx = len(self._links)
        self._links.append(link)
        self._entity_index.setdefault(link.entity_name, []).append(idx)
        self._episode_index.setdefault(link.episode_id, []).append(idx)

    def add_links(self, links: list[EntityEpisodeLink]) -> None:
        """Add multiple links."""
        for link in links:
            self.add_link(link)

    def remove_links_for_entity(self, entity_name: str) -> int:
        """Remove all links for an entity. Returns count removed."""
        indices = self._entity_index.pop(entity_name, [])
        for idx in indices:
            self._links[idx] = None  # type: ignore[assignment]
        # Also clean episode index
        for ep_id, ep_indices in self._episode_index.items():
            self._episode_index[ep_id] = [i for i in ep_indices if i not in indices]
        return len(indices)

    def remove_links_for_episode(self, episode_id: str) -> int:
        """Remove all links for an episode. Returns count removed."""
        indices = self._episode_index.pop(episode_id, [])
        for idx in indices:
            self._links[idx] = None  # type: ignore[assignment]
        for en, en_indices in self._entity_index.items():
            self._entity_index[en] = [i for i in en_indices if i not in indices]
        return len(indices)

    # ------------------------------------------------------------------
    # Query
    # ------------------------------------------------------------------

    def get_links_for_entity(self, entity_name: str) -> list[EntityEpisodeLink]:
        """Get all links for an entity."""
        indices = self._entity_index.get(entity_name, [])
        return [self._links[i] for i in indices if self._links[i] is not None]

    def get_links_for_episode(self, episode_id: str) -> list[EntityEpisodeLink]:
        """Get all links for an episode."""
        indices = self._episode_index.get(episode_id, [])
        return [self._links[i] for i in indices if self._links[i] is not None]

    def get_related_entities(self, episode_id: str) -> list[str]:
        """Get entity names related to an episode."""
        links = self.get_links_for_episode(episode_id)
        return list({l.entity_name for l in links})

    def get_related_episodes(self, entity_name: str) -> list[str]:
        """Get episode IDs related to an entity."""
        links = self.get_links_for_entity(entity_name)
        return list({l.episode_id for l in links})

    def find_shared_episodes(self, entity_names: list[str]) -> list[str]:
        """Find episodes that involve all specified entities."""
        if not entity_names:
            return []
        episode_sets = []
        for name in entity_names:
            episodes = set(self.get_related_episodes(name))
            episode_sets.append(episodes)
        if not episode_sets:
            return []
        return list(episode_sets[0].intersection(*episode_sets[1:]))

    def find_connected_entities(self, entity_name: str, max_hops: int = 2) -> list[str]:
        """Find entities connected through shared episodes (graph traversal)."""
        visited: set[str] = {entity_name}
        frontier = {entity_name}
        for _ in range(max_hops):
            next_frontier: set[str] = set()
            for en in frontier:
                for ep_id in self.get_related_episodes(en):
                    for related in self.get_related_entities(ep_id):
                        if related not in visited:
                            visited.add(related)
                            next_frontier.add(related)
            frontier = next_frontier
            if not frontier:
                break
        visited.discard(entity_name)
        return list(visited)

    # ------------------------------------------------------------------
    # Auto-linking
    # ------------------------------------------------------------------

    def auto_link(self, entity_names: list[str], episode_id: str,
                  link_type: LinkType = LinkType.MENTIONED,
                  confidence: float = 0.8) -> int:
        """Automatically create links between entities and an episode.

        Returns number of links created.
        """
        created = 0
        for name in entity_names:
            # Check if link already exists
            existing = self.get_links_for_entity(name)
            already_linked = any(
                l.episode_id == episode_id and l.link_type == link_type
                for l in existing
            )
            if not already_linked:
                self.add_link(EntityEpisodeLink(
                    entity_name=name,
                    episode_id=episode_id,
                    link_type=link_type,
                    confidence=confidence,
                ))
                created += 1
        return created

    # ------------------------------------------------------------------
    # Unified query
    # ------------------------------------------------------------------

    def unified_search(self, query: str,
                       graph_results: list[dict[str, Any]] | None = None,
                       episodic_results: list[dict[str, Any]] | None = None,
                       cross_reference: bool = True) -> list[UnifiedResult]:
        """Perform a unified search across both memory stores.

        Takes pre-fetched results from GraphMemory and EpisodicStore,
        cross-references them via links, and returns a merged, ranked
        result set.
        """
        results: list[UnifiedResult] = []

        # Process graph results
        if graph_results:
            for gr in graph_results:
                result = UnifiedResult(
                    source=ResultSource.GRAPH,
                    entity_name=gr.get("name", ""),
                    entity_type=gr.get("type", ""),
                    score=gr.get("score", 0.0),
                    data=gr,
                )

                # Cross-reference with episodes
                if cross_reference and result.entity_name:
                    links = self.get_links_for_entity(result.entity_name)
                    if links:
                        result.source = ResultSource.BOTH
                        result.link_type = links[0].link_type
                        result.episode_id = links[0].episode_id
                        result.score = min(result.score * 1.2, 1.0)  # Boost cross-referenced

                results.append(result)

        # Process episodic results
        if episodic_results:
            for er in episodic_results:
                result = UnifiedResult(
                    source=ResultSource.EPISODIC,
                    episode_id=er.get("id", ""),
                    episode_summary=er.get("summary", er.get("content", "")),
                    score=er.get("score", 0.0),
                    data=er,
                )

                # Cross-reference with entities
                if cross_reference and result.episode_id:
                    links = self.get_links_for_episode(result.episode_id)
                    if links:
                        result.source = ResultSource.BOTH
                        result.link_type = links[0].link_type
                        result.entity_name = links[0].entity_name
                        result.score = min(result.score * 1.2, 1.0)

                results.append(result)

        # Sort by score descending
        results.sort(key=lambda r: r.score, reverse=True)
        return results

    # ------------------------------------------------------------------
    # Stats and export
    # ------------------------------------------------------------------

    @property
    def link_count(self) -> int:
        return sum(1 for l in self._links if l is not None)

    @property
    def entity_count(self) -> int:
        return len(self._entity_index)

    @property
    def episode_count(self) -> int:
        return len(self._episode_index)

    def get_stats(self) -> dict[str, Any]:
        """Get integration layer statistics."""
        link_type_counts: dict[str, int] = {}
        for link in self._links:
            if link is not None:
                link_type_counts[link.link_type.value] = link_type_counts.get(link.link_type.value, 0) + 1

        return {
            "total_links": self.link_count,
            "unique_entities": self.entity_count,
            "unique_episodes": self.episode_count,
            "link_type_distribution": link_type_counts,
        }

    def export_links(self) -> list[dict[str, Any]]:
        """Export all links as dicts."""
        return [l.to_dict() for l in self._links if l is not None]

    def import_links(self, data: list[dict[str, Any]]) -> int:
        """Import links from a list of dicts. Returns count imported."""
        count = 0
        for d in data:
            self.add_link(EntityEpisodeLink.from_dict(d))
            count += 1
        return count
