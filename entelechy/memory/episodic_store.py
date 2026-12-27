"""Episodic memory: SQLite-based long-term memory with FTS5 full-text search
and optional semantic (vector) search via LLM embeddings."""
from __future__ import annotations

import json
import logging
import math
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


def _fts_query(text: str) -> str:
    """Turn a natural-language/file-name query into a safe FTS5 expression."""
    tokens = re.findall(r"[A-Za-z0-9_]+|[\u4e00-\u9fff]+", str(text or ""))
    quoted = ['"' + token.replace('"', '""') + '"' for token in tokens[:24]]
    return " OR ".join(quoted)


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

    def __init__(self, db_path: str, embedding_provider=None) -> None:
        self.db_path = db_path
        self.graph_memory = None
        self._embedding_provider = embedding_provider
        self._embedding_index = None
        self._init_db()

    def set_embedding_provider(self, provider) -> None:
        """Set an embedding provider for semantic search enhancement."""
        from entelechy.memory.embedding import EmbeddingIndex
        self._embedding_provider = provider
        self._embedding_index = EmbeddingIndex(self.db_path, provider)

    def _init_db(self) -> None:
        try:
            # SQLite creates the file but not its parent directory.  Create it
            # here so custom per-project and per-test paths are reliable.
            db_path = Path(self.db_path).expanduser()
            if str(db_path) != ":memory:":
                db_path.parent.mkdir(parents=True, exist_ok=True)
                self.db_path = str(db_path)
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS episodes (
                        id INTEGER PRIMARY KEY AUTOINCREMENT,
                        query TEXT NOT NULL,
                        response TEXT NOT NULL,
                        trace_json TEXT NOT NULL,
                        success INTEGER NOT NULL DEFAULT 1,
                        created_at TEXT NOT NULL,
                        project TEXT NOT NULL DEFAULT 'default',
                        tags TEXT NOT NULL DEFAULT ''
                    )
                    """
                )
                # Lightweight migration for the Memory Center. Existing
                # databases gain an archive flag without losing episodes.
                columns = {row[1] for row in conn.execute("PRAGMA table_info(episodes)")}
                if "archived" not in columns:
                    conn.execute("ALTER TABLE episodes ADD COLUMN archived INTEGER NOT NULL DEFAULT 0")
                if "project" not in columns:
                    conn.execute("ALTER TABLE episodes ADD COLUMN project TEXT NOT NULL DEFAULT 'default'")
                if "tags" not in columns:
                    conn.execute("ALTER TABLE episodes ADD COLUMN tags TEXT NOT NULL DEFAULT ''")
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
        project: str = "default",
        tags: list[str] | None = None,
    ) -> int:
        """Add a new episode and return its id."""
        trace_json = json.dumps(trace, ensure_ascii=False)
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            with sqlite3.connect(self.db_path) as conn:
                cursor = conn.execute(
                    """
                    INSERT INTO episodes (query, response, trace_json, success, created_at, project, tags)
                    VALUES (?, ?, ?, ?, ?, ?, ?)
                    """,
                    (query, response, trace_json, 1 if success else 0, created_at, project or "default", ",".join(tags or [])),
                )
                conn.commit()
                episode_id = cursor.lastrowid
                # Auto-generate embedding for semantic search
                if self._embedding_index is not None:
                    try:
                        combined_text = f"{query}\n{response}"
                        await self._embedding_index.add_embedding(episode_id, combined_text)
                    except Exception as emb_exc:
                        logger.debug("Embedding generation failed for episode %d: %s", episode_id, emb_exc)
                return episode_id
        except Exception as exc:
            logger.exception("Failed to add episode: %s", exc)
            return -1

    async def search(
        self, query: str, top_k: int = 5, project: str | None = None
    ) -> list[EpisodeRecord]:
        """Search episodes using FTS5 with BM25 ranking and time decay.

        If an embedding index is available, also performs semantic search
        and merges results using reciprocal rank fusion (RRF).
        """
        ftf_results = self._fts_search(query, top_k * 2, project=project)

        # If embedding index is available, do hybrid search
        if self._embedding_index is not None:
            try:
                emb_results = await self._embedding_index.search(query, top_k=top_k * 2, min_similarity=0.2)
                if project and emb_results:
                    allowed = self._episode_ids_for_project(
                        [ep_id for ep_id, _ in emb_results], project
                    )
                    emb_results = [
                        (ep_id, score) for ep_id, score in emb_results if ep_id in allowed
                    ]
                if emb_results:
                    # Reciprocal Rank Fusion: merge FTS and embedding results
                    return self._reciprocal_rank_fusion(ftf_results, emb_results, top_k)
            except Exception as exc:
                logger.debug("Embedding search failed, falling back to FTS: %s", exc)

        return ftf_results[:top_k]

    def _episode_ids_for_project(self, ids: list[int], project: str) -> set[int]:
        if not ids:
            return set()
        placeholders = ",".join("?" for _ in ids)
        try:
            with sqlite3.connect(self.db_path) as conn:
                rows = conn.execute(
                    f"SELECT id FROM episodes WHERE project = ? AND id IN ({placeholders})",
                    (project, *ids),
                ).fetchall()
            return {int(row[0]) for row in rows}
        except sqlite3.Error:
            return set()

    def _fts_search(
        self, query: str, top_k: int, project: str | None = None
    ) -> list[EpisodeRecord]:
        fts_query = _fts_query(query)
        if not fts_query:
            return []
        try:
            with sqlite3.connect(self.db_path) as conn:
                # BM25 with default k=1.2 and b=0.75 (SQLite FTS5 defaults)
                sql = """
                    SELECT
                        e.id, e.query, e.response, e.trace_json, e.success, e.created_at,
                        bm25(episodes_fts) AS bm25_score
                    FROM episodes_fts
                    JOIN episodes e ON episodes_fts.rowid = e.id
                    WHERE episodes_fts MATCH ?
                """
                params: list[Any] = [fts_query]
                if project:
                    sql += " AND e.project = ?"
                    params.append(project)
                sql += " ORDER BY bm25_score ASC LIMIT ?"
                params.append(top_k)
                rows = conn.execute(sql, params).fetchall()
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

    async def get_reflections(
        self, query: str, top_k: int = 3, project: str | None = None
    ) -> list[ReflectionRecord]:
        """Search reflections by failure_point, root_cause, or strategy keywords."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                pattern = f"%{query}%"
                sql = """
                    SELECT r.id, r.episode_id, r.failure_point, r.root_cause,
                           r.strategy, r.linked_skill, r.created_at
                    FROM reflections r
                    JOIN episodes e ON e.id = r.episode_id
                    WHERE (r.failure_point LIKE ? OR r.root_cause LIKE ? OR r.strategy LIKE ?)
                """
                params: list[Any] = [pattern, pattern, pattern]
                if project:
                    sql += " AND e.project = ?"
                    params.append(project)
                sql += " ORDER BY r.created_at DESC LIMIT ?"
                params.append(top_k)
                rows = conn.execute(sql, params).fetchall()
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

    # ------------------------------------------------------------------
    # Semantic (vector) search — lightweight embedding via LLM adapter
    # ------------------------------------------------------------------

    def _init_vector_table(self) -> None:
        """Create the vector storage table if it doesn't exist."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS episode_vectors (
                        episode_id INTEGER PRIMARY KEY,
                        embedding_json TEXT NOT NULL,
                        model_name TEXT,
                        created_at TEXT NOT NULL,
                        FOREIGN KEY (episode_id) REFERENCES episodes(id)
                    )
                    """
                )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to initialize vector table: %s", exc)

    async def _generate_embedding(self, text: str, llm_adapter=None) -> list[float] | None:
        """Generate an embedding vector for text.

        Uses the OpenAI embeddings API if an adapter is provided,
        otherwise falls back to a simple TF-IDF-like sparse vector
        derived from character n-grams.
        """
        if llm_adapter is not None:
            try:
                import httpx
                client = await llm_adapter._get_client()
                resp = await client.post(
                    "/embeddings",
                    json={
                        "model": "text-embedding-3-small",
                        "input": text[:2000],  # Truncate long text
                    },
                )
                resp.raise_for_status()
                data = resp.json()
                return data["data"][0]["embedding"]
            except Exception as exc:
                logger.debug("Embedding API failed, falling back to sparse: %s", exc)

        # Fallback: simple sparse vector from character trigrams
        return self._sparse_vector(text)

    @staticmethod
    def _sparse_vector(text: str, dim: int = 256) -> list[float]:
        """Generate a deterministic sparse vector from character trigrams.

        This is NOT a proper embedding but provides basic semantic
        similarity via hash collision of n-grams. Good enough for
        deduplication and rough similarity when no embedding model is available.
        """
        import hashlib
        vec = [0.0] * dim
        text_lower = text.lower()
        for i in range(len(text_lower) - 2):
            trigram = text_lower[i:i + 3]
            idx = int(hashlib.md5(trigram.encode()).hexdigest(), 16) % dim
            vec[idx] += 1.0
        # Normalize
        magnitude = math.sqrt(sum(v * v for v in vec))
        if magnitude > 0:
            vec = [v / magnitude for v in vec]
        return vec

    async def store_embedding(self, episode_id: int, text: str, llm_adapter=None) -> None:
        """Generate and store an embedding for an episode."""
        self._init_vector_table()
        embedding = await self._generate_embedding(text, llm_adapter)
        if embedding is None:
            return
        embedding_json = json.dumps(embedding)
        created_at = datetime.now(timezone.utc).isoformat()
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO episode_vectors (episode_id, embedding_json, model_name, created_at)
                    VALUES (?, ?, ?, ?)
                    """,
                    (episode_id, embedding_json, "sparse-trigram", created_at),
                )
                conn.commit()
        except Exception as exc:
            logger.debug("Failed to store embedding: %s", exc)

    async def search_semantic(
        self,
        query: str,
        top_k: int = 5,
        llm_adapter=None,
    ) -> list[EpisodeRecord]:
        """Search episodes using vector similarity (cosine).

        Falls back to FTS5 keyword search if no vectors are stored.
        """
        self._init_vector_table()

        # Generate query embedding
        query_vec = await self._generate_embedding(query, llm_adapter)
        if query_vec is None:
            logger.warning("Could not generate query embedding, falling back to FTS5")
            return await self.search(query, top_k)

        # Load all stored vectors
        try:
            with sqlite3.connect(self.db_path) as conn:
                rows = conn.execute(
                    "SELECT episode_id, embedding_json FROM episode_vectors"
                ).fetchall()
        except Exception as exc:
            logger.exception("Failed to load vectors: %s", exc)
            return await self.search(query, top_k)

        if not rows:
            # No vectors stored yet — fall back to FTS5
            return await self.search(query, top_k)

        # Compute cosine similarity for each stored vector
        scored: list[tuple[float, int]] = []
        for ep_id, emb_json in rows:
            try:
                vec = json.loads(emb_json)
                sim = self._cosine_similarity(query_vec, vec)
                scored.append((sim, ep_id))
            except (json.JSONDecodeError, ValueError):
                continue

        scored.sort(reverse=True)
        top_ids = [ep_id for _, ep_id in scored[:top_k]]

        if not top_ids:
            return []

        # Fetch actual episode data
        try:
            with sqlite3.connect(self.db_path) as conn:
                placeholders = ",".join("?" for _ in top_ids)
                rows = conn.execute(
                    f"""
                    SELECT id, query, response, trace_json, success, created_at
                    FROM episodes WHERE id IN ({placeholders})
                    """,
                    top_ids,
                ).fetchall()
        except Exception as exc:
            logger.exception("Failed to fetch episodes by ID: %s", exc)
            return []

        results: list[EpisodeRecord] = []
        now = datetime.now(timezone.utc)
        half_life = 168.0
        for row in rows:
            ep_id, q, resp, trace_json, success_int, created_at = row
            trace = json.loads(trace_json) if trace_json else []
            try:
                created_dt = datetime.fromisoformat(created_at)
                if created_dt.tzinfo is None:
                    created_dt = created_dt.replace(tzinfo=timezone.utc)
                hours_since = (now - created_dt).total_seconds() / 3600.0
            except Exception:
                hours_since = 0.0
            decay = math.exp(-hours_since / half_life)
            # Find similarity score for this episode
            sim_score = next((s for s, eid in scored if eid == ep_id), 0.0)
            score = sim_score * decay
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

        # Sort by combined score
        results.sort(key=lambda r: r.score, reverse=True)
        return results

    @staticmethod
    def _cosine_similarity(a: list[float], b: list[float]) -> float:
        """Compute cosine similarity between two vectors."""
        if len(a) != len(b):
            # Pad shorter vector with zeros
            max_len = max(len(a), len(b))
            a = a + [0.0] * (max_len - len(a))
            b = b + [0.0] * (max_len - len(b))
        dot = sum(x * y for x, y in zip(a, b))
        mag_a = math.sqrt(sum(x * x for x in a))
        mag_b = math.sqrt(sum(x * x for x in b))
        if mag_a == 0 or mag_b == 0:
            return 0.0
        return dot / (mag_a * mag_b)

    def _reciprocal_rank_fusion(
        self,
        fts_results: list[EpisodeRecord],
        emb_results: list[tuple[int, float]],
        top_k: int,
        k: int = 60,
    ) -> list[EpisodeRecord]:
        """Merge FTS and embedding results using Reciprocal Rank Fusion.

        RRF score = sum(1 / (k + rank)) for each list the item appears in.
        """
        # Build score map: episode_id → RRF score
        rrf_scores: dict[int, float] = {}

        # FTS rankings
        for rank, ep in enumerate(fts_results):
            rrf_scores[ep.id] = rrf_scores.get(ep.id, 0) + 1.0 / (k + rank + 1)

        # Embedding rankings
        for rank, (ep_id, _sim_score) in enumerate(emb_results):
            rrf_scores[ep_id] = rrf_scores.get(ep_id, 0) + 1.0 / (k + rank + 1)

        # Sort by RRF score descending
        sorted_ids = sorted(rrf_scores, key=rrf_scores.get, reverse=True)[:top_k]

        # Build result list, fetching from FTS results first (already have full records)
        fts_map = {ep.id: ep for ep in fts_results}
        results = []
        for ep_id in sorted_ids:
            if ep_id in fts_map:
                ep = fts_map[ep_id]
                ep.score = rrf_scores[ep_id]
                results.append(ep)
            else:
                # Need to fetch from DB — episode came from embedding search only
                try:
                    with sqlite3.connect(self.db_path) as conn:
                        row = conn.execute(
                            "SELECT id, query, response, trace_json, success, created_at FROM episodes WHERE id = ?",
                            (ep_id,),
                        ).fetchone()
                        if row:
                            results.append(EpisodeRecord(
                                id=row[0], query=row[1], response=row[2],
                                trace=json.loads(row[3]) if row[3] else [],
                                success=bool(row[4]), timestamp=row[5],
                                score=rrf_scores[ep_id],
                            ))
                except Exception:
                    continue

        return results
