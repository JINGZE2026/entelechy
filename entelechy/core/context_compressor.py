"""Context compression (auto-compaction) for long conversations.

When the conversation approaches the context window limit, this module
intelligently compresses the history by:
1. Preserving system prompts verbatim
2. Summarizing older turns into a compact "memory" block
3. Keeping recent turns intact for continuity
4. Extracting and preserving key facts/decisions

This is far superior to naive truncation, which loses important context
from the middle of conversations.
"""
from __future__ import annotations

import json
import logging
import time
from dataclasses import dataclass, field
from typing import Any

from entelechy.models.llm_adapter import LLMAdapter, Message, message_text

logger = logging.getLogger(__name__)


@dataclass
class CompressionMetrics:
    """Metrics for a compression operation."""
    original_messages: int = 0
    original_tokens: int = 0
    compressed_messages: int = 0
    compressed_tokens: int = 0
    compression_ratio: float = 0.0
    key_facts_preserved: int = 0
    duration_ms: float = 0.0


@dataclass
class KeyFact:
    """A key fact extracted from conversation history."""
    content: str
    source_turn: int = -1
    category: str = "general"  # general, decision, code, error, preference
    importance: float = 0.5


class ContextCompressor:
    """Auto-compaction for conversation history.

    Instead of naive truncation, this uses LLM-based summarization
    to compress older conversation turns while preserving key information.

    Usage:
        compressor = ContextCompressor(llm_adapter)
        if compressor.should_compress(messages):
            messages = await compressor.compress(messages)
    """

    def __init__(
        self,
        llm: LLMAdapter,
        compression_threshold: float = 0.80,
        max_context_tokens: int | None = None,
        recent_turns_to_keep: int = 4,
        max_summary_tokens: int = 800,
    ) -> None:
        self.llm = llm
        self.compression_threshold = compression_threshold
        self.max_context_tokens = max_context_tokens or llm.max_input_tokens
        self.recent_turns_to_keep = recent_turns_to_keep
        self.max_summary_tokens = max_summary_tokens
        self._compression_count = 0
        self._last_metrics: CompressionMetrics | None = None

    def should_compress(self, messages: list[Message]) -> bool:
        """Check if messages need compression."""
        total_tokens = self._estimate_total_tokens(messages)
        threshold = self.max_context_tokens * self.compression_threshold
        return total_tokens > threshold and len(messages) > self.recent_turns_to_keep + 2

    def _estimate_total_tokens(self, messages: list[Message]) -> int:
        """Estimate total tokens in message list."""
        total = 0
        for msg in messages:
            total += LLMAdapter.estimate_tokens(msg.content or "")
            if msg.tool_calls:
                for tc in msg.tool_calls:
                    total += LLMAdapter.estimate_tokens(tc.arguments or "")
        return total

    async def compress(self, messages: list[Message]) -> list[Message]:
        """Compress conversation history using LLM summarization.

        Strategy:
        1. Split messages into: system + old turns + recent turns
        2. Summarize old turns into a compact "Context Memory" block
        3. Extract key facts from old turns
        4. Reassemble: system + summary + key facts + recent turns
        """
        start = time.time()
        self._compression_count += 1

        original_count = len(messages)
        original_tokens = self._estimate_total_tokens(messages)

        # 1. Split messages
        system_msgs, old_msgs, recent_msgs = self._split_messages(messages)

        if not old_msgs:
            logger.debug("No old messages to compress")
            return messages

        # 2. Extract key facts from old messages
        key_facts = await self._extract_key_facts(old_msgs)

        # 3. Summarize old turns
        summary = await self._summarize_turns(old_msgs, key_facts)

        # 4. Build compressed message list
        compressed = self._reassemble(system_msgs, summary, key_facts, recent_msgs)

        # 5. Verify compression actually reduced size
        compressed_tokens = self._estimate_total_tokens(compressed)
        if compressed_tokens >= original_tokens:
            # Compression didn't help, fall back to smart truncation
            logger.warning("LLM compression didn't reduce size, falling back to smart truncation")
            compressed = self._smart_truncate(messages)
            compressed_tokens = self._estimate_total_tokens(compressed)

        metrics = CompressionMetrics(
            original_messages=original_count,
            original_tokens=original_tokens,
            compressed_messages=len(compressed),
            compressed_tokens=compressed_tokens,
            compression_ratio=compressed_tokens / max(original_tokens, 1),
            key_facts_preserved=len(key_facts),
            duration_ms=(time.time() - start) * 1000,
        )
        self._last_metrics = metrics

        logger.info(
            "Context compressed: %d→%d messages, %d→%d tokens (%.1f%%), %d key facts preserved",
            original_count, len(compressed),
            original_tokens, compressed_tokens,
            metrics.compression_ratio * 100,
            len(key_facts),
        )
        return compressed

    def _split_messages(
        self, messages: list[Message]
    ) -> tuple[list[Message], list[Message], list[Message]]:
        """Split messages into system, old, and recent groups.

        Recent history is selected in complete tool-call units: an assistant
        message with ``tool_calls`` and all following ``tool`` results are
        never separated.  Splitting by raw message count used to leave orphan
        tool messages after compaction, which OpenAI-compatible APIs reject.
        """
        system_msgs = []
        conversation_msgs = []

        for msg in messages:
            if msg.role == "system":
                system_msgs.append(msg)
            else:
                conversation_msgs.append(msg)

        units: list[list[Message]] = []
        idx = 0
        while idx < len(conversation_msgs):
            msg = conversation_msgs[idx]
            if msg.role == "assistant" and msg.tool_calls:
                unit = [msg]
                idx += 1
                while idx < len(conversation_msgs) and conversation_msgs[idx].role == "tool":
                    unit.append(conversation_msgs[idx])
                    idx += 1
                units.append(unit)
            else:
                units.append([msg])
                idx += 1

        # Keep the same approximate message budget as before, but count
        # complete units.  Never cut a tool-call group in half.
        keep_count = max(1, self.recent_turns_to_keep * 2)
        if len(units) <= keep_count:
            return system_msgs, [], conversation_msgs

        split_at = len(units) - keep_count
        old_units = units[:split_at]
        recent_units = units[split_at:]
        # Defensive: if a malformed input starts with orphan tool messages,
        # keep them in old rather than emitting an invalid recent prefix.
        while recent_units and recent_units[0] and recent_units[0][0].role == "tool":
            old_units.append(recent_units.pop(0))

        old_msgs = [msg for unit in old_units for msg in unit]
        recent_msgs = [msg for unit in recent_units for msg in unit]

        return system_msgs, old_msgs, recent_msgs

    async def _extract_key_facts(self, messages: list[Message]) -> list[KeyFact]:
        """Extract key facts from conversation messages."""
        # Build a condensed view of the messages
        conversation_text = self._messages_to_text(messages)

        # Truncate if too long for extraction prompt
        max_chars = 8000
        if len(conversation_text) > max_chars:
            conversation_text = conversation_text[:max_chars] + "\n[... truncated]"

        extraction_prompt = f"""Extract key facts from this conversation that should be preserved for future context. Focus on:
1. User decisions and preferences stated
2. Code changes made (file names, function names, key logic)
3. Errors encountered and how they were resolved
4. Important context about the project or task
5. Constraints or requirements mentioned

Output as JSON array of objects with keys: "content", "category" (decision/code/error/preference/general), "importance" (0.0-1.0)

Conversation:
{conversation_text}

Output only the JSON array, nothing else:"""

        try:
            result = await self._llm_complete(extraction_prompt)
            facts = self._parse_facts(result)
            return facts[:20]  # Cap at 20 facts
        except Exception as exc:
            logger.warning("Key fact extraction failed: %s", exc)
            return self._extract_facts_heuristic(messages)

    async def _summarize_turns(
        self, messages: list[Message], key_facts: list[KeyFact]
    ) -> str:
        """Summarize old conversation turns using LLM."""
        conversation_text = self._messages_to_text(messages)

        # Truncate if too long
        max_chars = 12000
        if len(conversation_text) > max_chars:
            conversation_text = conversation_text[:max_chars] + "\n[... truncated]"

        facts_text = ""
        if key_facts:
            facts_text = "\n\nKey facts already extracted:\n" + "\n".join(
                f"- [{f.category}] {f.content}" for f in key_facts
            )

        summary_prompt = f"""Summarize this conversation history concisely. Focus on:
- What was accomplished
- What approach was taken
- Current state of the task
- Any open issues or next steps

{facts_text}

Conversation to summarize:
{conversation_text}

Provide a concise summary (under {self.max_summary_tokens} tokens):"""

        try:
            summary = await self._llm_complete(summary_prompt)
            return summary.strip()
        except Exception as exc:
            logger.warning("LLM summarization failed: %s, using heuristic summary", exc)
            return self._heuristic_summary(messages)

    def _reassemble(
        self,
        system_msgs: list[Message],
        summary: str,
        key_facts: list[KeyFact],
        recent_msgs: list[Message],
    ) -> list[Message]:
        """Reassemble compressed message list."""
        result = list(system_msgs)

        # Add compressed context block
        context_parts = []
        if summary:
            context_parts.append(f"[Compressed Context]\n{summary}")
        if key_facts:
            facts_text = "\n".join(
                f"- [{f.category}] {f.content}" for f in key_facts
            )
            context_parts.append(f"[Key Facts Preserved]\n{facts_text}")

        if context_parts:
            result.append(Message(
                role="system",
                content="\n\n".join(context_parts),
                name="context_compressor",
            ))

        result.extend(recent_msgs)
        return result

    def _smart_truncate(self, messages: list[Message]) -> list[Message]:
        """Smart truncation fallback: preserve system + recent + key excerpts."""
        system_msgs, old_msgs, recent_msgs = self._split_messages(messages)

        # Extract key excerpts from old messages (first few + last few)
        if len(old_msgs) > 4:
            excerpt_msgs = old_msgs[:2] + old_msgs[-2:]
        else:
            excerpt_msgs = old_msgs

        truncation_notice = Message(
            role="system",
            content=f"[Context Truncated] {len(old_msgs)} earlier messages were truncated. "
                    f"Key excerpts preserved below.",
            name="context_compressor",
        )

        result = list(system_msgs)
        result.append(truncation_notice)
        result.extend(excerpt_msgs)
        result.extend(recent_msgs)
        return result

    async def _llm_complete(self, prompt: str) -> str:
        """Use the LLM to complete a prompt (for summarization/extraction)."""
        messages = [Message(role="user", content=prompt)]
        response = await self.llm.chat_async(messages)
        return response.content or ""

    def _messages_to_text(self, messages: list[Message]) -> str:
        """Convert messages to a text representation for summarization."""
        lines = []
        for i, msg in enumerate(messages):
            role = msg.role.upper()
            content = message_text(msg.content)
            if msg.tool_calls:
                for tc in msg.tool_calls:
                    content += f"\n[Tool Call: {tc.name}({tc.arguments})]"
            if msg.tool_call_id:
                content = f"[Tool Result for {msg.tool_call_id}] {content}"
            lines.append(f"[{i}] {role}: {content[:500]}")
        return "\n".join(lines)

    def _parse_facts(self, text: str) -> list[KeyFact]:
        """Parse key facts from LLM output."""
        try:
            # Try to extract JSON from the response
            start = text.find("[")
            end = text.rfind("]") + 1
            if start >= 0 and end > start:
                data = json.loads(text[start:end])
                facts = []
                for item in data:
                    if isinstance(item, dict) and "content" in item:
                        facts.append(KeyFact(
                            content=item["content"],
                            category=item.get("category", "general"),
                            importance=float(item.get("importance", 0.5)),
                        ))
                return facts
        except (json.JSONDecodeError, ValueError):
            pass
        return []

    def _extract_facts_heuristic(self, messages: list[Message]) -> list[KeyFact]:
        """Extract key facts using heuristics (fallback when LLM unavailable)."""
        facts = []
        for msg in messages:
            content = message_text(msg.content)
            if not content:
                continue
            # Look for decision-like statements
            lower = content.lower()
            if any(kw in lower for kw in ["decided", "chose", "will use", "let's go with", "approved"]):
                facts.append(KeyFact(
                    content=content[:200],
                    category="decision",
                    importance=0.8,
                ))
            # Look for error mentions
            elif any(kw in lower for kw in ["error", "failed", "bug", "fix"]):
                facts.append(KeyFact(
                    content=content[:200],
                    category="error",
                    importance=0.7,
                ))
        return facts[:10]

    def _heuristic_summary(self, messages: list[Message]) -> str:
        """Generate a simple heuristic summary (fallback)."""
        user_msgs = [m for m in messages if m.role == "user"]
        assistant_msgs = [m for m in messages if m.role == "assistant"]
        tool_msgs = [m for m in messages if m.role == "tool"]

        return (
            f"Previous conversation: {len(user_msgs)} user messages, "
            f"{len(assistant_msgs)} assistant responses, "
            f"{len(tool_msgs)} tool results. "
            f"First user message: {message_text(user_msgs[0].content)[:100]}..."
            if user_msgs else "No user messages in compressed section."
        )

    @property
    def compression_count(self) -> int:
        return self._compression_count

    @property
    def last_metrics(self) -> CompressionMetrics | None:
        return self._last_metrics


# ═══════════════════════════════════════════════════════════════════════
# P3-B1: Attention-Weighted Compression
# ═══════════════════════════════════════════════════════════════════════

class AttentionWeightedCompressor(ContextCompressor):
    """Enhanced compressor with attention-weighted message scoring.

    Adds:
    - Importance scoring without LLM (keyword + position + recency signals)
    - Progressive compression levels (light → medium → aggressive)
    - Token budget allocation by priority
    - Chinese text awareness for fact extraction
    """

    # Importance boost keywords (English + Chinese)
    DECISION_KEYWORDS = {
        "decided", "chose", "will use", "let's go with", "approved",
        "confirmed", "agreed", "selected", "决定", "选择", "确认", "同意",
    }
    ERROR_KEYWORDS = {
        "error", "failed", "bug", "fix", "issue", "broken", "crash",
        "错误", "失败", "修复", "问题", "崩溃",
    }
    CODE_KEYWORDS = {
        "def ", "class ", "import ", "function", "return", "async",
        "定义", "函数", "类", "导入",
    }
    REQUIREMENT_KEYWORDS = {
        "must", "should", "need to", "require", "constraint", "deadline",
        "必须", "应该", "需要", "要求", "截止",
    }

    def __init__(
        self,
        llm: LLMAdapter,
        compression_threshold: float = 0.80,
        max_context_tokens: int | None = None,
        recent_turns_to_keep: int = 4,
        max_summary_tokens: int = 800,
        progressive_levels: bool = True,
    ) -> None:
        super().__init__(
            llm, compression_threshold, max_context_tokens,
            recent_turns_to_keep, max_summary_tokens,
        )
        self.progressive_levels = progressive_levels

    def score_message_importance(self, msg: Message, position: int, total: int) -> float:
        """Score a message's importance on 0.0-1.0 scale.

        Uses multiple signals:
        - Position (recent = more important)
        - Role (system > user > assistant > tool)
        - Content keywords (decisions, errors, code, requirements)
        - Length (very short = likely noise, very long = likely detail)
        """
        score = 0.3  # Baseline

        # Role weight
        role_weights = {"system": 0.95, "user": 0.7, "assistant": 0.5, "tool": 0.3}
        score = max(score, role_weights.get(msg.role, 0.3))

        content = message_text(msg.content).lower()

        # Keyword signals
        if any(kw in content for kw in self.DECISION_KEYWORDS):
            score = min(1.0, score + 0.25)
        if any(kw in content for kw in self.ERROR_KEYWORDS):
            score = min(1.0, score + 0.20)
        if any(kw in content for kw in self.CODE_KEYWORDS):
            score = min(1.0, score + 0.15)
        if any(kw in content for kw in self.REQUIREMENT_KEYWORDS):
            score = min(1.0, score + 0.20)

        # Recency signal (exponential decay)
        if total > 0:
            recency = position / total  # 0=oldest, 1=newest
            score = min(1.0, score + recency * 0.15)

        # Length signal (very short messages likely less important)
        msg_len = len(message_text(msg.content))
        if msg_len < 20:
            score *= 0.7
        elif msg_len > 200:
            score = min(1.0, score + 0.05)

        return round(min(1.0, score), 3)

    def get_compression_level(self, messages: list[Message]) -> str:
        """Determine compression level based on context usage.

        Returns: "none", "light", "medium", "aggressive"
        """
        total_tokens = self._estimate_total_tokens(messages)
        usage_ratio = total_tokens / max(self.max_context_tokens, 1)

        if usage_ratio < 0.6:
            return "none"
        elif usage_ratio < 0.8:
            return "light"
        elif usage_ratio < 0.95:
            return "medium"
        else:
            return "aggressive"

    def allocate_token_budget(
        self, messages: list[Message], target_tokens: int,
    ) -> dict[str, int]:
        """Allocate token budget across message groups by importance.

        Returns dict with keys: system, high_priority, medium_priority, low_priority, summary
        """
        system_tokens = sum(
            LLMAdapter.estimate_tokens(m.content or "")
            for m in messages if m.role == "system"
        )

        remaining = max(0, target_tokens - system_tokens)
        # Budget allocation: 40% high, 25% medium, 15% low, 20% summary
        return {
            "system": system_tokens,
            "high_priority": int(remaining * 0.40),
            "medium_priority": int(remaining * 0.25),
            "low_priority": int(remaining * 0.15),
            "summary": int(remaining * 0.20),
        }

    async def compress_with_attention(
        self, messages: list[Message],
    ) -> tuple[list[Message], CompressionMetrics]:
        """Compress with attention-weighted scoring.

        1. Score all messages by importance
        2. Allocate token budget
        3. Keep high-priority messages verbatim
        4. Compress medium-priority messages
        5. Summarize low-priority messages
        """
        start = time.time()
        self._compression_count += 1

        original_count = len(messages)
        original_tokens = self._estimate_total_tokens(messages)

        # Score all messages
        total = len(messages)
        scored = [
            (msg, self.score_message_importance(msg, i, total))
            for i, msg in enumerate(messages)
        ]

        # Categorize by importance
        system_msgs = [(m, s) for m, s in scored if m.role == "system"]
        high = [(m, s) for m, s in scored if m.role != "system" and s >= 0.7]
        medium = [(m, s) for m, s in scored if m.role != "system" and 0.4 <= s < 0.7]
        low = [(m, s) for m, s in scored if m.role != "system" and s < 0.4]

        # Target: 60% of original tokens
        target_tokens = int(original_tokens * 0.6)
        budget = self.allocate_token_budget(messages, target_tokens)

        # Build result
        result = [m for m, _ in system_msgs]

        # High priority: keep as-is (truncate individual if needed)
        high_tokens = 0
        for msg, score in high:
            msg_tokens = LLMAdapter.estimate_tokens(msg.content or "")
            if high_tokens + msg_tokens <= budget["high_priority"]:
                result.append(msg)
                high_tokens += msg_tokens
            else:
                # Truncate this message to fit
                remaining = budget["high_priority"] - high_tokens
                if remaining > 50:
                    chars = int(remaining * 4)  # rough token→char
                    truncated = Message(
                        role=msg.role,
                        content=message_text(msg.content)[:chars] + "\n[... truncated]",
                        name=msg.name,
                        tool_calls=msg.tool_calls,
                        tool_call_id=msg.tool_call_id,
                    )
                    result.append(truncated)
                high_tokens = budget["high_priority"]

        # Medium priority: compress via LLM if available
        if medium:
            medium_msgs = [m for m, _ in medium]
            try:
                summary = await self._summarize_turns(medium_msgs, [])
                result.append(Message(
                    role="system",
                    content=f"[Compressed Medium-Priority Context]\n{summary}",
                    name="context_compressor",
                ))
            except Exception:
                # Fallback: keep first and last
                for m in medium_msgs[:1] + medium_msgs[-1:]:
                    result.append(m)

        # Low priority: summarize briefly
        if low:
            low_msgs = [m for m, _ in low]
            brief = self._heuristic_summary(low_msgs)
            result.append(Message(
                role="system",
                content=f"[Compressed Low-Priority Context]\n{brief}",
                name="context_compressor",
            ))

        compressed_tokens = self._estimate_total_tokens(result)
        metrics = CompressionMetrics(
            original_messages=original_count,
            original_tokens=original_tokens,
            compressed_messages=len(result),
            compressed_tokens=compressed_tokens,
            compression_ratio=compressed_tokens / max(original_tokens, 1),
            key_facts_preserved=len(high),
            duration_ms=(time.time() - start) * 1000,
        )
        self._last_metrics = metrics
        return result, metrics

    def _extract_facts_heuristic(self, messages: list[Message]) -> list[KeyFact]:
        """Enhanced heuristic extraction with Chinese awareness."""
        facts = []
        all_keywords = (
            self.DECISION_KEYWORDS | self.ERROR_KEYWORDS |
            self.REQUIREMENT_KEYWORDS
        )
        for msg in messages:
            content = message_text(msg.content)
            if not content:
                continue
            lower = content.lower()
            if any(kw in lower for kw in all_keywords):
                # Determine category
                if any(kw in lower for kw in self.DECISION_KEYWORDS):
                    cat = "decision"
                elif any(kw in lower for kw in self.ERROR_KEYWORDS):
                    cat = "error"
                elif any(kw in lower for kw in self.REQUIREMENT_KEYWORDS):
                    cat = "preference"
                else:
                    cat = "general"
                facts.append(KeyFact(
                    content=content[:200],
                    category=cat,
                    importance=0.8 if cat == "decision" else 0.7,
                ))
        return facts[:10]
