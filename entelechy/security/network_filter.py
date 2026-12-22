"""Network egress filtering for Agent outbound requests.

Provides domain-level allowlist/blocklist for controlling which domains
the Agent can access. Integrates with the Sandbox for Docker and subprocess
modes, and can be used standalone to filter httpx/aiohttp requests.

Filtering modes:
- ALLOW_ALL: No filtering (development mode)
- ALLOWLIST: Only whitelisted domains allowed
- BLOCKLIST: All domains allowed except blacklisted ones
- DENY_ALL: No outbound network access
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any
from urllib.parse import urlparse

logger = logging.getLogger(__name__)


class NetworkPolicy(Enum):
    """Network access policy."""
    DENY_ALL = "deny_all"           # No network access
    ALLOWLIST = "allowlist"         # Only whitelisted domains
    BLOCKLIST = "blocklist"         # All except blacklisted
    ALLOW_ALL = "allow_all"         # Full network access (dangerous)


class DomainCategory(Enum):
    """Pre-defined domain categories for easy configuration."""
    PYPI = "pypi"                   # Python package repositories
    NPM = "npm"                     # Node package repositories
    GITHUB = "github"               # GitHub API and repos
    DOCS = "docs"                   # Documentation sites
    SEARCH = "search"               # Search engines
    AI_PROVIDERS = "ai_providers"   # LLM API endpoints
    SOCIAL = "social"               # Social media (usually blocked)
    GAMBLING = "gambling"           # Gambling (always blocked)
    MALWARE = "malware"             # Known malware domains (always blocked)


# Pre-defined domain sets
_DOMAIN_CATEGORIES: dict[DomainCategory, list[str]] = {
    DomainCategory.PYPI: [
        "pypi.org",
        "files.pythonhosted.org",
        "pypi.python.org",
    ],
    DomainCategory.NPM: [
        "npmjs.org",
        "registry.npmjs.org",
    ],
    DomainCategory.GITHUB: [
        "github.com",
        "api.github.com",
        "raw.githubusercontent.com",
        "gist.github.com",
        "codeload.github.com",
    ],
    DomainCategory.DOCS: [
        "readthedocs.io",
        "docs.python.org",
        "developer.mozilla.org",
        "stackoverflow.com",
    ],
    DomainCategory.SEARCH: [
        "api.duckduckgo.com",
        "html.duckduckgo.com",
        "lite.duckduckgo.com",
        "www.google.com",
        "www.bing.com",
    ],
    DomainCategory.AI_PROVIDERS: [
        "api.openai.com",
        "api.anthropic.com",
        "generativelanguage.googleapis.com",
        "api.deepseek.com",
    ],
    DomainCategory.SOCIAL: [
        "twitter.com",
        "x.com",
        "facebook.com",
        "www.facebook.com",
        "instagram.com",
        "www.instagram.com",
        "tiktok.com",
        "www.tiktok.com",
    ],
    DomainCategory.GAMBLING: [
        "bet365.com",
        "pokerstars.com",
        "888casino.com",
    ],
    DomainCategory.MALWARE: [
        # Placeholder — in production, integrate with threat intelligence feeds
    ],
}

# Always-blocked domains (union of gambling + malware + known data exfil)
_ALWAYS_BLOCKED: set[str] = set()
for cat in (DomainCategory.GAMBLING, DomainCategory.MALWARE):
    _ALWAYS_BLOCKED.update(_DOMAIN_CATEGORIES.get(cat, []))


@dataclass
class FilterResult:
    """Result of a network filter check."""
    allowed: bool
    domain: str
    reason: str = ""
    category: str = ""


class NetworkFilter:
    """Domain-level network egress filter.

    Usage:
        nf = NetworkFilter(policy=NetworkPolicy.ALLOWLIST)
        nf.add_categories(DomainCategory.PYPI, DomainCategory.GITHUB)
        nf.add_domains("api.openai.com")

        if nf.check("https://api.github.com/repos").allowed:
            # proceed with request
    """

    def __init__(
        self,
        policy: NetworkPolicy = NetworkPolicy.ALLOWLIST,
        allowlist: list[str] | None = None,
        blocklist: list[str] | None = None,
        extra_blocked: list[str] | None = None,
        log_blocks: bool = True,
    ) -> None:
        self.policy = policy
        self._allowlist: set[str] = set(allowlist or [])
        self._blocklist: set[str] = set(blocklist or [])
        self._extra_blocked: set[str] = set(extra_blocked or [])
        self._log_blocks = log_blocks

        # Always add the permanent blocklist
        self._blocklist.update(_ALWAYS_BLOCKED)

    # ------------------------------------------------------------------
    # Domain management
    # ------------------------------------------------------------------

    def add_domains(self, *domains: str) -> None:
        """Add one or more domains to the allowlist."""
        self._allowlist.update(domains)

    def remove_domains(self, *domains: str) -> None:
        """Remove domains from the allowlist."""
        self._allowlist.difference_update(domains)

    def block_domains(self, *domains: str) -> None:
        """Add domains to the blocklist."""
        self._blocklist.update(domains)

    def unblock_domains(self, *domains: str) -> None:
        """Remove domains from the blocklist (except always-blocked)."""
        self._blocklist.difference_update(domains)

    def add_categories(self, *categories: DomainCategory) -> None:
        """Add all domains from pre-defined categories to the allowlist."""
        for cat in categories:
            domains = _DOMAIN_CATEGORIES.get(cat, [])
            self._allowlist.update(domains)

    def block_categories(self, *categories: DomainCategory) -> None:
        """Add all domains from pre-defined categories to the blocklist."""
        for cat in categories:
            domains = _DOMAIN_CATEGORIES.get(cat, [])
            self._blocklist.update(domains)

    # ------------------------------------------------------------------
    # Filtering
    # ------------------------------------------------------------------

    def check(self, url_or_domain: str) -> FilterResult:
        """Check if a URL or domain is allowed.

        Args:
            url_or_domain: Full URL or just the domain name.

        Returns:
            FilterResult with allowed=True/False and reason.
        """
        if self.policy == NetworkPolicy.ALLOW_ALL:
            return FilterResult(allowed=True, domain=url_or_domain, reason="ALLOW_ALL policy")

        # Extract domain from URL
        domain = self._extract_domain(url_or_domain)

        # Always-blocked check (regardless of policy)
        if domain in self._extra_blocked or self._is_always_blocked(domain):
            if self._log_blocks:
                logger.warning("NetworkFilter: BLOCKED (always-blocked) %s", domain)
            return FilterResult(
                allowed=False, domain=domain,
                reason="Domain is in the permanent blocklist", category="always_blocked",
            )

        if self.policy == NetworkPolicy.DENY_ALL:
            if self._log_blocks:
                logger.warning("NetworkFilter: BLOCKED (DENY_ALL) %s", domain)
            return FilterResult(
                allowed=False, domain=domain,
                reason="DENY_ALL policy — no network access", category="policy",
            )

        if self.policy == NetworkPolicy.ALLOWLIST:
            if self._is_in_set(domain, self._allowlist):
                return FilterResult(
                    allowed=True, domain=domain,
                    reason="Domain is in allowlist", category="allowlist",
                )
            if self._log_blocks:
                logger.warning("NetworkFilter: BLOCKED (not in allowlist) %s", domain)
            return FilterResult(
                allowed=False, domain=domain,
                reason="Domain not in allowlist", category="allowlist",
            )

        if self.policy == NetworkPolicy.BLOCKLIST:
            if self._is_in_set(domain, self._blocklist):
                if self._log_blocks:
                    logger.warning("NetworkFilter: BLOCKED (in blocklist) %s", domain)
                return FilterResult(
                    allowed=False, domain=domain,
                    reason="Domain is in blocklist", category="blocklist",
                )
            return FilterResult(
                allowed=True, domain=domain,
                reason="Domain not in blocklist", category="blocklist",
            )

        # Shouldn't reach here
        return FilterResult(allowed=False, domain=domain, reason="Unknown policy")

    def check_url(self, url: str) -> FilterResult:
        """Alias for check() — explicit URL checking."""
        return self.check(url)

    # ------------------------------------------------------------------
    # Bulk operations
    # ------------------------------------------------------------------

    @property
    def allowlist_domains(self) -> list[str]:
        """Return sorted list of allowed domains."""
        return sorted(self._allowlist)

    @property
    def blocklist_domains(self) -> list[str]:
        """Return sorted list of blocked domains (excluding always-blocked)."""
        return sorted(self._blocklist - _ALWAYS_BLOCKED)

    @property
    def always_blocked_domains(self) -> list[str]:
        """Return sorted list of permanently blocked domains."""
        return sorted(_ALWAYS_BLOCKED)

    def get_config(self) -> dict[str, Any]:
        """Return current filter configuration as a dict."""
        return {
            "policy": self.policy.value,
            "allowlist_count": len(self._allowlist),
            "blocklist_count": len(self._blocklist),
            "always_blocked_count": len(_ALWAYS_BLOCKED),
        }

    # ------------------------------------------------------------------
    # Internal helpers
    # ------------------------------------------------------------------

    @staticmethod
    def _extract_domain(url_or_domain: str) -> str:
        """Extract domain from a URL string, or return as-is if already a domain."""
        if "://" in url_or_domain:
            try:
                parsed = urlparse(url_or_domain)
                return parsed.hostname or url_or_domain
            except Exception:
                return url_or_domain
        # Strip leading dots, wildcards, paths
        domain = url_or_domain.strip().lstrip(".")
        if "/" in domain:
            domain = domain.split("/")[0]
        return domain.lower()

    @staticmethod
    def _is_in_set(domain: str, domain_set: set[str]) -> bool:
        """Check if a domain matches any entry in the set.

        Supports:
        - Exact match: "api.github.com" matches "api.github.com"
        - Wildcard suffix: ".github.com" matches any subdomain of github.com
        - Root domain: "github.com" matches "github.com" and "*.github.com"
        """
        domain = domain.lower()
        for entry in domain_set:
            entry = entry.lower()
            if domain == entry:
                return True
            # Wildcard suffix match: .github.com matches api.github.com
            if entry.startswith(".") and domain.endswith(entry):
                return True
            # Root domain match: github.com matches api.github.com
            if not entry.startswith(".") and domain.endswith("." + entry):
                return True
        return False

    @staticmethod
    def _is_always_blocked(domain: str) -> bool:
        """Check if domain is in the permanent blocklist."""
        return NetworkFilter._is_in_set(domain, _ALWAYS_BLOCKED)


# ----------------------------------------------------------------------
# Global instance for easy import
# ----------------------------------------------------------------------
_default_filter: NetworkFilter | None = None


def get_network_filter() -> NetworkFilter:
    """Get the global NetworkFilter instance (lazy-init with sensible defaults)."""
    global _default_filter
    if _default_filter is None:
        nf = NetworkFilter(policy=NetworkPolicy.ALLOWLIST)
        nf.add_categories(
            DomainCategory.PYPI,
            DomainCategory.NPM,
            DomainCategory.GITHUB,
            DomainCategory.DOCS,
            DomainCategory.SEARCH,
            DomainCategory.AI_PROVIDERS,
        )
        _default_filter = nf
    return _default_filter
