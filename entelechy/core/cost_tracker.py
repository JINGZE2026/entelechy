"""Cost tracking for LLM API calls.

Tracks token usage and estimated costs per call, per session, and globally.
Supports multiple providers with per-model pricing.

Pricing data is approximate and should be updated periodically.
All prices are in USD per 1M tokens.
"""
from __future__ import annotations

import json
import os
import logging
import threading
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

logger = logging.getLogger(__name__)


# ----------------------------------------------------------------------
# Pricing tables (USD per 1M tokens, as of 2026-07)
# Update these as provider pricing changes.
# VERIFIED  = confirmed against official docs (Tencent Hy3, Agnes free tier)
# ESTIMATED = approximate; CNY converted at ~7.2 CNY/USD, verify against live bills
# ----------------------------------------------------------------------

PRICING: dict[str, dict[str, float]] = {
    # OpenAI
    "gpt-4o": {"prompt": 2.50, "completion": 10.00},
    "gpt-4o-mini": {"prompt": 0.15, "completion": 0.60},
    "gpt-4.1": {"prompt": 2.00, "completion": 8.00},
    "gpt-4.1-mini": {"prompt": 0.40, "completion": 1.60},
    "gpt-4.1-nano": {"prompt": 0.10, "completion": 0.40},
    "gpt-4-turbo": {"prompt": 10.00, "completion": 30.00},
    "gpt-4": {"prompt": 30.00, "completion": 60.00},
    "gpt-3.5-turbo": {"prompt": 0.50, "completion": 1.50},
    "o1": {"prompt": 15.00, "completion": 60.00},
    "o1-mini": {"prompt": 3.00, "completion": 12.00},
    "o3": {"prompt": 15.00, "completion": 60.00},
    "o3-mini": {"prompt": 1.10, "completion": 4.40},
    "o4-mini": {"prompt": 1.10, "completion": 4.40},
    # Anthropic
    "claude-sonnet-4-20250514": {"prompt": 3.00, "completion": 15.00},
    "claude-3-5-sonnet-20241022": {"prompt": 3.00, "completion": 15.00},
    "claude-3-5-haiku-20241022": {"prompt": 0.80, "completion": 4.00},
    "claude-opus-4-20250514": {"prompt": 15.00, "completion": 75.00},
    "claude-3-opus-20240229": {"prompt": 15.00, "completion": 75.00},
    # Google
    "gemini-2.5-pro": {"prompt": 1.25, "completion": 10.00},
    "gemini-2.5-flash": {"prompt": 0.15, "completion": 0.60},
    "gemini-2.0-flash": {"prompt": 0.10, "completion": 0.40},
    "gemini-1.5-pro": {"prompt": 1.25, "completion": 5.00},
    "gemini-1.5-flash": {"prompt": 0.075, "completion": 0.30},
    # DeepSeek (official pricing 2026-12; peak/off-peak handled in get_pricing)
    "deepseek-flash": {"prompt": 0.30, "completion": 1.20, "cache_hit": 0.006, "cache_miss": 0.30},
    "deepseek-chat": {"prompt": 0.27, "completion": 1.10},
    "deepseek-reasoner": {"prompt": 0.55, "completion": 2.19},
    # Qwen (Alibaba Cloud Bailian) — ESTIMATED (CNY converted)
    "qwen-max": {"prompt": 1.60, "completion": 6.40},
    "qwen-plus": {"prompt": 0.40, "completion": 1.20},
    "qwen-turbo": {"prompt": 0.10, "completion": 0.30},
    "qwen3.7-max": {"prompt": 0.28, "completion": 1.12},       # ESTIMATED
    "qwen3.7-plus": {"prompt": 0.056, "completion": 0.168},     # ESTIMATED
    "qwen3.7-flash": {"prompt": 0.028, "completion": 0.084},    # ESTIMATED
    "qwen3.8-max-preview": {"prompt": 0.28, "completion": 1.12},  # ESTIMATED
    "qwen3.6-flash": {"prompt": 0.028, "completion": 0.084},    # ESTIMATED
    "qwen3.6-plus": {"prompt": 0.056, "completion": 0.168},     # ESTIMATED
    "qwen3.5-plus": {"prompt": 0.056, "completion": 0.168},     # ESTIMATED
    "qwen3.5-flash": {"prompt": 0.028, "completion": 0.084},    # ESTIMATED
    "qwen-long": {"prompt": 0.056, "completion": 0.168},        # ESTIMATED
    "qwen3-coder-plus": {"prompt": 0.056, "completion": 0.168},  # ESTIMATED
    "qwen3-coder-flash": {"prompt": 0.028, "completion": 0.084},  # ESTIMATED
    # Tencent Hunyuan (Hy3) — VERIFIED (official: ¥1/¥4 per 1M tokens)
    "hy3": {"prompt": 0.14, "completion": 0.56},
    "hy3-preview": {"prompt": 0.14, "completion": 0.56},
    # Agnes AI — VERIFIED (Agnes-2.5-Flash is free, no token billing)
    "agnes-3.0-flash": {"prompt": 0.0, "completion": 0.0},
    "agnes-2.5-flash": {"prompt": 0.0, "completion": 0.0},
    # Doubao (Volcengine) — ESTIMATED (CNY converted)
    "doubao-seed-2-1-pro": {"prompt": 0.014, "completion": 0.14},   # ESTIMATED
    "doubao-seed-evolving": {"prompt": 0.014, "completion": 0.14},  # ESTIMATED
    "doubao-seed-2.0-lite": {"prompt": 0.014, "completion": 0.14},  # ESTIMATED
    "doubao-seed-2.0-mini": {"prompt": 0.028, "completion": 0.28},  # ESTIMATED (¥0.2/¥2 per 1M)
    "doubao-seed-2.1-turbo": {"prompt": 0.014, "completion": 0.14},  # ESTIMATED
    # Default fallback
    "default": {"prompt": 3.00, "completion": 15.00},
}


_DEEPSEEK_FLASH_PEAK = {"prompt": 0.30, "completion": 1.20, "cache_hit": 0.006, "cache_miss": 0.30}
_DEEPSEEK_FLASH_OFFPEAK = {"prompt": 0.15, "completion": 0.60, "cache_hit": 0.003, "cache_miss": 0.15}


def _deepseek_is_peak(ts: float | None = None) -> bool:
    """Peak: 01:00-04:00 and 06:00-10:00 UTC Mon-Fri (CN holidays ignored)."""
    import datetime

    dt = datetime.datetime.fromtimestamp(
        float(ts if ts is not None else time.time()), tz=datetime.timezone.utc
    )
    if dt.weekday() >= 5:
        return False
    hour = dt.hour + dt.minute / 60.0
    return (1.0 <= hour < 4.0) or (6.0 <= hour < 10.0)


def get_pricing(model: str, *, ts: float | None = None) -> dict[str, float]:
    """Get pricing for a model (USD per 1M tokens), with fuzzy matching."""
    name = str(model or "")
    if name.startswith("deepseek-flash") or name.startswith("deepseek-v4-flash"):
        return dict(_DEEPSEEK_FLASH_PEAK if _deepseek_is_peak(ts) else _DEEPSEEK_FLASH_OFFPEAK)
    if name in PRICING:
        return PRICING[name]
    # Try prefix match (e.g., "gpt-4o-2024-05-13" → "gpt-4o")
    for key in PRICING:
        if name.startswith(key):
            return PRICING[key]
    return PRICING["default"]


@dataclass
class UsageRecord:
    """A single LLM call usage record."""
    model: str
    prompt_tokens: int
    completion_tokens: int
    total_tokens: int
    cost_usd: float
    timestamp: float
    session_id: str = ""
    call_type: str = "chat"  # chat, completion, embedding
    cache_hit_tokens: int = 0
    cache_miss_tokens: int = 0


@dataclass
class CostSummary:
    """Summary of costs over a period."""
    total_calls: int = 0
    total_prompt_tokens: int = 0
    total_completion_tokens: int = 0
    total_tokens: int = 0
    total_cost_usd: float = 0.0
    cache_hit_tokens: int = 0
    cache_miss_tokens: int = 0
    cache_hit_rate: float = 0.0
    by_model: dict[str, dict[str, Any]] = field(default_factory=dict)
    by_session: dict[str, dict[str, Any]] = field(default_factory=dict)
    period_start: float = 0.0
    period_end: float = 0.0


class CostTracker:
    """Track LLM API call costs.

    Thread-safe. Can persist records to JSON for long-term tracking.

    Usage:
        tracker = CostTracker()
        tracker.record(
            model="gpt-4o",
            prompt_tokens=500,
            completion_tokens=200,
            session_id="sess_123",
        )
        summary = tracker.summary()
    """

    def __init__(
        self,
        enabled: bool = True,
        persist_path: str | Path | None = None,
        persist_interval: int = 100,  # persist every N records
    ) -> None:
        self.enabled = enabled
        self.persist_path = Path(persist_path) if persist_path else None
        self.persist_interval = persist_interval
        self._records: list[UsageRecord] = []
        self._lock = threading.Lock()
        self._record_count_since_persist = 0
        self._persisted_count = 0

        # Load existing records if persist file exists
        if self.persist_path and self.persist_path.exists():
            self._load_records()

    def record(
        self,
        model: str,
        prompt_tokens: int,
        completion_tokens: int,
        session_id: str = "",
        call_type: str = "chat",
        *,
        cache_hit_tokens: int = 0,
        cache_miss_tokens: int = 0,
    ) -> UsageRecord:
        """Record an LLM API call.

        Args:
            model: Model identifier (e.g., "gpt-4o").
            prompt_tokens: Number of prompt/input tokens.
            completion_tokens: Number of completion/output tokens.
            session_id: Optional session identifier for per-session tracking.
            call_type: Type of call (chat, completion, embedding).

        Returns:
            UsageRecord with calculated cost.
        """
        if not self.enabled:
            return UsageRecord(
                model=model,
                prompt_tokens=prompt_tokens,
                completion_tokens=completion_tokens,
                total_tokens=prompt_tokens + completion_tokens,
                cost_usd=0.0,
                timestamp=time.time(),
                session_id=session_id,
                call_type=call_type,
            )

        now = time.time()
        pricing = get_pricing(model, ts=now)
        cache_hit_tokens = max(0, int(cache_hit_tokens or 0))
        cache_miss_tokens = max(0, int(cache_miss_tokens or 0))
        if cache_hit_tokens or cache_miss_tokens:
            if not cache_miss_tokens:
                cache_miss_tokens = max(0, prompt_tokens - cache_hit_tokens)
            cost = (
                cache_hit_tokens * pricing.get("cache_hit", pricing["prompt"]) / 1_000_000
                + cache_miss_tokens * pricing.get("cache_miss", pricing["prompt"]) / 1_000_000
                + completion_tokens * pricing["completion"] / 1_000_000
            )
        else:
            cost = (
                prompt_tokens * pricing["prompt"] / 1_000_000
                + completion_tokens * pricing["completion"] / 1_000_000
            )

        rec = UsageRecord(
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            total_tokens=prompt_tokens + completion_tokens,
            cost_usd=cost,
            timestamp=now,
            session_id=session_id,
            call_type=call_type,
            cache_hit_tokens=cache_hit_tokens,
            cache_miss_tokens=cache_miss_tokens,
        )

        with self._lock:
            self._records.append(rec)
            self._record_count_since_persist += 1

            if (
                self.persist_path
                and self._record_count_since_persist >= self.persist_interval
            ):
                self._persist_records()
                self._record_count_since_persist = 0

        return rec

    def record_from_usage(
        self,
        model: str,
        usage: dict[str, Any],
        session_id: str = "",
        call_type: str = "chat",
    ) -> UsageRecord | None:
        """Record from an LLMResponse.usage dict.

        Args:
            model: Model identifier.
            usage: Usage dict with prompt_tokens, completion_tokens, total_tokens.
            session_id: Optional session ID.
            call_type: Type of call.

        Returns:
            UsageRecord or None if usage dict is empty/invalid.
        """
        if not usage:
            return None

        prompt_tokens = usage.get("prompt_tokens", 0)
        completion_tokens = usage.get("completion_tokens", 0)
        if prompt_tokens == 0 and completion_tokens == 0:
            return None
        cache_hit = int(
            usage.get("prompt_cache_hit_tokens", usage.get("cache_hit_tokens", 0)) or 0
        )
        cache_miss = int(
            usage.get("prompt_cache_miss_tokens", usage.get("cache_miss_tokens", 0)) or 0
        )
        if not cache_hit and not cache_miss:
            details = usage.get("prompt_tokens_details")
            if isinstance(details, dict):
                cached = int(details.get("cached_tokens", 0) or 0)
                if cached:
                    cache_hit = min(cached, int(prompt_tokens))
                    cache_miss = max(0, int(prompt_tokens) - cache_hit)
        return self.record(
            model=model,
            prompt_tokens=prompt_tokens,
            completion_tokens=completion_tokens,
            session_id=session_id,
            call_type=call_type,
            cache_hit_tokens=cache_hit,
            cache_miss_tokens=cache_miss,
        )

    def summary(
        self,
        since: float | None = None,
        until: float | None = None,
        session_id: str | None = None,
    ) -> CostSummary:
        """Get a cost summary, optionally filtered by time or session.

        Args:
            since: Unix timestamp start (inclusive).
            until: Unix timestamp end (inclusive).
            session_id: Filter to a specific session.

        Returns:
            CostSummary with totals and breakdowns.
        """
        with self._lock:
            records = list(self._records)

        # Filter
        if since is not None:
            records = [r for r in records if r.timestamp >= since]
        if until is not None:
            records = [r for r in records if r.timestamp <= until]
        if session_id is not None:
            records = [r for r in records if r.session_id == session_id]

        if not records:
            return CostSummary(
                period_start=since or 0.0,
                period_end=until or time.time(),
            )

        # Aggregate
        total_calls = len(records)
        total_prompt = sum(r.prompt_tokens for r in records)
        total_completion = sum(r.completion_tokens for r in records)
        total_tokens = sum(r.total_tokens for r in records)
        total_cost = sum(r.cost_usd for r in records)
        total_hit = sum(int(r.cache_hit_tokens or 0) for r in records)
        total_miss = sum(int(r.cache_miss_tokens or 0) for r in records)
        cache_denom = total_hit + total_miss

        # By model
        by_model: dict[str, dict[str, Any]] = {}
        for r in records:
            if r.model not in by_model:
                by_model[r.model] = {
                    "calls": 0, "prompt_tokens": 0,
                    "completion_tokens": 0, "total_tokens": 0,
                    "cost_usd": 0.0, "cache_hit_tokens": 0, "cache_miss_tokens": 0,
                }
            m = by_model[r.model]
            m["calls"] += 1
            m["prompt_tokens"] += r.prompt_tokens
            m["completion_tokens"] += r.completion_tokens
            m["total_tokens"] += r.total_tokens
            m["cost_usd"] += r.cost_usd
            m["cache_hit_tokens"] += int(r.cache_hit_tokens or 0)
            m["cache_miss_tokens"] += int(r.cache_miss_tokens or 0)

        # By session
        by_session: dict[str, dict[str, Any]] = {}
        for r in records:
            if not r.session_id:
                continue
            if r.session_id not in by_session:
                by_session[r.session_id] = {
                    "calls": 0, "total_tokens": 0, "cost_usd": 0.0,
                }
            s = by_session[r.session_id]
            s["calls"] += 1
            s["total_tokens"] += r.total_tokens
            s["cost_usd"] += r.cost_usd

        return CostSummary(
            total_calls=total_calls,
            total_prompt_tokens=total_prompt,
            total_completion_tokens=total_completion,
            total_tokens=total_tokens,
            total_cost_usd=round(total_cost, 6),
            cache_hit_tokens=total_hit,
            cache_miss_tokens=total_miss,
            cache_hit_rate=round(total_hit / cache_denom, 4) if cache_denom else 0.0,
            by_model=by_model,
            by_session=by_session,
            period_start=records[0].timestamp,
            period_end=records[-1].timestamp,
        )

    def get_session_cost(self, session_id: str) -> float:
        """Get total cost for a specific session."""
        s = self.summary(session_id=session_id)
        return s.total_cost_usd

    @property
    def total_cost(self) -> float:
        """Get total accumulated cost across all calls."""
        with self._lock:
            return round(sum(r.cost_usd for r in self._records), 6)

    @property
    def total_calls(self) -> int:
        """Get total number of recorded calls."""
        with self._lock:
            return len(self._records)

    def reset(self) -> None:
        """Clear all records."""
        with self._lock:
            self._records.clear()
            self._record_count_since_persist = 0
            self._persisted_count = 0
            if self.persist_path:
                try:
                    self.persist_path.unlink(missing_ok=True)
                except OSError:
                    pass

    # ------------------------------------------------------------------
    # Persistence
    # ------------------------------------------------------------------

    def _persist_records(self) -> None:
        """Append new records to the persist file."""
        if not self.persist_path:
            return
        try:
            self.persist_path.parent.mkdir(parents=True, exist_ok=True)
            with open(self.persist_path, "a") as f:
                for rec in self._records[self._persisted_count:]:
                    f.write(json.dumps({
                        "model": rec.model,
                        "prompt_tokens": rec.prompt_tokens,
                        "completion_tokens": rec.completion_tokens,
                        "total_tokens": rec.total_tokens,
                        "cost_usd": rec.cost_usd,
                        "timestamp": rec.timestamp,
                        "session_id": rec.session_id,
                        "call_type": rec.call_type,
                        "cache_hit_tokens": rec.cache_hit_tokens,
                        "cache_miss_tokens": rec.cache_miss_tokens,
                    }) + "\n")
                self._persisted_count = len(self._records)
        except Exception as exc:
            logger.error("CostTracker: persist failed: %s", exc)

    def _load_records(self) -> None:
        """Load records from the persist file."""
        if not self.persist_path or not self.persist_path.exists():
            return
        try:
            loaded: list[UsageRecord] = []
            with open(self.persist_path) as f:
                for line in f:
                    line = line.strip()
                    if not line:
                        continue
                    data = json.loads(line)
                    loaded.append(UsageRecord(
                        model=data["model"],
                        prompt_tokens=data["prompt_tokens"],
                        completion_tokens=data["completion_tokens"],
                        total_tokens=data["total_tokens"],
                        cost_usd=data["cost_usd"],
                        timestamp=data["timestamp"],
                        session_id=data.get("session_id", ""),
                        call_type=data.get("call_type", "chat"),
                        cache_hit_tokens=int(data.get("cache_hit_tokens", 0) or 0),
                        cache_miss_tokens=int(data.get("cache_miss_tokens", 0) or 0),
                    ))
            with self._lock:
                self._records = loaded
                self._persisted_count = len(loaded)
            logger.info("CostTracker: loaded %d records from %s", len(loaded), self.persist_path)
        except Exception as exc:
            logger.error("CostTracker: load failed: %s", exc)


# ----------------------------------------------------------------------
# Global instance
# ----------------------------------------------------------------------
_default_tracker: CostTracker | None = None


def get_cost_tracker() -> CostTracker:
    """Get the global CostTracker instance (lazy-init, persisted by default)."""
    global _default_tracker
    if _default_tracker is None:
        persist: str | Path | None = None
        raw = os.environ.get("ENTELECHY_COST_PERSIST_PATH")
        if raw is not None:
            if raw.strip() and raw.strip().lower() not in {"0", "off", "false", "none"}:
                persist = raw
        else:
            try:
                from entelechy.config import get_config_dir

                persist = get_config_dir() / "cost_usage.jsonl"
            except Exception:  # noqa: BLE001
                persist = None
        _default_tracker = CostTracker(persist_path=persist, persist_interval=1)
    return _default_tracker
