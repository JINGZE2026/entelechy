"""Meta-cognitive memory: L5 — uncertainty tracking and temporal reasoning."""
from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


@dataclass
class UncertaintyRecord:
    topic: str
    confidence: float
    last_updated: str
    episode_count: int
    avg_confidence: float


@dataclass
class TemporalStatus:
    fact: str
    is_valid: bool
    valid_from: str
    valid_until: str | None
    notes: str


@dataclass
class KnowledgeGap:
    topic: str
    query_count: int
    avg_confidence: float
    suggested_sources: list[str]


class MetaCognitiveMemory:
    """L5: Meta-cognitive memory — what the agent knows, doesn't know, and is uncertain about."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS uncertainty (
                        id INTEGER PRIMARY KEY,
                        topic TEXT NOT NULL,
                        confidence REAL NOT NULL,
                        answer TEXT,
                        episode_id INTEGER,
                        created_at TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS temporal_facts (
                        id INTEGER PRIMARY KEY,
                        fact TEXT NOT NULL,
                        valid_from TEXT NOT NULL,
                        valid_until TEXT,
                        episode_id INTEGER,
                        created_at TEXT
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS knowledge_gaps (
                        id INTEGER PRIMARY KEY,
                        topic TEXT NOT NULL,
                        query_count INTEGER DEFAULT 0,
                        avg_confidence REAL DEFAULT 0.0,
                        created_at TEXT
                    )
                    """
                )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to initialize meta-cognitive database: %s", exc)
            raise

    async def track_uncertainty(self, query: str, answer: str, confidence: float, episode_id: int) -> None:
        """Track uncertainty from an agent response."""
        topic = self._extract_topic(query)
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO uncertainty (topic, confidence, answer, episode_id, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (topic, confidence, answer, episode_id, created_at),
                )
                if confidence < 0.5:
                    self._update_knowledge_gap(conn, topic, confidence, created_at)
                else:
                    conn.execute(
                        "DELETE FROM knowledge_gaps WHERE topic = ?",
                        (topic,),
                    )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to track uncertainty: %s", exc)

    def _extract_topic(self, query: str) -> str:
        """Extract topic keywords from query."""
        words = [w for w in re.findall(r"\b\w+\b", query.lower()) if len(w) > 2]
        if not words:
            return query[:50]
        return " ".join(words[:5])

    def _update_knowledge_gap(self, conn: sqlite3.Connection, topic: str, confidence: float, created_at: str) -> None:
        """Update or create knowledge gap record."""
        row = conn.execute(
            "SELECT query_count, avg_confidence FROM knowledge_gaps WHERE topic = ?",
            (topic,),
        ).fetchone()
        if row:
            query_count, avg_conf = row
            new_count = query_count + 1
            new_avg = (avg_conf * query_count + confidence) / new_count
            conn.execute(
                "UPDATE knowledge_gaps SET query_count = ?, avg_confidence = ?, created_at = ? WHERE topic = ?",
                (new_count, new_avg, created_at, topic),
            )
        else:
            conn.execute(
                "INSERT INTO knowledge_gaps (topic, query_count, avg_confidence, created_at) VALUES (?, ?, ?, ?)",
                (topic, 1, confidence, created_at),
            )

    async def get_uncertainty(self, topic: str) -> UncertaintyRecord | None:
        """Get uncertainty record for a topic."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT confidence, created_at, episode_id
                    FROM uncertainty
                    WHERE topic = ?
                    ORDER BY created_at DESC
                    """,
                    (topic,),
                ).fetchall()
                if not rows:
                    return None
                confidences = [r[0] for r in rows]
                avg_conf = sum(confidences) / len(confidences)
                return UncertaintyRecord(
                    topic=topic,
                    confidence=confidences[0],
                    last_updated=rows[0][1],
                    episode_count=len(rows),
                    avg_confidence=avg_conf,
                )
        except Exception as exc:
            logger.exception("Failed to get uncertainty: %s", exc)
            return None

    async def track_temporal_fact(self, fact: str, valid_from: str, valid_until: str | None, episode_id: int) -> None:
        """Track a temporal fact with validity range."""
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO temporal_facts (fact, valid_from, valid_until, episode_id, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (fact, valid_from, valid_until, episode_id, created_at),
                )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to track temporal fact: %s", exc)

    async def check_temporal_validity(self, fact: str, at_time: str | None = None) -> TemporalStatus:
        """Check if a temporal fact is valid at a given time."""
        if at_time is None:
            at_time = datetime.now(timezone.utc).isoformat()
        try:
            with sqlite3.connect(self.db_path) as conn:
                row = conn.execute(
                    """
                    SELECT valid_from, valid_until, created_at
                    FROM temporal_facts
                    WHERE fact = ?
                    ORDER BY created_at DESC
                    LIMIT 1
                    """,
                    (fact,),
                ).fetchone()
                if not row:
                    return TemporalStatus(
                        fact=fact,
                        is_valid=False,
                        valid_from="",
                        valid_until=None,
                        notes="No temporal record found for this fact",
                    )
                valid_from, valid_until, _ = row
                is_valid = valid_from <= at_time
                if valid_until:
                    is_valid = is_valid and at_time <= valid_until
                notes = "Fact is currently valid" if is_valid else "Fact is outside validity period"
                return TemporalStatus(
                    fact=fact,
                    is_valid=is_valid,
                    valid_from=valid_from,
                    valid_until=valid_until,
                    notes=notes,
                )
        except Exception as exc:
            logger.exception("Failed to check temporal validity: %s", exc)
            return TemporalStatus(
                fact=fact,
                is_valid=False,
                valid_from="",
                valid_until=None,
                notes=f"Error checking validity: {exc}",
            )

    async def get_knowledge_gaps(self, top_k: int = 5) -> list[KnowledgeGap]:
        """Get top knowledge gaps ordered by query count (most queried = biggest gap)."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                rows = conn.execute(
                    """
                    SELECT topic, query_count, avg_confidence
                    FROM knowledge_gaps
                    ORDER BY query_count DESC, avg_confidence ASC
                    LIMIT ?
                    """,
                    (top_k,),
                ).fetchall()
                return [
                    KnowledgeGap(
                        topic=r[0],
                        query_count=r[1],
                        avg_confidence=r[2],
                        suggested_sources=[],
                    )
                    for r in rows
                ]
        except Exception as exc:
            logger.exception("Failed to get knowledge gaps: %s", exc)
            return []

    def extract_confidence(self, answer: str) -> float:
        """Extract confidence from answer text markers."""
        answer_lower = answer.lower()
        if "i am certain that" in answer_lower or "i am sure that" in answer_lower:
            return 0.9
        if "i think that" in answer_lower or "i believe that" in answer_lower:
            return 0.6
        if "i am not sure" in answer_lower or "i am uncertain" in answer_lower:
            return 0.3
        if "i don't know" in answer_lower or "i do not know" in answer_lower:
            return 0.0
        return 0.5
