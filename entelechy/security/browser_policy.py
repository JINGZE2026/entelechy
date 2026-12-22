"""Single source of truth for browser policy shared by UI settings and Agent tools.

Stored as JSON in the config dir (override with ``ENTELECHY_BROWSER_POLICY_PATH``).
The UI keeps a localStorage cache for instant startup and syncs through the
``/browser/policy`` API; Agent browser tools and the backend browser engine read
the same file so the policy cannot be bypassed by calling tools directly.
"""
from __future__ import annotations

import json
import os
import re
from pathlib import Path
from typing import Any
from urllib.parse import urlparse

DEFAULT_POLICY: dict[str, str] = {
    "homepage": "",
    "searchEngine": "bing",
    "permission": "ask",
    "allowDomains": "",
    "blockDomains": "",
}
_SEARCH_ENGINES = {"bing", "baidu", "google"}
_PERMISSIONS = {"ask", "read_only", "allow"}
_INTERACTIVE_ACTIONS = {"click", "fill", "type", "press", "key", "submit"}
_MAX_FIELD_CHARS = 4000


def policy_path() -> Path:
    override = os.environ.get("ENTELECHY_BROWSER_POLICY_PATH")
    if override:
        return Path(override).expanduser()
    from entelechy.config import get_config_dir

    return get_config_dir() / "browser_policy.json"


def _text(data: dict[str, Any], key: str) -> str:
    value = data.get(key, "")
    if isinstance(value, str):
        return value[:_MAX_FIELD_CHARS]
    return ""


def normalize_policy(data: dict[str, Any] | None) -> dict[str, str]:
    """Clamp untrusted input to the supported schema (same rules as the UI)."""
    payload = data if isinstance(data, dict) else {}
    engine = payload.get("searchEngine", "bing")
    permission = payload.get("permission", "ask")
    return {
        "homepage": _text(payload, "homepage"),
        "searchEngine": engine if engine in _SEARCH_ENGINES else "bing",
        "permission": permission if permission in _PERMISSIONS else "ask",
        "allowDomains": _text(payload, "allowDomains"),
        "blockDomains": _text(payload, "blockDomains"),
    }


def get_browser_policy(*, include_meta: bool = False) -> dict[str, Any]:
    path = policy_path()
    configured = False
    policy = dict(DEFAULT_POLICY)
    if path.is_file():
        try:
            stored = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(stored, dict):
                policy = normalize_policy(stored)
                configured = True
        except (OSError, ValueError):
            configured = False
    result: dict[str, Any] = dict(policy)
    if include_meta:
        result["configured"] = configured
    return result


def save_browser_policy(data: dict[str, Any]) -> dict[str, str]:
    policy = normalize_policy(data)
    path = policy_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(policy, ensure_ascii=False, indent=2), encoding="utf-8")
    return policy


def parse_domain_list(value: str) -> list[str]:
    parts = re.split(r"[\s,，]+", value or "")
    domains: list[str] = []
    for part in parts:
        host = part.strip().lower().removeprefix("www.")
        if host:
            domains.append(host)
    return domains


def _domain_matches(host: str, domain: str) -> bool:
    return host == domain or host.endswith("." + domain)


def check_browser_url(url: str, policy: dict[str, Any] | None = None) -> str | None:
    """Return an error message when the URL is disallowed by policy, else None."""
    policy = policy if policy is not None else get_browser_policy()
    try:
        parsed = urlparse((url or "").strip())
        host = (parsed.hostname or "").lower().removeprefix("www.")
    except ValueError:
        return "无效的网址"
    if parsed.scheme not in {"http", "https"} or not host:
        return "浏览器仅允许访问 http/https 网址"
    blocked = parse_domain_list(str(policy.get("blockDomains") or ""))
    if any(_domain_matches(host, domain) for domain in blocked):
        return f"域名 {host} 在浏览器阻止列表中"
    allow = parse_domain_list(str(policy.get("allowDomains") or ""))
    if allow and not any(_domain_matches(host, domain) for domain in allow):
        return f"域名 {host} 不在浏览器允许列表中"
    return None


def browser_permission_blocked(action: str, policy: dict[str, Any] | None = None) -> str | None:
    """Return an error when ``read_only`` permission forbids the interaction."""
    policy = policy if policy is not None else get_browser_policy()
    if str(policy.get("permission") or "ask") == "read_only" and (action or "").lower() in _INTERACTIVE_ACTIONS:
        return "浏览器权限为只读，已拦截交互操作"
    return None
