"""Adversarial evolution: anti-pattern library for negative immunity."""
from __future__ import annotations

import logging
import re
import sqlite3
from dataclasses import dataclass
from datetime import datetime, timezone

logger = logging.getLogger(__name__)


@dataclass
class AntiPattern:
    id: int
    pattern: str
    correct_approach: str
    root_cause: str
    category: str
    occurrence_count: int
    last_triggered: str


@dataclass
class AntiPatternMatch:
    pattern_id: int
    pattern: str
    correct_approach: str
    confidence: float


class AntiPatternLibrary:
    """Negative immunity — learn from failures by extracting anti-patterns."""

    def __init__(self, db_path: str) -> None:
        self.db_path = db_path
        self._init_db()

    def _init_db(self) -> None:
        try:
            with sqlite3.connect(self.db_path) as conn:
                conn.execute(
                    """
                    CREATE TABLE IF NOT EXISTS anti_patterns (
                        id INTEGER PRIMARY KEY,
                        pattern TEXT NOT NULL,
                        correct_approach TEXT NOT NULL,
                        root_cause TEXT NOT NULL,
                        category TEXT NOT NULL,
                        occurrence_count INTEGER DEFAULT 1,
                        created_at TEXT,
                        last_triggered TEXT
                    )
                    """
                )
                conn.commit()
        except Exception as exc:
            logger.exception("Failed to initialize anti-pattern database: %s", exc)
            raise

    async def extract_from_reflection(self, reflection: dict) -> AntiPattern:
        """Extract anti-pattern from reflection data."""
        failure_point = reflection.get("failure_point", "")
        strategy = reflection.get("strategy", "")
        root_cause = reflection.get("root_cause", "")
        category = self._infer_category(failure_point)
        pattern = self._failure_to_pattern(failure_point)
        created_at = datetime.now(timezone.utc).isoformat()

        try:
            with sqlite3.connect(self.db_path) as conn:
                existing = conn.execute(
                    "SELECT id, occurrence_count FROM anti_patterns WHERE pattern = ?",
                    (pattern,),
                ).fetchone()

                if existing:
                    pattern_id, count = existing
                    new_count = count + 1
                    conn.execute(
                        "UPDATE anti_patterns SET occurrence_count = ?, last_triggered = ? WHERE id = ?",
                        (new_count, created_at, pattern_id),
                    )
                    conn.commit()
                    return AntiPattern(
                        id=pattern_id,
                        pattern=pattern,
                        correct_approach=strategy,
                        root_cause=root_cause,
                        category=category,
                        occurrence_count=new_count,
                        last_triggered=created_at,
                    )
                else:
                    cursor = conn.execute(
                        """
                        INSERT INTO anti_patterns
                        (pattern, correct_approach, root_cause, category, occurrence_count, created_at, last_triggered)
                        VALUES (?, ?, ?, ?, ?, ?, ?)
                        """,
                        (pattern, strategy, root_cause, category, 1, created_at, created_at),
                    )
                    conn.commit()
                    return AntiPattern(
                        id=cursor.lastrowid,
                        pattern=pattern,
                        correct_approach=strategy,
                        root_cause=root_cause,
                        category=category,
                        occurrence_count=1,
                        last_triggered=created_at,
                    )
        except Exception as exc:
            logger.exception("Failed to extract anti-pattern: %s", exc)
            raise

    def _infer_category(self, failure_point: str) -> str:
        fp_lower = failure_point.lower()
        if any(kw in fp_lower for kw in ("tool", "api", "call", "function", "execute", "used", "rm ", "delete", "remove", "file", "write", "overwrite")):
            return "tool_misuse"
        if any(kw in fp_lower for kw in ("reason", "logic", "think", "incorrect", "wrong")):
            return "reasoning_error"
        if any(kw in fp_lower for kw in ("boundary", "limit", "scope", "permission", "access")):
            return "boundary_violation"
        return "reasoning_error"

    def _failure_to_pattern(self, failure_point: str) -> str:
        """Convert failure point to a regex pattern for matching."""
        words = [re.escape(w) for w in failure_point.split() if len(w) > 2]
        if len(words) >= 2:
            return "|".join(words[:5])
        return re.escape(failure_point)

    async def check_before_action(self, action: str, context: dict | None = None) -> AntiPatternMatch | None:
        """Check if an action matches any known anti-pattern."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                rows = conn.execute(
                    "SELECT id, pattern, correct_approach, occurrence_count FROM anti_patterns"
                ).fetchall()
                for row in rows:
                    pattern_id, pattern, correct_approach, occurrence_count = row
                    try:
                        if re.search(pattern, action, re.IGNORECASE):
                            confidence = min(0.9, 0.5 + 0.1 * occurrence_count)
                            return AntiPatternMatch(
                                pattern_id=pattern_id,
                                pattern=pattern,
                                correct_approach=correct_approach,
                                confidence=confidence,
                            )
                    except re.error:
                        # Fallback: simple substring match
                        if pattern.lower() in action.lower():
                            return AntiPatternMatch(
                                pattern_id=pattern_id,
                                pattern=pattern,
                                correct_approach=correct_approach,
                                confidence=0.5,
                            )
        except Exception as exc:
            logger.exception("Failed to check anti-patterns: %s", exc)
        return None

    async def list_patterns(self, category: str | None = None) -> list[AntiPattern]:
        """List all anti-patterns, optionally filtered by category."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                if category:
                    rows = conn.execute(
                        """
                        SELECT id, pattern, correct_approach, root_cause, category, occurrence_count, last_triggered
                        FROM anti_patterns
                        WHERE category = ?
                        ORDER BY occurrence_count DESC
                        """,
                        (category,),
                    ).fetchall()
                else:
                    rows = conn.execute(
                        """
                        SELECT id, pattern, correct_approach, root_cause, category, occurrence_count, last_triggered
                        FROM anti_patterns
                        ORDER BY occurrence_count DESC
                        """,
                    ).fetchall()
                return [
                    AntiPattern(
                        id=r[0],
                        pattern=r[1],
                        correct_approach=r[2],
                        root_cause=r[3],
                        category=r[4],
                        occurrence_count=r[5],
                        last_triggered=r[6],
                    )
                    for r in rows
                ]
        except Exception as exc:
            logger.exception("Failed to list anti-patterns: %s", exc)
            return []

    async def get_stats(self) -> dict:
        """Get statistics about anti-patterns."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                total = conn.execute("SELECT COUNT(*) FROM anti_patterns").fetchone()[0]
                categories = conn.execute(
                    "SELECT category, COUNT(*) FROM anti_patterns GROUP BY category"
                ).fetchall()
                total_occurrences = conn.execute(
                    "SELECT SUM(occurrence_count) FROM anti_patterns"
                ).fetchone()[0] or 0
                return {
                    "total_patterns": total,
                    "total_occurrences": total_occurrences,
                    "categories": {cat: count for cat, count in categories},
                }
        except Exception as exc:
            logger.exception("Failed to get anti-pattern stats: %s", exc)
            return {"total_patterns": 0, "total_occurrences": 0, "categories": {}}
