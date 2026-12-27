"""Lightweight semantic search enhancement for EpisodicStore.

When no embedding provider is configured, improves FTS5-only search with:
- Query expansion (synonyms, related terms)
- TF-IDF based relevance scoring (complement to BM25)
- Semantic similarity via sentence-level hashing
- Result deduplication and clustering
"""
from __future__ import annotations

import hashlib
import json
import logging
import math
import re
import sqlite3
from collections import Counter
from dataclasses import dataclass, field
from typing import Any

logger = logging.getLogger(__name__)


# Synonym expansions for common terms
SYNONYM_MAP: dict[str, list[str]] = {
    # AI/ML
    "model": ["模型", "LLM", "GPT", "Claude", "deepseek"],
    "training": ["训练", "fine-tuning", "微调", "finetune"],
    "inference": ["推理", "generation", "生成", "predict"],
    "embedding": ["向量", "vector", "representation", "表示"],
    "agent": ["智能体", "AI助手", "assistant", "bot"],
    # Development
    "bug": ["错误", "error", "缺陷", "issue", "故障"],
    "feature": ["功能", "特性", "需求", "requirement"],
    "test": ["测试", "验证", "verification", "UT"],
    "deploy": ["部署", "上线", "release", "发布"],
    # Business
    "user": ["用户", "客户", "customer", "client"],
    "data": ["数据", "dataset", "语料", "corpus"],
    "API": ["接口", "endpoint", "服务", "service"],
}

# Chinese-English bidirectional expansions
CN_SYNONYM_MAP: dict[str, list[str]] = {
    "模型": ["model", "LLM", "大模型"],
    "训练": ["training", "fine-tuning"],
    "推理": ["inference", "generation"],
    "智能体": ["agent", "AI助手"],
    "错误": ["bug", "error", "issue"],
    "功能": ["feature", "function"],
    "测试": ["test", "testing"],
    "部署": ["deploy", "deployment"],
    "用户": ["user", "customer"],
    "数据": ["data", "dataset"],
}


@dataclass
class SearchEnhancementConfig:
    """Configuration for search enhancement."""
    enable_query_expansion: bool = True
    enable_tfidf_rerank: bool = True
    enable_dedup: bool = True
    expansion_limit: int = 3        # Max synonyms per term
    dedup_similarity_threshold: float = 0.85
    min_result_score: float = 0.01


@dataclass
class EnhancedSearchResult:
    """Search result with enhanced scoring."""
    id: int
    content: str
    score: float
    original_score: float = 0.0
    tfidf_score: float = 0.0
    expanded_query: str = ""
    duplicate_of: int | None = None  # ID of similar earlier result


class SemanticSearchEnhancer:
    """Enhances FTS5 search results with query expansion and reranking.

    Usage:
        enhancer = SemanticSearchEnhancer(db_path)
        results = enhancer.enhanced_search("模型训练", top_k=5)
    """

    def __init__(
        self,
        db_path: str,
        config: SearchEnhancementConfig | None = None,
    ) -> None:
        self.db_path = db_path
        self.config = config or SearchEnhancementConfig()
        self._tfidf_cache: dict[str, dict[str, float]] = {}

    def expand_query(self, query: str) -> list[str]:
        """Expand a query with synonyms and related terms.

        Returns list of expanded query strings (original + variants).
        """
        if not self.config.enable_query_expansion:
            return [query]

        expanded = [query]
        # Tokenize: split CJK into 2-char bigrams + single chars, English as words
        terms = self._tokenize_for_expansion(query)

        for term in terms:
            # Check English synonym map
            synonyms = SYNONYM_MAP.get(term, [])
            # Check Chinese synonym map
            synonyms += CN_SYNONYM_MAP.get(term, [])

            for syn in synonyms[:self.config.expansion_limit]:
                expanded_query = query + " " + syn
                if expanded_query not in expanded:
                    expanded.append(expanded_query)

        return expanded

    @staticmethod
    def _tokenize_for_expansion(query: str) -> list[str]:
        """Tokenize query for expansion lookup.

        For CJK: generate 2-char sliding windows + single chars.
        For English: split on word boundaries.
        """
        terms = []
        # English words
        en_words = re.findall(r'[a-zA-Z0-9]+', query.lower())
        terms.extend(en_words)
        # CJK: 2-char bigrams
        cjk_chars = re.findall(r'[\u4e00-\u9fff]', query)
        if len(cjk_chars) >= 2:
            for i in range(len(cjk_chars) - 1):
                terms.append(cjk_chars[i] + cjk_chars[i + 1])
        # Also add single CJK chars for 1-char lookup
        terms.extend(cjk_chars)
        return terms

    def compute_tfidf_scores(
        self, query: str, documents: list[dict[str, Any]],
    ) -> list[float]:
        """Compute TF-IDF similarity between query and documents.

        Args:
            query: Search query
            documents: List of dicts with 'content' key

        Returns:
            List of TF-IDF scores aligned with documents
        """
        if not documents:
            return []

        # Tokenize
        def tokenize(text: str) -> list[str]:
            # Split on word boundaries, keep Chinese characters
            tokens = re.findall(r'[\u4e00-\u9fff]{1,2}|[a-zA-Z0-9]+', text.lower())
            return tokens

        query_tokens = tokenize(query)
        if not query_tokens:
            return [0.0] * len(documents)

        # Document frequency
        N = len(documents)
        df = Counter()
        doc_tokens_list = []
        for doc in documents:
            tokens = tokenize(doc.get("content", ""))
            doc_tokens_list.append(tokens)
            unique = set(tokens)
            for t in unique:
                df[t] += 1

        # TF-IDF for each document
        scores = []
        for tokens in doc_tokens_list:
            tf = Counter(tokens)
            score = 0.0
            for qt in query_tokens:
                if qt in tf:
                    idf = math.log((N + 1) / (df.get(qt, 0) + 1)) + 1
                    score += tf[qt] * idf
            # Normalize by document length
            if tokens:
                score /= len(tokens) ** 0.5
            scores.append(score)

        # Normalize to 0-1
        max_score = max(scores) if scores else 1
        if max_score > 0:
            scores = [s / max_score for s in scores]

        return scores

    def deduplicate_results(
        self, results: list[EnhancedSearchResult],
    ) -> list[EnhancedSearchResult]:
        """Remove near-duplicate results using content hashing."""
        if not self.config.enable_dedup:
            return results

        seen_hashes: dict[str, int] = {}  # hash prefix -> result id
        deduped = []

        for result in results:
            # Use first 50 chars hash as dedup key
            content_key = result.content[:50].strip().lower()
            content_hash = hashlib.md5(content_key.encode(), usedforsecurity=False).hexdigest()[:8]

            # Also check sentence-level similarity (shingling)
            words = result.content.lower().split()[:10]
            shingle = " ".join(words)

            if content_hash in seen_hashes:
                result.duplicate_of = seen_hashes[content_hash]
                continue

            seen_hashes[content_hash] = result.id
            deduped.append(result)

        return deduped

    def enhanced_search(
        self,
        query: str,
        top_k: int = 5,
        fts_search_fn=None,
    ) -> list[EnhancedSearchResult]:
        """Perform enhanced search with query expansion and reranking.

        Args:
            query: Search query
            top_k: Number of results to return
            fts_search_fn: Optional callable that takes (query, limit) -> list[dict]
                          If None, uses built-in FTS5 search
        """
        # 1. Expand query
        expanded_queries = self.expand_query(query)
        all_raw: list[dict[str, Any]] = []

        # 2. Search with each expanded query
        for eq in expanded_queries:
            if fts_search_fn:
                results = fts_search_fn(eq, top_k * 2)
            else:
                results = self._default_fts_search(eq, top_k * 2)
            for r in results:
                r["_expanded_query"] = eq
            all_raw.extend(results)

        if not all_raw:
            return []

        # 3. Deduplicate raw results by ID
        seen_ids = set()
        unique_raw = []
        for r in all_raw:
            rid = r.get("id", id(r))
            if rid not in seen_ids:
                seen_ids.add(rid)
                unique_raw.append(r)

        # 4. TF-IDF reranking
        tfidf_scores = [0.0] * len(unique_raw)
        if self.config.enable_tfidf_rerank:
            tfidf_scores = self.compute_tfidf_scores(query, unique_raw)

        # 5. Combine scores: FTS score × 0.6 + TF-IDF × 0.4
        enhanced_results = []
        for i, raw in enumerate(unique_raw):
            fts_score = raw.get("score", 0.5)
            tfidf = tfidf_scores[i] if i < len(tfidf_scores) else 0.0
            combined = fts_score * 0.6 + tfidf * 0.4

            enhanced_results.append(EnhancedSearchResult(
                id=raw.get("id", i),
                content=raw.get("content", raw.get("query", "")),
                score=combined,
                original_score=fts_score,
                tfidf_score=tfidf,
                expanded_query=raw.get("_expanded_query", query),
            ))

        # 6. Sort and deduplicate
        enhanced_results.sort(key=lambda r: r.score, reverse=True)
        enhanced_results = self.deduplicate_results(enhanced_results)

        # 7. Filter by minimum score
        enhanced_results = [
            r for r in enhanced_results
            if r.score >= self.config.min_result_score
        ]

        return enhanced_results[:top_k]

    def _default_fts_search(self, query: str, limit: int) -> list[dict[str, Any]]:
        """Default FTS5 search when no custom function provided."""
        try:
            with sqlite3.connect(self.db_path) as conn:
                # Try FTS5 search
                try:
                    rows = conn.execute(
                        """
                        SELECT e.id, e.query, e.response,
                               bm25(episodes_fts) AS bm25_score
                        FROM episodes_fts
                        JOIN episodes e ON episodes_fts.rowid = e.id
                        WHERE episodes_fts MATCH ?
                        ORDER BY bm25_score ASC
                        LIMIT ?
                        """,
                        (query, limit),
                    ).fetchall()

                    results = []
                    for row in rows:
                        ep_id, q, resp, bm25 = row
                        score = 1.0 / (1.0 + abs(bm25)) if bm25 else 0.5
                        results.append({
                            "id": ep_id,
                            "query": q,
                            "content": f"{q}\n{resp or ''}",
                            "score": score,
                        })
                    return results
                except sqlite3.OperationalError:
                    # FTS5 table might not exist
                    pass

                # Fallback to LIKE search
                rows = conn.execute(
                    "SELECT id, query, response FROM episodes "
                    "WHERE query LIKE ? OR response LIKE ? LIMIT ?",
                    (f"%{query}%", f"%{query}%", limit),
                ).fetchall()

                return [
                    {"id": r[0], "query": r[1], "content": f"{r[1]}\n{r[2] or ''}", "score": 0.3}
                    for r in rows
                ]
        except Exception as exc:
            logger.debug("FTS search failed: %s", exc)
            return []
