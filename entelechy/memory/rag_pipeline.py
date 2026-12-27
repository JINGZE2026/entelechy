"""RAG (Retrieval-Augmented Generation) pipeline.

Components:
- DocumentChunker: Split documents into chunks (recursive/text/markdown/code)
- Embedder: Generate embeddings (OpenAI/local/sentence-transformers)
- VectorStore: Store and search embeddings (FAISS/in-memory)
- RAGPipeline: End-to-end retrieve + augment
"""
from __future__ import annotations

import hashlib
import json
import logging
import os
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Document Chunker
# ---------------------------------------------------------------------------

@dataclass
class Chunk:
    """A document chunk with metadata."""
    text: str
    source: str = ""           # Source file/path
    chunk_id: str = ""         # Unique ID
    index: int = 0             # Chunk index in source
    metadata: dict = field(default_factory=dict)


class DocumentChunker:
    """Split documents into chunks using various strategies."""

    def __init__(
        self,
        chunk_size: int = 512,
        chunk_overlap: int = 50,
        min_chunk_size: int = 50,
    ) -> None:
        self.chunk_size = chunk_size
        self.chunk_overlap = chunk_overlap
        self.min_chunk_size = min_chunk_size

    def chunk_text(self, text: str, source: str = "") -> list[Chunk]:
        """Chunk plain text by character count with overlap."""
        chunks = []
        start = 0
        idx = 0
        while start < len(text):
            end = start + self.chunk_size
            chunk_text = text[start:end]
            if len(chunk_text) >= self.min_chunk_size:
                chunk_id = hashlib.md5(
                    f"{source}:{idx}:{chunk_text[:50]}".encode(), usedforsecurity=False
                ).hexdigest()[:12]
                chunks.append(Chunk(
                    text=chunk_text,
                    source=source,
                    chunk_id=chunk_id,
                    index=idx,
                ))
                idx += 1
            start += self.chunk_size - self.chunk_overlap
        return chunks

    def chunk_markdown(self, text: str, source: str = "") -> list[Chunk]:
        """Chunk markdown by headers, then by size within sections."""
        chunks = []
        # Split by headers (# ## ### etc.)
        sections = re.split(r'(?=^#{1,6}\s)', text, flags=re.MULTILINE)
        idx = 0
        for section in sections:
            section = section.strip()
            if not section:
                continue
            # If section fits in one chunk, keep it whole
            if len(section) <= self.chunk_size:
                chunk_id = hashlib.md5(
                    f"{source}:{idx}:{section[:50]}".encode(), usedforsecurity=False
                ).hexdigest()[:12]
                chunks.append(Chunk(
                    text=section,
                    source=source,
                    chunk_id=chunk_id,
                    index=idx,
                    metadata={"type": "markdown_section"},
                ))
                idx += 1
            else:
                # Sub-chunk large sections
                sub_chunks = self.chunk_text(section, source)
                for sc in sub_chunks:
                    sc.index = idx
                    sc.metadata["type"] = "markdown_sub"
                    chunks.append(sc)
                    idx += 1
        return chunks

    def chunk_code(self, text: str, source: str = "") -> list[Chunk]:
        """Chunk code by function/class boundaries."""
        chunks = []
        # Split by function/class definitions
        parts = re.split(
            r'(?=^(?:def |class |async def |function |pub fn |impl ))',
            text,
            flags=re.MULTILINE,
        )
        idx = 0
        current_chunk = ""
        for part in parts:
            part = part.strip()
            if not part:
                continue
            if len(current_chunk) + len(part) <= self.chunk_size:
                current_chunk += "\n" + part
            else:
                if current_chunk and len(current_chunk) >= self.min_chunk_size:
                    chunk_id = hashlib.md5(
                        f"{source}:{idx}:{current_chunk[:50]}".encode(), usedforsecurity=False
                    ).hexdigest()[:12]
                    chunks.append(Chunk(
                        text=current_chunk.strip(),
                        source=source,
                        chunk_id=chunk_id,
                        index=idx,
                        metadata={"type": "code"},
                    ))
                    idx += 1
                current_chunk = part
        # Last chunk
        if current_chunk and len(current_chunk) >= self.min_chunk_size:
            chunk_id = hashlib.md5(
                f"{source}:{idx}:{current_chunk[:50]}".encode(), usedforsecurity=False
            ).hexdigest()[:12]
            chunks.append(Chunk(
                text=current_chunk.strip(),
                source=source,
                chunk_id=chunk_id,
                index=idx,
                metadata={"type": "code"},
            ))
        return chunks

    def chunk_file(self, file_path: str) -> list[Chunk]:
        """Chunk a file, auto-detecting format."""
        path = Path(file_path)
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except Exception as exc:
            logger.warning("Cannot read %s: %s", file_path, exc)
            return []

        source = str(path)
        if path.suffix in (".md", ".markdown"):
            return self.chunk_markdown(text, source)
        elif path.suffix in (".py", ".js", ".ts", ".rs", ".go", ".java"):
            return self.chunk_code(text, source)
        else:
            return self.chunk_text(text, source)


# ---------------------------------------------------------------------------
# Embedder
# ---------------------------------------------------------------------------

class Embedder:
    """Generate embeddings using OpenAI-compatible API or local models."""

    def __init__(
        self,
        api_key: str | None = None,
        base_url: str = "https://api.openai.com/v1",
        model: str = "text-embedding-3-small",
        dimension: int = 1536,
    ) -> None:
        self.api_key = api_key or os.getenv("OPENAI_API_KEY", "")
        self.base_url = base_url
        self.model = model
        self.dimension = dimension

    async def embed(self, texts: list[str]) -> list[list[float]]:
        """Generate embeddings for a list of texts.

        Without an API key there is no point in waiting for a remote timeout;
        fall back immediately to deterministic local pseudo-embeddings.
        """
        if not texts:
            return []
        if not self.api_key:
            return [self._pseudo_embed(t) for t in texts]
        # Try OpenAI-compatible API
        try:
            async with httpx.AsyncClient(timeout=30.0, headers={"Accept-Encoding": "identity"}) as client:
                resp = await client.post(
                    f"{self.base_url}/embeddings",
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json={"model": self.model, "input": texts},
                )
                resp.raise_for_status()
                data = resp.json()
                return [d["embedding"] for d in data["data"]]
        except Exception as exc:
            logger.warning("Embedding API failed: %s", exc)
            # Fallback: hash-based pseudo-embeddings (for offline use)
            return [self._pseudo_embed(t) for t in texts]

    def _pseudo_embed(self, text: str) -> list[float]:
        """Generate a deterministic pseudo-embedding from text hash.

        This is NOT a real embedding — only use as fallback for
        development/testing when no embedding model is available.
        """
        h = hashlib.sha256(text.encode()).digest()
        # Expand to dimension using repeated hashing
        result = []
        for i in range(self.dimension):
            byte_idx = i % len(h)
            result.append((h[byte_idx] / 255.0 - 0.5) * 2)
        return result


# ---------------------------------------------------------------------------
# Vector Store
# ---------------------------------------------------------------------------

class VectorStore:
    """In-memory vector store with cosine similarity search.

    For production, replace with FAISS or Chroma for better performance
    and persistence. This implementation provides a working foundation.
    """

    def __init__(self, dimension: int = 1536) -> None:
        self.dimension = dimension
        self._vectors: dict[str, list[float]] = {}     # chunk_id -> vector
        self._texts: dict[str, str] = {}                # chunk_id -> text
        self._metadata: dict[str, dict] = {}            # chunk_id -> metadata

    def add(
        self,
        chunk_id: str,
        text: str,
        vector: list[float],
        metadata: dict | None = None,
    ) -> None:
        """Add a vector to the store."""
        self._vectors[chunk_id] = vector
        self._texts[chunk_id] = text
        self._metadata[chunk_id] = metadata or {}

    def add_batch(
        self,
        chunk_ids: list[str],
        texts: list[str],
        vectors: list[list[float]],
        metadatas: list[dict] | None = None,
    ) -> None:
        """Add multiple vectors."""
        metadatas = metadatas or [{}] * len(chunk_ids)
        for cid, txt, vec, meta in zip(chunk_ids, texts, vectors, metadatas):
            self.add(cid, txt, vec, meta)

    def search(
        self,
        query_vector: list[float],
        top_k: int = 5,
        min_score: float = 0.0,
    ) -> list[tuple[str, str, float, dict]]:
        """Search for similar vectors. Returns [(chunk_id, text, score, metadata)]."""
        if not self._vectors:
            return []
        scored = []
        for cid, vec in self._vectors.items():
            score = self._cosine_similarity(query_vector, vec)
            if score >= min_score:
                scored.append((cid, self._texts[cid], score, self._metadata.get(cid, {})))
        scored.sort(key=lambda x: x[2], reverse=True)
        return scored[:top_k]

    @staticmethod
    def _cosine_similarity(a: list[float], b: list[float]) -> float:
        """Compute cosine similarity between two vectors."""
        dot = sum(x * y for x, y in zip(a, b))
        norm_a = sum(x * x for x in a) ** 0.5
        norm_b = sum(x * x for x in b) ** 0.5
        if norm_a == 0 or norm_b == 0:
            return 0.0
        return dot / (norm_a * norm_b)

    @property
    def size(self) -> int:
        return len(self._vectors)

    def save(self, path: str) -> None:
        """Persist store to disk."""
        data = {
            "dimension": self.dimension,
            "entries": [
                {
                    "id": cid,
                    "text": self._texts[cid],
                    "vector": self._vectors[cid],
                    "metadata": self._metadata.get(cid, {}),
                }
                for cid in self._vectors
            ],
        }
        Path(path).write_text(
            json.dumps(data, ensure_ascii=False),
            encoding="utf-8",
        )

    def load(self, path: str) -> None:
        """Load store from disk."""
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            self.dimension = data.get("dimension", self.dimension)
            for entry in data.get("entries", []):
                self.add(
                    entry["id"],
                    entry["text"],
                    entry["vector"],
                    entry.get("metadata", {}),
                )
        except Exception as exc:
            logger.warning("Failed to load vector store: %s", exc)


# ---------------------------------------------------------------------------
# RAG Pipeline
# ---------------------------------------------------------------------------

class RAGPipeline:
    """End-to-end RAG pipeline: ingest -> index -> retrieve -> augment.

    Usage:
        rag = RAGPipeline(embedder=Embedder(api_key="..."))
        await rag.ingest_file("docs/guide.md")
        await rag.ingest_directory("docs/")
        context = await rag.retrieve("How to configure the agent?")
        # context = "Retrieved chunk 1...\nRetrieved chunk 2..."
    """

    def __init__(
        self,
        embedder: Embedder | None = None,
        chunker: DocumentChunker | None = None,
        store: VectorStore | None = None,
    ) -> None:
        self.embedder = embedder or Embedder()
        self.chunker = chunker or DocumentChunker()
        self.store = store or VectorStore(dimension=self.embedder.dimension)

    async def ingest_text(
        self,
        text: str,
        source: str = "inline",
        chunk_method: str = "text",
    ) -> int:
        """Ingest text into the RAG pipeline. Returns number of chunks added."""
        if chunk_method == "markdown":
            chunks = self.chunker.chunk_markdown(text, source)
        elif chunk_method == "code":
            chunks = self.chunker.chunk_code(text, source)
        else:
            chunks = self.chunker.chunk_text(text, source)

        if not chunks:
            return 0

        # Generate embeddings
        texts = [c.text for c in chunks]
        vectors = await self.embedder.embed(texts)

        # Add to store
        for chunk, vector in zip(chunks, vectors):
            self.store.add(
                chunk_id=chunk.chunk_id,
                text=chunk.text,
                vector=vector,
                metadata={
                    "source": chunk.source,
                    "index": chunk.index,
                    **chunk.metadata,
                },
            )
        logger.info("Ingested %d chunks from %s", len(chunks), source)
        return len(chunks)

    async def ingest_file(self, file_path: str) -> int:
        """Ingest a file. Returns number of chunks added."""
        chunks = self.chunker.chunk_file(file_path)
        if not chunks:
            return 0
        texts = [c.text for c in chunks]
        vectors = await self.embedder.embed(texts)
        for chunk, vector in zip(chunks, vectors):
            self.store.add(
                chunk_id=chunk.chunk_id,
                text=chunk.text,
                vector=vector,
                metadata={
                    "source": chunk.source,
                    "index": chunk.index,
                    **chunk.metadata,
                },
            )
        logger.info("Ingested %d chunks from %s", len(chunks), file_path)
        return len(chunks)

    async def ingest_directory(
        self,
        dir_path: str,
        extensions: list[str] | None = None,
    ) -> int:
        """Ingest all files in a directory. Returns total chunks added."""
        extensions = extensions or [".md", ".txt", ".py", ".js", ".ts"]
        total = 0
        root = Path(dir_path)
        for ext in extensions:
            for f in root.rglob(f"*{ext}"):
                total += await self.ingest_file(str(f))
        return total

    async def retrieve(
        self,
        query: str,
        top_k: int = 5,
        min_score: float = 0.3,
    ) -> str:
        """Retrieve relevant context for a query.

        Returns formatted text ready to inject into LLM context.
        """
        query_vectors = await self.embedder.embed([query])
        if not query_vectors:
            return ""
        results = self.store.search(query_vectors[0], top_k=top_k, min_score=min_score)
        if not results:
            return ""
        parts = []
        for i, (cid, text, score, meta) in enumerate(results, 1):
            source = meta.get("source", "unknown")
            parts.append(f"[{i}] (score: {score:.2f}, source: {source})\n{text}")
        return "\n\n---\n\n".join(parts)

    async def retrieve_raw(
        self,
        query: str,
        top_k: int = 5,
        min_score: float = 0.3,
    ) -> list[tuple[str, str, float, dict]]:
        """Retrieve raw results (chunk_id, text, score, metadata)."""
        query_vectors = await self.embedder.embed([query])
        if not query_vectors:
            return []
        return self.store.search(query_vectors[0], top_k=top_k, min_score=min_score)

    @property
    def chunk_count(self) -> int:
        return self.store.size

    def save_index(self, path: str) -> None:
        """Save the vector index to disk."""
        self.store.save(path)

    def load_index(self, path: str) -> None:
        """Load a vector index from disk."""
        self.store.load(path)
