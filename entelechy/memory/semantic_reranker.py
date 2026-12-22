"""Semantic memory enhancement via LLM query expansion."""
from __future__ import annotations

import json
import logging
from dataclasses import dataclass

from entelechy.models.llm_adapter import LLMAdapter, Message

logger = logging.getLogger(__name__)


EXPANSION_PROMPT = """You are a query expansion assistant. Given a user query, generate 3-5 semantically equivalent keyword variations that capture different ways the user might express the same intent.

Respond ONLY in valid JSON format:
{"variations": ["variation1", "variation2", ...]}

Query: {query}
"""


@dataclass
class ExpandedQuery:
    """Result of query expansion."""

    original: str
    variations: list[str]


class SemanticReranker:
    """Rerank episodic memories by semantic relevance using LLM scoring."""

    def __init__(self, llm: LLMAdapter) -> None:
        self.llm = llm

    async def expand_query(self, query: str) -> ExpandedQuery:
        """Use LLM to generate semantic variations of the query."""
        messages = [
            Message(role="system", content=EXPANSION_PROMPT.format(query=query)),
            Message(role="user", content=query),
        ]
        try:
            resp = await self.llm.chat(messages, temperature=0.3, max_tokens=256)
            data = json.loads(resp.content)
            variations = data.get("variations", [])
            # Deduplicate and include original
            all_queries = [query] + [v for v in variations if v != query]
            seen = set()
            deduped = []
            for q in all_queries:
                q_lower = q.lower().strip()
                if q_lower not in seen:
                    seen.add(q_lower)
                    deduped.append(q)
            return ExpandedQuery(original=query, variations=deduped)
        except Exception as exc:
            logger.warning("Query expansion failed: %s", exc)
            return ExpandedQuery(original=query, variations=[query])

    async def rerank(self, query: str, candidates: list[dict]) -> list[dict]:
        """Rerank candidates by semantic relevance.

        Args:
            query: Original user query.
            candidates: List of memory dicts with at least 'query' and 'response' keys.

        Returns:
            Candidates sorted by semantic relevance score.
        """
        if not candidates:
            return candidates

        # For small sets, use LLM scoring. For large sets, use simple overlap.
        if len(candidates) <= 10:
            scored = []
            for cand in candidates:
                score = await self._score_relevance(query, cand)
                scored.append((score, cand))
            scored.sort(reverse=True)
            return [cand for _, cand in scored]
        else:
            # Simple word overlap for large candidate sets
            return self._overlap_rank(query, candidates)

    async def _score_relevance(self, query: str, candidate: dict) -> float:
        """Score a single candidate's relevance (0-1)."""
        cand_text = f"{candidate.get('query', '')} {candidate.get('response', '')}"
        if not cand_text.strip():
            return 0.0

        scoring_prompt = (
            f"Rate the relevance of this memory to the current query on a scale of 0-10.\n\n"
            f"Current query: {query}\n"
            f"Memory: {cand_text[:500]}\n\n"
            f"Respond ONLY with a number 0-10."
        )
        messages = [
            Message(role="system", content="You are a relevance scoring assistant."),
            Message(role="user", content=scoring_prompt),
        ]
        try:
            resp = await self.llm.chat(messages, temperature=0.0, max_tokens=16)
            score = float(resp.content.strip()) / 10.0
            return max(0.0, min(1.0, score))
        except Exception:
            return 0.5

    def _overlap_rank(self, query: str, candidates: list[dict]) -> list[dict]:
        """Fast word overlap ranking for large candidate sets."""
        query_words = set(query.lower().split())
        scored = []
        for cand in candidates:
            cand_text = f"{cand.get('query', '')} {cand.get('response', '')}"
            cand_words = set(cand_text.lower().split())
            overlap = len(query_words & cand_words)
            score = overlap / max(len(query_words), 1)
            scored.append((score, cand))
        scored.sort(reverse=True)
        return [cand for _, cand in scored]
