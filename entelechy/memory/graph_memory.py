"""Graph memory: entity-relationship tracking backed by SQLite."""
from __future__ import annotations

import json
import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


@dataclass
class Entity:
    """An extracted entity from text."""

    name: str
    type: str  # person, organization, concept, location, regulation
    confidence: float
    episode_id: int


@dataclass
class Relation:
    """A relationship between two entities."""

    source: str
    relation: str
    target: str
    episode_id: int


@dataclass
class EntityGraph:
    """Graph view of an entity and its relations."""

    entity: Entity
    relations: list[Relation]
    related_episodes: list[int]


class GraphMemory:
    """Entity-relationship graph memory backed by SQLite."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS entities (
                        id INTEGER PRIMARY KEY,
                        name TEXT NOT NULL,
                        type TEXT NOT NULL,
                        confidence REAL NOT NULL,
                        episode_id INTEGER,
                        created_at TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS relations (
                        id INTEGER PRIMARY KEY,
                        source TEXT NOT NULL,
                        relation TEXT NOT NULL,
                        target TEXT NOT NULL,
                        episode_id INTEGER,
                        created_at TEXT
                    )
                    """
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_entities_name ON entities(name)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_relations_source ON relations(source)"
                )
                conn.execute(
                    "CREATE INDEX IF NOT EXISTS idx_relations_target ON relations(target)"
                )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to initialize graph database: %s", exc)
            raise

    async def extract_entities(self, text: str, episode_id: int) -> list[Entity]:
        """Extract entities from text using regex heuristics and store them."""
        entities: list[Entity] = []
        seen: set[str] = set()

        # Person patterns
        person_patterns = [
            r"(?:Mr\.|Ms\.|Mrs\.|Dr\.)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)",
            r"(?:said by|according to)\s+([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)",
        ]
        for pattern in person_patterns:
            for match in re.finditer(pattern, text):
                name = match.group(1).strip()
                if name and name not in seen:
                    seen.add(name)
                    entities.append(
                        Entity(
                            name=name,
                            type="person",
                            confidence=0.7,
                            episode_id=episode_id,
                        )
                    )

        # Organization patterns
        org_patterns = [
            r"([A-Z][a-zA-Z0-9]+(?:\s+[A-Z][a-zA-Z0-9]+)*\s+(?:Inc\.|Ltd\.|Corp\.|Company|Organization|Group))",
        ]
        for pattern in org_patterns:
            for match in re.finditer(pattern, text):
                name = match.group(1).strip()
                if name and name not in seen:
                    seen.add(name)
                    entities.append(
                        Entity(
                            name=name,
                            type="organization",
                            confidence=0.6,
                            episode_id=episode_id,
                        )
                    )

        # Location patterns
        loc_patterns = [
            r"(?:in\s+|at\s+|from\s+)([A-Z][a-zA-Z]+(?:\s+[A-Z][a-zA-Z]+)?)",
        ]
        for pattern in loc_patterns:
            for match in re.finditer(pattern, text):
                name = match.group(1).strip()
                if name and name not in seen and len(name) > 2:
                    seen.add(name)
                    entities.append(
                        Entity(
                            name=name,
                            type="location",
                            confidence=0.5,
                            episode_id=episode_id,
                        )
                    )

        # Regulation patterns
        reg_patterns = [
            r"([A-Z][a-zA-Z0-9]+(?:\s+[A-Z][a-zA-Z0-9]+)*\s+(?:Act|Law|Regulation|Policy|Standard))",
        ]
        for pattern in reg_patterns:
            for match in re.finditer(pattern, text):
                name = match.group(1).strip()
                # Strip leading articles that may be captured
                for article in ("The ", "A ", "An "):
                    if name.startswith(article):
                        name = name[len(article):]
                        break
                if name and name not in seen:
                    seen.add(name)
                    entities.append(
                        Entity(
                            name=name,
                            type="regulation",
                            confidence=0.6,
                            episode_id=episode_id,
                        )
                    )

        # Store extracted entities
        try:
            with sqlite3.connect(self.db_path) as conn:
                created_at = datetime.now(timezone.utc).isoformat()
                for entity in entities:
                    conn.execute(
                        """
                        INSERT INTO entities (name, type, confidence, episode_id, created_at)
                        VALUES (?, ?, ?, ?, ?)
                        """,
                        (
                            entity.name,
                            entity.type,
                            entity.confidence,
                            entity.episode_id,
                            created_at,
                        ),
                    )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to store entities: %s", exc)

        return entities

    async def add_relation(
        self, entity_a: str, relation: str, entity_b: str, episode_id: int
    ) -> None:
        """Add a directed relationship between two entities."""
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO relations (source, relation, target, episode_id, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (entity_a, relation, entity_b, episode_id, created_at),
                )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to add relation: %s", exc)

    async def query(self, entity_name: str) -> EntityGraph | None:
        """Retrieve the entity graph for a given entity name."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                row = conn.execute(
                    """
                    SELECT name, type, confidence, episode_id
                    FROM entities
                    WHERE name = ?
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (entity_name,),
                ).fetchone()

                if row:
                    entity = Entity(
                        name=row[0],
                        type=row[1],
                        confidence=row[2],
                        episode_id=row[3],
                    )
                else:
                    # Entity may only appear in relations; create a synthetic record
                    rel_row = conn.execute(
                        """
                        SELECT source, target, episode_id
                        FROM relations
                        WHERE source = ? OR target = ?
                        LIMIT 1
                        """,
                        (entity_name, entity_name),
                    ).fetchone()
                    if not rel_row:
                        return None
                    entity = Entity(
                        name=entity_name,
                        type="unknown",
                        confidence=0.0,
                        episode_id=rel_row[2],
                    )

                rel_rows = conn.execute(
                    """
                    SELECT source, relation, target, episode_id
                    FROM relations
                    WHERE source = ? OR target = ?
                    """,
                    (entity_name, entity_name),
                ).fetchall()
                relations = [
                    Relation(source=r[0], relation=r[1], target=r[2], episode_id=r[3])
                    for r in rel_rows
                ]

                episode_ids = list({r.episode_id for r in relations})

                return EntityGraph(
                    entity=entity,
                    relations=relations,
                    related_episodes=episode_ids,
                )
        except Exception as exc:
            logger.exception("Failed to query entity graph: %s", exc)
            return None

    async def search_by_entity(self, query: str, top_k: int = 5) -> list:
        """Search episodes by entity name match.

        Returns a list of EpisodeRecord objects. The actual import is deferred
        to avoid circular imports at module load time.
        """
        from entelechy.memory.episodic_store import EpisodeRecord

        try:
            with sqlite3.connect(self.db_path) as conn:
                entity_rows = conn.execute(
                    """
                    SELECT DISTINCT episode_id
                    FROM entities
                    WHERE name LIKE ?
                    ORDER BY confidence DESC
                    LIMIT ?
                    """,
                    (f"%{query}%", top_k * 3),
                ).fetchall()

                episode_ids = [r[0] for r in entity_rows]
                if not episode_ids:
                    return []

                placeholders = ",".join("?" for _ in episode_ids)
                rows = conn.execute(
                    f"""
                    SELECT id, query, response, trace_json, success, created_at
                    FROM episodes
                    WHERE id IN ({placeholders})
                    """,
                    episode_ids,
                ).fetchall()

                results: list[EpisodeRecord] = []
                for row in rows:
                    results.append(
                        EpisodeRecord(
                            id=row[0],
                            query=row[1],
                            response=row[2],
                            trace=json.loads(row[3]) if row[3] else [],
                            success=bool(row[4]),
                            timestamp=row[5],
                            score=1.0,
                        )
                    )
                return results[:top_k]
        except Exception as exc:
            logger.exception("Failed to search by entity: %s", exc)
            return []

    async def get_episode_ids_for_entity(self, entity_name: str, top_k: int = 5) -> list[int]:
        """Return episode IDs linked to an entity."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT DISTINCT episode_id
                    FROM entities
                    WHERE name = ?
                    LIMIT ?
                    """,
                    (entity_name, top_k),
                ).fetchall()
                return [r[0] for r in rows]
        except Exception as exc:
            logger.exception("Failed to get episode ids for entity: %s", exc)
            return []
