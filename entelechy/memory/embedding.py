"""Embedding provider for semantic memory search.

Supports multiple backends:
1. OpenAI-compatible embedding API (text-embedding-3-small, text-embedding-ada-002)
2. Local sentence-transformers (if installed)
3. Sparse vector fallback (no dependencies)

The embedding results are cached in a SQLite vec table for fast cosine similarity search.
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import sqlite3
from abc import ABC, abstractmethod
from typing import Any

import httpx

logger = logging.getLogger(__name__)

# Default embedding dimension
DEFAULT_DIM = 1536


class EmbeddingProvider(ABC):
    """Abstract base class for embedding providers."""

    @property
    @abstractmethod
    def dimension(self) -> int:
        """Return the dimension of embedding vectors."""
        ...

    @abstractmethod
    async def embed(self, text: str) -> list[float]:
        """Generate embedding for a single text."""
        ...

    @abstractmethod
    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for multiple texts."""
        ...


class OpenAIEmbedding(EmbeddingProvider):
    """OpenAI-compatible embedding provider.

    Works with OpenAI, Azure, and any OpenAI-compatible API
    (Kimi, DeepSeek, Qwen, GLM, etc.) that exposes /embeddings.
    """

    def __init__(
        self,
        api_key: str,
        model: str = "text-embedding-3-small",
        base_url: str = "https://api.openai.com/v1",
        dimension: int | None = None,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self._dimension = dimension or self._model_dimension(model)
        self._client: httpx.AsyncClient | None = None

    @staticmethod
    def _model_dimension(model: str) -> int:
        """Default dimensions per model."""
        dims = {
            "text-embedding-3-small": 1536,
            "text-embedding-3-large": 3072,
            "text-embedding-ada-002": 1536,
        }
        return dims.get(model, DEFAULT_DIM)

    @property
    def dimension(self) -> int:
        return self._dimension

    async def _get_client(self) -> httpx.AsyncClient:
        if self._client is None or self._client.is_closed:
            self._client = httpx.AsyncClient(
                base_url=self.base_url,
                headers={"Authorization": f"Bearer {self.api_key}"},
                timeout=30.0,
            )
        return self._client

    async def embed(self, text: str) -> list[float]:
        results = await self.embed_batch([text])
        return results[0]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if not texts:
            return []

        client = await self._get_client()
        try:
            resp = await client.post(
                "/embeddings",
                json={
                    "model": self.model,
                    "input": texts,
                    "encoding_format": "float",
                },
            )
            resp.raise_for_status()
            data = resp.json()

            # Sort by index to ensure order matches input
            embeddings = sorted(data["data"], key=lambda d: d["index"])
            return [d["embedding"] for d in embeddings]

        except Exception as exc:
            logger.error("Embedding API call failed: %s", exc)
            # Return zero vectors as fallback
            return [[0.0] * self._dimension for _ in texts]

    async def close(self) -> None:
        if self._client and not self._client.is_closed:
            await self._client.aclose()


class SentenceTransformerEmbedding(EmbeddingProvider):
    """Local sentence-transformers embedding provider.

    Falls back gracefully if the library is not installed.
    """

    def __init__(self, model_name: str = "all-MiniLM-L6-v2") -> None:
        self.model_name = model_name
        self._model = None
        self._dimension: int | None = None

    @property
    def dimension(self) -> int:
        if self._dimension is None:
            self._load_model()
        return self._dimension or 384  # Default for all-MiniLM-L6-v2

    def _load_model(self):
        try:
            from sentence_transformers import SentenceTransformer  # type: ignore
            self._model = SentenceTransformer(self.model_name)
            self._dimension = self._model.get_sentence_embedding_dimension()
        except ImportError:
            logger.warning(
                "sentence-transformers not installed. "
                "Install with: pip install sentence-transformers"
            )
            self._dimension = 384

    async def embed(self, text: str) -> list[float]:
        results = await self.embed_batch([text])
        return results[0]

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        if self._model is None:
            self._load_model()
        if self._model is None:
            # Fallback to sparse vectors
            return [self._sparse_vector(t) for t in texts]
        try:
            embeddings = self._model.encode(texts, convert_to_numpy=True)
            return [e.tolist() for e in embeddings]
        except Exception as exc:
            logger.error("SentenceTransformer encoding failed: %s", exc)
            return [self._sparse_vector(t) for t in texts]

    @staticmethod
    def _sparse_vector(text: str, dim: int = 384) -> list[float]:
        """Simple hash-based sparse vector fallback."""
        vec = [0.0] * dim
        for word in text.lower().split():
            idx = hash(word) % dim
            vec[idx] += 1.0
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]
        return vec


class SparseVectorFallback(EmbeddingProvider):
    """Zero-dependency sparse vector fallback using term hashing."""

    def __init__(self, dim: int = DEFAULT_DIM) -> None:
        self._dim = dim

    @property
    def dimension(self) -> int:
        return self._dim

    async def embed(self, text: str) -> list[float]:
        return self._sparse_vector(text)

    async def embed_batch(self, texts: list[str]) -> list[list[float]]:
        return [self._sparse_vector(t) for t in texts]

    def _sparse_vector(self, text: str) -> list[float]:
        """Hash-based sparse vector with TF-IDF-like weighting."""
        vec = [0.0] * self._dim
        words = text.lower().split()
        for word in words:
            digest = hashlib.blake2b(word.encode("utf-8"), digest_size=8).digest()
            idx = int.from_bytes(digest, "big") % self._dim
            vec[idx] += 1.0
        # Normalize
        norm = math.sqrt(sum(v * v for v in vec))
        if norm > 0:
            vec = [v / norm for v in vec]
        return vec


def create_embedding_provider(
    provider: str = "sparse",
    api_key: str | None = None,
    model: str | None = None,
    base_url: str | None = None,
    local_model: str = "all-MiniLM-L6-v2",
) -> EmbeddingProvider:
    """Factory function to create an embedding provider.

    Args:
        provider: One of "openai", "local", "sparse".
        api_key: API key for OpenAI-compatible providers.
        model: Embedding model name.
        base_url: Custom API base URL.
        local_model: sentence-transformers model name.

    Returns:
        An EmbeddingProvider instance.
    """
    if provider == "openai":
        if not api_key:
            logger.warning("No API key provided for OpenAI embeddings, falling back to sparse")
            return SparseVectorFallback()
        return OpenAIEmbedding(
            api_key=api_key,
            model=model or "text-embedding-3-small",
            base_url=base_url or "https://api.openai.com/v1",
        )
    elif provider == "local":
        return SentenceTransformerEmbedding(model_name=local_model)
    else:
        return SparseVectorFallback()


def cosine_similarity(a: list[float], b: list[float]) -> float:
    """Compute cosine similarity between two vectors."""
    dot = sum(x * y for x, y in zip(a, b))
    norm_a = math.sqrt(sum(x * x for x in a))
    norm_b = math.sqrt(sum(x * x for x in b))
    if norm_a == 0 or norm_b == 0:
        return 0.0
    return dot / (norm_a * norm_b)


class EmbeddingIndex:
    """SQLite-based vector index for episode embeddings.

    Stores episode_id → embedding pairs and supports top-k
    similarity search using cosine distance.
    """

    def __init__(self, db_path: str, provider: EmbeddingProvider) -> None:
        self.db_path = db_path
        self.provider = provider
        self._init_table()

    def _init_table(self) -> None:
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute("""
                    CREATE TABLE IF NOT EXISTS episode_embeddings (
                        episode_id INTEGER PRIMARY KEY,
                        embedding_json TEXT NOT NULL,
                        created_at TEXT NOT NULL
                    )
                """)
                conn.execute("""
                    CREATE INDEX IF NOT EXISTS idx_ep_emb_created
                    ON episode_embeddings(created_at)
                """)
                conn.commit()
        except Exception as exc:
            logger.error("Failed to init embedding table: %s", exc)

    async def add_embedding(self, episode_id: int, text: str) -> None:
        """Generate and store embedding for an episode."""
        from datetime import datetime, timezone
        vec = await self.provider.embed(text)
        vec_json = json.dumps(vec)
        created_at = datetime.now(timezone.utc).isoformat()

        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    INSERT OR REPLACE INTO episode_embeddings (episode_id, embedding_json, created_at)
                    VALUES (?, ?, ?)
                    """,
                    (episode_id, vec_json, created_at),
                )
                conn.commit()
        except Exception as exc:
            logger.error("Failed to store embedding for episode %d: %s", episode_id, exc)

    async def search(
        self,
        query: str,
        top_k: int = 5,
        min_similarity: float = 0.3,
    ) -> list[tuple[int, float]]:
        """Search for similar episodes by embedding.

        Returns:
            List of (episode_id, similarity_score) tuples, sorted by score desc.
        """
        query_vec = await self.provider.embed(query)

        try:
            with sqlite3.connect(self.db_path) as conn:
                rows = conn.execute(
                    "SELECT episode_id, embedding_json FROM episode_embeddings"
                ).fetchall()
        except Exception as exc:
            logger.error("Failed to query embeddings: %s", exc)
            return []

        scored = []
        for ep_id, vec_json in rows:
            try:
                vec = json.loads(vec_json)
                sim = cosine_similarity(query_vec, vec)
                if sim >= min_similarity:
                    scored.append((ep_id, sim))
            except (json.JSONDecodeError, ValueError):
                continue

        scored.sort(key=lambda x: x[1], reverse=True)
        return scored[:top_k]

    async def rebuild_index(self, episodes: list[tuple[int, str]]) -> int:
        """Rebuild the embedding index from scratch.

        Args:
            episodes: List of (episode_id, text) tuples.

        Returns:
            Number of embeddings indexed.
        """
        # Clear existing
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute("DELETE FROM episode_embeddings")
                conn.commit()
        except Exception as exc:
            logger.error("Failed to clear embeddings: %s", exc)

        # Batch embed
        if not episodes:
            return 0

        ids, texts = zip(*episodes)
        embeddings = await self.provider.embed_batch(list(texts))

        from datetime import datetime, timezone
        created_at = datetime.now(timezone.utc).isoformat()

        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.executemany(
                    """
                    INSERT OR REPLACE INTO episode_embeddings (episode_id, embedding_json, created_at)
                    VALUES (?, ?, ?)
                    """,
                    [
                        (ep_id, json.dumps(vec), created_at)
                        for ep_id, vec in zip(ids, embeddings)
                    ],
                )
                conn.commit()
        except Exception as exc:
            logger.error("Failed to batch insert embeddings: %s", exc)
            return 0

        return len(episodes)
