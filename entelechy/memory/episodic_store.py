"""Episodic memory: SQLite-based long-term memory with FTS5 full-text search."""
from __future__ import annotations

import json
import logging
import math
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


@dataclass
class EpisodeRecord:
    id: int
    query: str
    response: str
    trace: list[dict]
    success: bool
    timestamp: str
    score: float  # Relevance score from FTS5 combined with time decay


@dataclass
class ReflectionRecord:
    id: int
    episode_id: int
    failure_point: str
    root_cause: str
    strategy: str
    linked_skill: str | None
    timestamp: str


class EpisodicStore:
    """SQLite-based episodic memory with FTS5 full-text search."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self.graph_memory = None
        self._init_db()

    def _init_db(self) -> None:
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS episodes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        query TEXT NOT NULL,
                        response TEXT NOT NULL,
                        trace_json TEXT NOT NULL,
                        success INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS reflections (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        episode_id INTEGER NOT NULL,
                        failure_point TEXT NOT NULL,
                        root_cause TEXT NOT NULL,
                        strategy TEXT NOT NULL,
                        linked_skill TEXT,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (episode_id) REFERENCES episodes(id)
                    )
                    """
                )
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS user_profile (
                        key TEXT PRIMARY KEY,
                        value_json TEXT NOT NULL
                    )
                    """
                )
                # FTS5 external content table
                conn.execute(
                    """
                    CREATE VIRTUAL TABLE IF NOT EXISTS episodes_fts USING fts5(
                        query, response,
                        content='episodes',
                        content_rowid='id'
                    )
                    """
                )
                # Triggers to keep FTS index in sync
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS episodes_ai AFTER INSERT ON episodes BEGIN
                        INSERT INTO episodes_fts(rowid, query, response)
                        VALUES (new.id, new.query, new.response);
                    END
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS episodes_ad AFTER DELETE ON episodes BEGIN
                        INSERT INTO episodes_fts(episodes_fts, rowid, query, response)
                        VALUES ('delete', old.id, old.query, old.response);
                    END
                    """
                )
                conn.execute(
                    """
                    CREATE TRIGGER IF NOT EXISTS episodes_au AFTER UPDATE ON episodes BEGIN
                        INSERT INTO episodes_fts(episodes_fts, rowid, query, response)
                        VALUES ('delete', old.id, old.query, old.response);
                        INSERT INTO episodes_fts(rowid, query, response)
                        VALUES (new.id, new.query, new.response);
                    END
                    """
                )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to initialize episodic database: %s", exc)
            raise

    async def add_episode(
        self,
        query: str,
        response: str,
        trace: list[dict],
        success: bool = True,
    ) -> int:
        """Add a new episode and return its id."""
        trace_json = json.dumps(trace, ensure_ascii=False)
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO episodes (query, response, trace_json, success, created_at)
                    VALUES (?, ?, ?, ?, ?)
                    """,
                    (query, response, trace_json, 1 if success else 0, created_at),
                )
                conn.commit()
                return cursor.lastrowid
        except Exception as exc:
            logger.exception("Failed to add episode: %s", exc)
            return -1

    async def search(self, query: str, top_k: int = 5) -> list[EpisodeRecord]:
        """Search episodes using FTS5 with BM25 ranking and time decay."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                # BM25 with default k=1.2 and b=0.75 (SQLite FTS5 defaults)
                rows = conn.execute(
                    """
                    SELECT
                        e.id, e.query, e.response, e.trace_json, e.success, e.created_at,
                        bm25(episodes_fts) AS bm25_score
                    FROM episodes_fts
                    JOIN episodes e ON episodes_fts.rowid = e.id
                    WHERE episodes_fts MATCH ?
                    ORDER BY bm25_score ASC
                    LIMIT ?
                    """,
                    (query, top_k),
                ).fetchall()
        except Exception as exc:
            logger.exception("Failed to search episodes: %s", exc)
            return []

        results: list[EpisodeRecord] = []
        now = datetime.now(timezone.utc)
        half_life = 168.0  # 7 days
        for row in rows:
            ep_id, q, resp, trace_json, success_int, created_at, bm25_score = row
            trace = json.loads(trace_json) if trace_json else []
            # Apply time decay weight
            try:
                created_dt = datetime.fromisoformat(created_at)
                if created_dt.tzinfo is None:
                    created_dt = created_dt.replace(tzinfo=timezone.utc)
                hours_since = (now - created_dt).total_seconds() / 3600.0
            except Exception:
                hours_since = 0.0
            decay = math.exp(-hours_since / half_life)
            # bm25 returns lower values for more relevant rows; invert so higher = better
            relevance = 1.0 / (1.0 + abs(bm25_score))
            score = relevance * decay
            results.append(
                EpisodeRecord(
                    id=ep_id,
                    query=q,
                    response=resp,
                    trace=trace,
                    success=bool(success_int),
                    timestamp=created_at,
                    score=score,
                )
            )
        return results

    async def add_reflection(
        self,
        episode_id: int,
        failure_point: str,
        root_cause: str,
        strategy: str,
        linked_skill: str | None = None,
    ) -> None:
        """Add a reflection to an episode."""
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT INTO reflections
                    (episode_id, failure_point, root_cause, strategy, linked_skill, created_at)
                    VALUES (?, ?, ?, ?, ?, ?)
                    """,
                    (episode_id, failure_point, root_cause, strategy, linked_skill, created_at),
                )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to add reflection: %s", exc)

    async def get_reflections(self, query: str, top_k: int = 3) -> list[ReflectionRecord]:
        """Search reflections by failure_point, root_cause, or strategy keywords."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                pattern = f"%{query}%"
                rows = conn.execute(
                    """
                    SELECT id, episode_id, failure_point, root_cause, strategy, linked_skill, created_at
                    FROM reflections
                    WHERE failure_point LIKE ? OR root_cause LIKE ? OR strategy LIKE ?
                    ORDER BY created_at DESC
                    LIMIT ?
                    """,
                    (pattern, pattern, pattern, top_k),
                ).fetchall()
        except Exception as exc:
            logger.exception("Failed to get reflections: %s", exc)
            return []

        return [
            ReflectionRecord(
                id=r[0],
                episode_id=r[1],
                failure_point=r[2],
                root_cause=r[3],
                strategy=r[4],
                linked_skill=r[5],
                timestamp=r[6],
            )
            for r in rows
        ]

    async def get_user_profile(self) -> dict:
        """Retrieve the persisted user profile as a flat dict."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                rows = conn.execute("SELECT key, value_json FROM user_profile").fetchall()
        except Exception as exc:
            logger.exception("Failed to get user profile: %s", exc)
            return {}

        profile: dict = {}
        for key, value_json in rows:
            try:
                profile[key] = json.loads(value_json)
            except json.JSONDecodeError:
                profile[key] = value_json
        return profile

    async def update_user_profile(self, updates: dict) -> None:
        """Update user profile with new key-value pairs (upsert)."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                for key, value in updates.items():
                    value_json = json.dumps(value, ensure_ascii=False)
                    conn.execute(
                        """
                        INSERT INTO user_profile (key, value_json)
                        VALUES (?, ?)
                        ON CONFLICT(key) DO UPDATE SET value_json=excluded.value_json
                        """,
                        (key, value_json),
                    )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to update user profile: %s", exc)

    async def add_episode_with_entities(
        self,
        query: str,
        response: str,
        trace: list[dict],
        success: bool = True,
    ) -> int:
        """Add a new episode and extract entities if graph_memory is configured."""
        episode_id = await self.add_episode(query, response, trace, success)
        if episode_id > 0 and self.graph_memory is not None:
            text = f"{query} {response}"
            try:
                await self.graph_memory.extract_entities(text, episode_id)
            except Exception as exc:
                logger.exception("Entity extraction failed for episode %d: %s", episode_id, exc)
        return episode_id

    async def search_by_entity(self, entity_name: str, top_k: int = 5) -> list[EpisodeRecord]:
        """Search episodes by entity name using the attached GraphMemory."""
        if self.graph_memory is None:
            return []
        return await self.graph_memory.search_by_entity(entity_name, top_k)
