"""Memory forgetting and decay mechanism.

Prevents unbounded memory growth by implementing:
- Time-based decay scoring (exponential)
- Importance-weighted retention
- Periodic compaction (compress old low-importance memories)
- Explicit forget API for privacy/data retention compliance
- Configurable retention policies
"""
from __future__ import annotations

import json
import logging
import math
import os
import time
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


class RetentionPolicy(Enum):
    """Memory retention policy."""
    FOREVER = "forever"           # Never delete
    TIME_BASED = "time_based"     # Decay by age only
    IMPORTANCE_BASED = "importance"  # Decay by importance score
    HYBRID = "hybrid"            # Age × Importance (default)


@dataclass
class DecayConfig:
    """Configuration for memory decay behavior."""
    policy: RetentionPolicy = RetentionPolicy.HYBRID
    half_life_hours: float = 168.0         # 1 week: score halves every week
    minimum_score: float = 0.05            # Below this = eligible for deletion
    compaction_threshold: float = 0.15     # Compact memories below this score
    max_memories: int = 10000              # Hard cap on total memories
    compaction_batch_size: int = 100       # Memories to process per compaction
    importance_boost: float = 0.3          # Boost for high-importance memories
    access_refresh: float = 0.1            # Score boost on access


@dataclass
class MemoryEntry:
    """A memory entry with decay metadata."""
    id: str
    content: str
    category: str = "general"
    importance: float = 0.5          # 0.0-1.0 initial importance
    score: float = 1.0               # Current decay score
    created_at: float = 0.0
    last_accessed: float = 0.0
    access_count: int = 0
    metadata: dict[str, Any] = field(default_factory=dict)
    compacted: bool = False          # Whether this is a compaction summary

    def __post_init__(self) -> None:
        now = time.time()
        if not self.created_at:
            self.created_at = now
        if not self.last_accessed:
            self.last_accessed = now


class MemoryDecayManager:
    """Manages memory forgetting, decay, and compaction.

    Usage:
        decay_mgr = MemoryDecayManager(DecayConfig(half_life_hours=72))
        decay_mgr.add(MemoryEntry(id="m1", content="User likes Python", importance=0.8))

        # Periodically (e.g. on session end):
        decay_mgr.recompute_scores()
        compacted = decay_mgr.compact()
        deleted = decay_mgr.purge_below_threshold()
    """

    def __init__(
        self,
        config: DecayConfig | None = None,
        persist_path: str | None = None,
    ) -> None:
        self.config = config or DecayConfig()
        self._memories: dict[str, MemoryEntry] = {}
        self._persist_path = persist_path
        self._last_compaction: float = 0.0
        self._total_compacted: int = 0
        self._total_purged: int = 0

        if persist_path and os.path.exists(persist_path):
            self._load(persist_path)

    def add(self, entry: MemoryEntry) -> None:
        """Add a memory entry."""
        self._memories[entry.id] = entry

    def get(self, entry_id: str) -> MemoryEntry | None:
        """Get a memory entry and refresh its score on access."""
        entry = self._memories.get(entry_id)
        if entry is not None:
            entry.access_count += 1
            entry.last_accessed = time.time()
            # Refresh score on access
            entry.score = min(1.0, entry.score + self.config.access_refresh)
        return entry

    def forget(self, entry_id: str) -> bool:
        """Explicitly forget (delete) a memory entry. Returns True if existed."""
        return self._memories.pop(entry_id, None) is not None

    def forget_by_category(self, category: str) -> int:
        """Forget all memories in a category. Returns count deleted."""
        to_remove = [mid for mid, m in self._memories.items() if m.category == category]
        for mid in to_remove:
            del self._memories[mid]
        return len(to_remove)

    def forget_before(self, timestamp: float) -> int:
        """Forget all memories created before a timestamp. Returns count."""
        to_remove = [mid for mid, m in self._memories.items() if m.created_at < timestamp]
        for mid in to_remove:
            del self._memories[mid]
        return len(to_remove)

    def compute_score(self, entry: MemoryEntry) -> float:
        """Compute decay score for a memory entry.

        Formula depends on policy:
        - TIME_BASED: exp(-ln(2) * age_hours / half_life)
        - IMPORTANCE: importance * boost
        - HYBRID: importance * exp(-ln(2) * age_hours / half_life) * access_factor
        """
        now = time.time()
        age_hours = (now - entry.created_at) / 3600.0
        decay_factor = math.exp(-math.log(2) * age_hours / self.config.half_life_hours)

        if self.config.policy == RetentionPolicy.TIME_BASED:
            return decay_factor

        if self.config.policy == RetentionPolicy.IMPORTANCE_BASED:
            return min(1.0, entry.importance + self.config.importance_boost * entry.access_count / 10)

        # HYBRID: importance × decay × access_factor
        access_factor = 1.0 + min(entry.access_count, 10) * 0.05
        importance_weight = entry.importance * self.config.importance_boost + (1 - self.config.importance_boost)
        return min(1.0, importance_weight * decay_factor * access_factor)

    def recompute_scores(self) -> int:
        """Recompute decay scores for all memories. Returns count updated."""
        count = 0
        for entry in self._memories.values():
            old_score = entry.score
            entry.score = self.compute_score(entry)
            if abs(entry.score - old_score) > 0.001:
                count += 1
        return count

    def compact(self) -> list[MemoryEntry]:
        """Compact low-scoring memories into summary entries.

        Groups low-scoring memories by category, creates a summary entry,
        and marks originals as compacted.
        """
        if len(self._memories) < self.config.compaction_batch_size:
            return []

        # Find memories below compaction threshold
        eligible = [
            (mid, m) for mid, m in self._memories.items()
            if m.score < self.config.compaction_threshold and not m.compacted
        ]

        if not eligible:
            return []

        # Group by category
        by_category: dict[str, list[tuple[str, MemoryEntry]]] = {}
        for mid, m in eligible[:self.config.compaction_batch_size]:
            by_category.setdefault(m.category, []).append((mid, m))

        compacted = []
        for category, items in by_category.items():
            # Create summary entry
            content_parts = [f"[{m.id}] {m.content[:100]}" for _, m in items[:20]]
            summary = MemoryEntry(
                id=f"compact_{category}_{int(time.time())}",
                content=f"[Compacted {len(items)} memories in '{category}']\n"
                        + "\n".join(content_parts),
                category=category,
                importance=max(m.importance for _, m in items) * 0.8,
                score=self.config.compaction_threshold,
                compacted=True,
            )

            # Mark originals
            for mid, m in items:
                m.compacted = True

            self._memories[summary.id] = summary
            compacted.append(summary)
            self._total_compacted += 1

        self._last_compaction = time.time()
        return compacted

    def purge_below_threshold(self) -> int:
        """Delete memories below minimum score. Returns count purged."""
        to_purge = [
            mid for mid, m in self._memories.items()
            if m.score < self.config.minimum_score and m.compacted
        ]
        for mid in to_purge:
            del self._memories[mid]
        self._total_purged += len(to_purge)
        return len(to_purge)

    def enforce_max_memories(self) -> int:
        """Enforce hard cap on total memories by removing lowest-scored."""
        if len(self._memories) <= self.config.max_memories:
            return 0

        excess = len(self._memories) - self.config.max_memories
        # Sort by score ascending
        sorted_entries = sorted(self._memories.items(), key=lambda x: x[1].score)
        to_remove = [mid for mid, _ in sorted_entries[:excess]]
        for mid in to_remove:
            del self._memories[mid]
        return len(to_remove)

    def get_stats(self) -> dict[str, Any]:
        """Get memory decay statistics."""
        scores = [m.score for m in self._memories.values()]
        categories = set(m.category for m in self._memories.values())
        return {
            "total_memories": len(self._memories),
            "avg_score": sum(scores) / len(scores) if scores else 0,
            "min_score": min(scores) if scores else 0,
            "max_score": max(scores) if scores else 0,
            "categories": len(categories),
            "compacted_count": sum(1 for m in self._memories.values() if m.compacted),
            "total_compacted_ever": self._total_compacted,
            "total_purged_ever": self._total_purged,
            "last_compaction": self._last_compaction,
            "policy": self.config.policy.value,
            "half_life_hours": self.config.half_life_hours,
        }

    def search(self, query: str, limit: int = 10, min_score: float = 0.0) -> list[MemoryEntry]:
        """Simple keyword search with score filter."""
        query_lower = query.lower()
        results = [
            m for m in self._memories.values()
            if query_lower in m.content.lower() and m.score >= min_score
        ]
        results.sort(key=lambda m: m.score, reverse=True)
        return results[:limit]

    def _load(self, path: str) -> None:
        """Load memories from JSONL file."""
        try:
            with open(path, "r", encoding="utf-8") as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    entry = MemoryEntry(
                        id=data["id"],
                        content=data["content"],
                        category=data.get("category", "general"),
                        importance=data.get("importance", 0.5),
                        score=data.get("score", 1.0),
                        created_at=data.get("created_at", 0),
                        last_accessed=data.get("last_accessed", 0),
                        access_count=data.get("access_count", 0),
                        compacted=data.get("compacted", False),
                    )
                    self._memories[entry.id] = entry
            logger.info("Loaded %d memories from %s", len(self._memories), path)
        except (OSError, json.JSONDecodeError) as exc:
            logger.warning("Failed to load memories: %s", exc)

    def persist(self, path: str | None = None) -> None:
        """Persist memories to JSONL file."""
        path = path or self._persist_path
        if not path:
            return
        try:
            with open(path, "w", encoding="utf-8") as f:
                for entry in self._memories.values():
                    data = {
                        "id": entry.id,
                        "content": entry.content,
                        "category": entry.category,
                        "importance": entry.importance,
                        "score": entry.score,
                        "created_at": entry.created_at,
                        "last_accessed": entry.last_accessed,
                        "access_count": entry.access_count,
                        "compacted": entry.compacted,
                    }
                    f.write(json.dumps(data, ensure_ascii=False) + "\n")
        except OSError as exc:
            logger.warning("Failed to persist memories: %s", exc)
