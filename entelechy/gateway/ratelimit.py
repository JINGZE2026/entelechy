"""Rate limiting for Gateway inbound messages.

Prevents abuse by limiting how many messages a user or platform can
send within a time window.  Uses a sliding-window counter approach
that requires no external dependencies (pure in-memory).

Rate limits are checked *after* middleware but *before* agent dispatch.

Usage::

    from entelechy.gateway.ratelimit import RateLimiter

    limiter = RateLimiter()
    limiter.set_limit("feishu", max_requests=30, window_seconds=60)
    limiter.set_limit("default", max_requests=10, window_seconds=60)

    if not limiter.allow("feishu", "user_123"):
        # reject the message
"""

from __future__ import annotations

import logging
import time
from collections import defaultdict
from dataclasses import dataclass, field

logger = logging.getLogger(__name__)


@dataclass
class RateLimitConfig:
    """Configuration for a single rate limit bucket."""

    max_requests: int = 30
    window_seconds: float = 60.0
    max_platform_requests: int = 0  # 0 = same as max_requests (backward compat)


@dataclass
class _Bucket:
    """Internal sliding-window counter for one (scope, key) pair."""

    timestamps: list[float] = field(default_factory=list)

    def prune(self, window_seconds: float, now: float) -> None:
        """Remove timestamps outside the sliding window."""
        cutoff = now - window_seconds
        self.timestamps = [t for t in self.timestamps if t > cutoff]

    def count(self, now: float) -> int:
        """Return the number of requests in the current window."""
        return len(self.timestamps)

    def record(self, timestamp: float) -> None:
        """Add a timestamp to the bucket."""
        self.timestamps.append(timestamp)


class RateLimiter:
    """Sliding-window rate limiter.

    Supports per-platform and per-user limits.  A ``default`` config
    applies when no platform-specific limit is set.

    The limiter is fully in-memory.  For multi-process deployments,
    replace with a Redis-backed implementation.
    """

    def __init__(self) -> None:
        self._configs: dict[str, RateLimitConfig] = {}
        self._platform_buckets: dict[str, _Bucket] = defaultdict(_Bucket)
        self._user_buckets: dict[str, _Bucket] = defaultdict(_Bucket)

    def set_limit(
        self,
        platform: str,
        max_requests: int = 30,
        window_seconds: float = 60.0,
        max_platform_requests: int = 0,
    ) -> None:
        """Set rate limit for a platform (use ``"default"`` for fallback).

        Args:
            max_requests: Per-user request limit within the window.
            max_platform_requests: Aggregate limit across all users on this
                platform.  0 means use ``max_requests`` (backward compat).
        """
        self._configs[platform] = RateLimitConfig(
            max_requests=max_requests,
            window_seconds=window_seconds,
            max_platform_requests=max_platform_requests or max_requests,
        )
        logger.info(
            "Rate limit set for '%s': %d user / %d platform / %.0fs",
            platform, max_requests, max_platform_requests or max_requests, window_seconds,
        )

    def remove_limit(self, platform: str) -> None:
        """Remove rate limit for a platform."""
        self._configs.pop(platform, None)

    def _get_config(self, platform: str) -> RateLimitConfig:
        """Get rate limit config, falling back to ``default``."""
        if platform in self._configs:
            return self._configs[platform]
        return self._configs.get("default", RateLimitConfig())

    def _platform_key(self, platform: str) -> str:
        return f"plat:{platform}"

    def _user_key(self, platform: str, user_id: str) -> str:
        return f"user:{platform}:{user_id}"

    def allow(self, platform: str, user_id: str) -> bool:
        """Check if a message from this user on this platform is allowed.

        Both the per-platform aggregate and per-user limits are checked.
        Returns ``True`` if the message is allowed, ``False`` if either
        limit is exceeded.
        """
        now = time.time()
        config = self._get_config(platform)
        platform_limit = config.max_platform_requests or config.max_requests

        # Check per-platform aggregate
        plat_key = self._platform_key(platform)
        plat_bucket = self._platform_buckets[plat_key]
        plat_bucket.prune(config.window_seconds, now)
        if plat_bucket.count(now) >= platform_limit:
            logger.warning(
                "Rate limit exceeded: platform %s (%d/%.0fs)",
                platform, platform_limit, config.window_seconds,
            )
            return False

        # Check per-user on this platform
        user_key = self._user_key(platform, user_id)
        user_bucket = self._user_buckets[user_key]
        user_bucket.prune(config.window_seconds, now)
        if user_bucket.count(now) >= config.max_requests:
            logger.warning(
                "Rate limit exceeded: user %s on %s (%d/%.0fs)",
                user_id, platform, config.max_requests, config.window_seconds,
            )
            return False

        return True

    def record(self, platform: str, user_id: str) -> None:
        """Record a message for rate limiting purposes.

        Call this *after* ``allow()`` returns True, before dispatching.
        """
        now = time.time()
        plat_key = self._platform_key(platform)
        self._platform_buckets[plat_key].record(now)
        user_key = self._user_key(platform, user_id)
        self._user_buckets[user_key].record(now)

    def check_and_record(self, platform: str, user_id: str) -> bool:
        """Convenience: check + record in one call.  Returns allow result."""
        if self.allow(platform, user_id):
            self.record(platform, user_id)
            return True
        return False

    def reset(self, platform: str | None = None, user_id: str | None = None) -> None:
        """Reset rate limit counters.

        - No args: reset everything.
        - platform only: reset all user buckets for that platform + platform bucket.
        - platform + user_id: reset that specific user bucket.
        """
        if platform is None:
            self._platform_buckets.clear()
            self._user_buckets.clear()
            return

        plat_key = self._platform_key(platform)
        self._platform_buckets.pop(plat_key, None)

        if user_id:
            user_key = self._user_key(platform, user_id)
            self._user_buckets.pop(user_key, None)
        else:
            prefix = f"user:{platform}:"
            keys_to_remove = [k for k in self._user_buckets if k.startswith(prefix)]
            for k in keys_to_remove:
                del self._user_buckets[k]

    def get_usage(self, platform: str, user_id: str) -> dict[str, int]:
        """Return current usage stats for a user on a platform."""
        now = time.time()
        config = self._get_config(platform)
        platform_limit = config.max_platform_requests or config.max_requests

        plat_key = self._platform_key(platform)
        plat_bucket = self._platform_buckets[plat_key]
        plat_bucket.prune(config.window_seconds, now)

        user_key = self._user_key(platform, user_id)
        user_bucket = self._user_buckets[user_key]
        user_bucket.prune(config.window_seconds, now)

        return {
            "platform_count": plat_bucket.count(now),
            "platform_limit": platform_limit,
            "user_count": user_bucket.count(now),
            "user_limit": config.max_requests,
            "window_seconds": config.window_seconds,
        }
