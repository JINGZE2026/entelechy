"""C12: 检索缓存 —— web_search / web_fetch 的进程内 TTL 缓存。

相同查询/URL 在 TTL 内直接复用上次成功结果（返回 ``cached: true``），
减少重复联网耗时与上游限流；通过环境变量控制：
- ``ENTELECHY_SEARCH_CACHE=0`` 关闭缓存（默认开启）
- ``ENTELECHY_SEARCH_CACHE_TTL=1800`` 设置 TTL 秒数
"""
from __future__ import annotations

import copy
import hashlib
import json
import logging
import os
import threading
import time
from typing import Any, Awaitable, Callable

logger = logging.getLogger(__name__)

_MAX_ENTRIES = 256
_CACHE: dict[str, tuple[float, Any]] = {}
_LOCK = threading.Lock()
STATS: dict[str, int] = {"hits": 0, "misses": 0, "stores": 0, "evictions": 0}


def cache_enabled() -> bool:
    return os.getenv("ENTELECHY_SEARCH_CACHE", "1").strip().lower() not in {
        "0", "off", "false", "no", "disable", "disabled",
    }


def cache_ttl() -> float:
    try:
        return max(0.0, float(os.getenv("ENTELECHY_SEARCH_CACHE_TTL", "1800") or 1800))
    except (TypeError, ValueError):
        return 1800.0


def _make_key(namespace: str, payload: Any) -> str:
    blob = json.dumps(payload, sort_keys=True, ensure_ascii=False, default=str)
    digest = hashlib.sha256(blob.encode("utf-8")).hexdigest()[:32]
    return f"{namespace}:{digest}"


def cache_get(namespace: str, payload: Any, *, now: float | None = None) -> Any | None:
    if not cache_enabled():
        return None
    key = _make_key(namespace, payload)
    current = now if now is not None else time.time()
    with _LOCK:
        entry = _CACHE.get(key)
        if entry is None:
            STATS["misses"] += 1
            return None
        expires_at, value = entry
        if expires_at <= current:
            _CACHE.pop(key, None)
            STATS["misses"] += 1
            return None
        STATS["hits"] += 1
        return copy.deepcopy(value)


def cache_put(namespace: str, payload: Any, value: Any, *, ttl: float | None = None) -> None:
    if not cache_enabled():
        return
    ttl_seconds = cache_ttl() if ttl is None else max(0.0, float(ttl))
    if ttl_seconds <= 0:
        return
    key = _make_key(namespace, payload)
    now = time.time()
    with _LOCK:
        if len(_CACHE) >= _MAX_ENTRIES and key not in _CACHE:
            # 淘汰最早过期的一项。
            oldest = min(_CACHE.items(), key=lambda kv: kv[1][0])[0]
            _CACHE.pop(oldest, None)
            STATS["evictions"] += 1
        _CACHE[key] = (now + ttl_seconds, copy.deepcopy(value))
        STATS["stores"] += 1


def clear_cache() -> int:
    with _LOCK:
        count = len(_CACHE)
        _CACHE.clear()
    return count


def cache_stats() -> dict[str, Any]:
    with _LOCK:
        size = len(_CACHE)
    return {"enabled": cache_enabled(), "ttl_s": cache_ttl(), "entries": size, **dict(STATS)}


def _cacheable(result: Any, namespace: str) -> bool:
    if not isinstance(result, dict):
        return False
    if result.get("error"):
        return False
    if result.get("success") is False:
        return False
    if namespace == "web_search":
        return bool(result.get("results"))
    if namespace == "web_fetch":
        return bool(result.get("content"))
    return True


async def cached_call(
    namespace: str,
    payload: Any,
    fn: Callable[[], Awaitable[dict[str, Any]]],
    *,
    ttl: float | None = None,
) -> dict[str, Any]:
    """Run *fn* through the TTL cache (successful non-empty results only)."""
    cached = cache_get(namespace, payload)
    if isinstance(cached, dict):
        cached["cached"] = True
        return cached
    result = await fn()
    if _cacheable(result, namespace):
        cache_put(namespace, payload, result, ttl=ttl)
    return result
