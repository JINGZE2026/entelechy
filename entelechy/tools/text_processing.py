"""Text processing tools for Entelechy.

Provides common text processing capabilities including summarization,
entity extraction, translation, and more.
"""

from __future__ import annotations

import json
import logging
import re
from typing import Any

logger = logging.getLogger(__name__)


async def text_summarize(
    text: str,
    max_length: int = 200,
    focus: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Summarize text content.

    Args:
        text: Text to summarize.
        max_length: Maximum summary length in words.
        focus: Optional focus area for summarization.
        context: Execution context.

    Returns:
        Dict with summary and metadata.
    """
    try:
        # Simple extractive summarization (can be enhanced with LLM)
        sentences = re.split(r"[.!?]+", text)
        sentences = [s.strip() for s in sentences if s.strip()]

        if len(sentences) <= 3:
            summary = text
        else:
            # Take first, middle, and last sentences as summary
            summary_sentences = [
                sentences[0],
                sentences[len(sentences) // 2],
                sentences[-1],
            ]
            summary = ". ".join(summary_sentences) + "."

        # Truncate to max_length words
        words = summary.split()
        if len(words) > max_length:
            summary = " ".join(words[:max_length]) + "..."

        return {
            "success": True,
            "summary": summary,
            "original_length": len(text),
            "summary_length": len(summary),
            "compression_ratio": len(summary) / len(text) if text else 0,
        }

    except Exception as exc:
        logger.error("text_summarize failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def text_extract_entities(
    text: str,
    entity_types: list[str] | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract named entities from text.

    Args:
        text: Text to extract entities from.
        entity_types: Optional list of entity types to extract (e.g., ["PERSON", "ORG", "LOC"]).
        context: Execution context.

    Returns:
        Dict with extracted entities.
    """
    try:
        # Simple regex-based entity extraction (can be enhanced with NER models)
        entities = {
            "emails": re.findall(r"[a-zA-Z0-9._%+-]+@[a-zA-Z0-9.-]+\.[a-zA-Z]{2,}", text),
            "urls": re.findall(r"https?://[^\s]+", text),
            "phone_numbers": re.findall(r"(\+\d{1,3}[-.\s]?)?\(?\d{3}\)?[-.\s]?\d{3,4}[-.\s]?\d{4}", text),
            "numbers": re.findall(r"\b\d+(?:\.\d+)?\b", text),
        }

        # Filter by entity_types if provided
        if entity_types:
            filtered = {k: v for k, v in entities.items() if k in entity_types}
            entities = filtered

        return {
            "success": True,
            "entities": entities,
            "entity_count": sum(len(v) for v in entities.values()),
        }

    except Exception as exc:
        logger.error("text_extract_entities failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def text_translate(
    text: str,
    target_language: str = "zh",
    source_language: str | None = None,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Translate text to target language.

    Args:
        text: Text to translate.
        target_language: Target language code (e.g., "zh", "en").
        source_language: Source language code (auto-detect if None).
        context: Execution context.

    Returns:
        Dict with translation result.
    """
    try:
        if not text or not text.strip():
            return {"success": True, "translation": "", "source_language": source_language, "target_language": target_language}

        # Prefer the configured Agent adapter when supplied by a tool call.
        # This keeps translation provider-agnostic and avoids hard-coding a
        # second external API key into the tool layer.
        runtime = context or {}
        llm = runtime.get("llm")
        if llm is None and runtime.get("agent") is not None:
            llm = getattr(runtime["agent"], "llm", None)
        if llm is not None and hasattr(llm, "chat"):
            source = source_language or "自动识别"
            prompt = (
                f"将以下文本从{source}翻译为{target_language}。只输出译文，不要解释。\n\n{text}"
            )
            from entelechy.models.llm_adapter import Message
            response = await llm.chat(
                [Message(role="system", content="你是专业翻译器，保持原文格式、代码和专有名词。"), Message(role="user", content=prompt)],
                stream=False,
                temperature=0.1,
                max_tokens=max(256, min(4096, len(text) * 2)),
            )
            translation = getattr(response, "content", None)
            if translation:
                return {
                    "success": True,
                    "translation": str(translation).strip(),
                    "source_language": source_language,
                    "target_language": target_language,
                    "method": "llm",
                }

        return {
            "success": False,
            "error": "未提供可用的 LLM 翻译适配器，请在 context 中传入 llm 或 agent。",
            "text": text,
            "target_language": target_language,
            "source_language": source_language,
        }

    except Exception as exc:
        logger.error("text_translate failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def text_extract_keywords(
    text: str,
    max_keywords: int = 10,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Extract keywords from text.

    Args:
        text: Text to extract keywords from.
        max_keywords: Maximum number of keywords to return.
        context: Execution context.

    Returns:
        Dict with extracted keywords.
    """
    try:
        # Simple frequency-based keyword extraction
        import collections
        import string

        # Tokenize and filter
        words = text.lower().split()
        stopwords = {
            "the", "a", "an", "and", "or", "but", "in", "on", "at", "to", "for",
            "of", "with", "by", "from", "as", "is", "was", "are", "were", "be",
            "been", "have", "has", "had", "do", "does", "did", "will", "would",
            "should", "could", "may", "might", "shall", "need", "dare", "ought",
        }

        # Remove punctuation and filter stopwords
        words = [w.strip(string.punctuation) for w in words]
        words = [w for w in words if w and w not in stopwords and len(w) > 2]

        # Count frequencies
        freq = collections.Counter(words)
        keywords = [word for word, _ in freq.most_common(max_keywords)]

        return {
            "success": True,
            "keywords": keywords,
            "keyword_count": len(keywords),
        }

    except Exception as exc:
        logger.error("text_extract_keywords failed: %s", exc)
        return {"success": False, "error": str(exc)}


async def text_detect_language(
    text: str,
    context: dict[str, Any] | None = None,
) -> dict[str, Any]:
    """Detect the language of text.

    Args:
        text: Text to detect language from.
        context: Execution context.

    Returns:
        Dict with detected language.
    """
    try:
        # Simple heuristic-based language detection
        # TODO: Use proper language detection library (e.g., langdetect)
        chinese_chars = len(re.findall(r"[\u4e00-\u9fff]", text))
        english_words = len(re.findall(r"\b[a-zA-Z]+\b", text))

        if chinese_chars > english_words:
            language = "zh"
        else:
            language = "en"

        return {
            "success": True,
            "language": language,
            "confidence": 0.8,  # Placeholder
        }

    except Exception as exc:
        logger.error("text_detect_language failed: %s", exc)
        return {"success": False, "error": str(exc)}
