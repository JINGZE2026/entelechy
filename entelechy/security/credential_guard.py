"""Credential leak detection and redaction for LLM outputs.

Scans text content for accidentally exposed API keys, tokens, passwords,
and other sensitive credentials. Provides both detection (alert) and
redaction (mask) capabilities.

Pattern categories:
- API Keys: OpenAI, Anthropic, AWS, Google, Azure, GitHub, Stripe, generic sk-*
- Bearer Tokens: Authorization: Bearer xxx
- Connection Strings: mongodb://, postgres://, mysql:// with embedded passwords
- Private Keys: -----BEGIN RSA/EC/DSA PRIVATE KEY-----
- Generic Secrets: password=, secret=, token= assignments
- Platform Secrets: Feishu, WeCom, Slack, Telegram
"""
from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

logger = logging.getLogger(__name__)


class CredentialSeverity(Enum):
    """Severity level of a detected credential leak."""
    CRITICAL = "critical"   # Private keys, full API keys
    HIGH = "high"           # Bearer tokens, connection strings with passwords
    MEDIUM = "medium"       # Partial keys, generic secret assignments
    LOW = "low"             # Potential false positives (short tokens, etc.)


@dataclass
class CredentialMatch:
    """A single detected credential in text."""
    pattern_name: str
    severity: CredentialSeverity
    start: int
    end: int
    matched_text: str
    redacted_text: str


@dataclass
class ScanResult:
    """Result of scanning text for credentials."""
    has_leaks: bool
    matches: list[CredentialMatch] = field(default_factory=list)
    redacted_text: str = ""
    summary: str = ""

    @property
    def critical_count(self) -> int:
        return sum(1 for m in self.matches if m.severity == CredentialSeverity.CRITICAL)

    @property
    def high_count(self) -> int:
        return sum(1 for m in self.matches if m.severity == CredentialSeverity.HIGH)

    @property
    def total_count(self) -> int:
        return len(self.matches)


# ----------------------------------------------------------------------
# Credential patterns (ordered by specificity — more specific first)
# ----------------------------------------------------------------------

_CREDENTIAL_PATTERNS: list[tuple[str, re.Pattern, CredentialSeverity]] = [
    # --- Private keys ---
    (
        "RSA Private Key",
        re.compile(
            r"-----BEGIN\s+RSA\s+PRIVATE\s+KEY-----[\s\S]*?-----END\s+RSA\s+PRIVATE\s+KEY-----",
            re.IGNORECASE,
        ),
        CredentialSeverity.CRITICAL,
    ),
    (
        "EC Private Key",
        re.compile(
            r"-----BEGIN\s+EC\s+PRIVATE\s+KEY-----[\s\S]*?-----END\s+EC\s+PRIVATE\s+KEY-----",
            re.IGNORECASE,
        ),
        CredentialSeverity.CRITICAL,
    ),
    (
        "DSA Private Key",
        re.compile(
            r"-----BEGIN\s+DSA\s+PRIVATE\s+KEY-----[\s\S]*?-----END\s+DSA\s+PRIVATE\s+KEY-----",
            re.IGNORECASE,
        ),
        CredentialSeverity.CRITICAL,
    ),
    (
        "Any Private Key",
        re.compile(
            r"-----BEGIN\s+PRIVATE\s+KEY-----[\s\S]*?-----END\s+PRIVATE\s+KEY-----",
            re.IGNORECASE,
        ),
        CredentialSeverity.CRITICAL,
    ),
    # --- OpenAI API Keys ---
    (
        "OpenAI API Key",
        re.compile(r"sk-[a-zA-Z0-9]{20,}T3BlbkFJ[a-zA-Z0-9]{20,}"),
        CredentialSeverity.CRITICAL,
    ),
    (
        "OpenAI API Key (short)",
        re.compile(r"\bsk-[a-zA-Z0-9]{40,}\b"),
        CredentialSeverity.CRITICAL,
    ),
    # --- Anthropic API Keys ---
    (
        "Anthropic API Key",
        re.compile(r"\bsk-ant-api03-[a-zA-Z0-9\-]{80,}\b"),
        CredentialSeverity.CRITICAL,
    ),
    (
        "Anthropic API Key (alt)",
        re.compile(r"\bsk-ant-[a-zA-Z0-9\-]{20,}\b"),
        CredentialSeverity.CRITICAL,
    ),
    # --- AWS Keys ---
    (
        "AWS Access Key ID",
        re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
        CredentialSeverity.HIGH,
    ),
    (
        "AWS Secret Access Key",
        re.compile(
            r"(?i)aws[_\-]?secret[_\-]?access[_\-]?key\s*[=:]\s*['\"]?[A-Za-z0-9/+=]{40}['\"]?"
        ),
        CredentialSeverity.CRITICAL,
    ),
    # --- Google ---
    (
        "Google API Key",
        re.compile(r"\bAIza[0-9A-Za-z\-_]{35}\b"),
        CredentialSeverity.HIGH,
    ),
    (
        "Google OAuth Token",
        re.compile(r"\bya29\.[0-9A-Za-z\-_]+"),
        CredentialSeverity.HIGH,
    ),
    # --- Azure ---
    (
        "Azure Client Secret",
        re.compile(
            r"(?i)azure[_\-]?client[_\-]?secret\s*[=:]\s*['\"]?[A-Za-z0-9\-_.~]{34,}['\"]?"
        ),
        CredentialSeverity.CRITICAL,
    ),
    # --- Bearer Tokens ---
    (
        "Bearer Token",
        re.compile(r"(?i)\bBearer\s+[A-Za-z0-9\-_.~+/]+=*"),
        CredentialSeverity.HIGH,
    ),
    # --- Connection Strings with passwords ---
    (
        "MongoDB Connection String",
        re.compile(r"mongodb(\+srv)?://[^:\s]+:[^@\s]+@[^\s\"']+"),
        CredentialSeverity.HIGH,
    ),
    (
        "PostgreSQL Connection String",
        re.compile(r"postgres(ql)?://[^:\s]+:[^@\s]+@[^\s\"']+"),
        CredentialSeverity.HIGH,
    ),
    (
        "MySQL Connection String",
        re.compile(r"mysql://[^:\s]+:[^@\s]+@[^\s\"']+"),
        CredentialSeverity.HIGH,
    ),
    (
        "Redis Connection String",
        re.compile(r"redis://:[^@\s]+@[^\s\"']+"),
        CredentialSeverity.HIGH,
    ),
    # --- Generic secret assignments ---
    (
        "Password Assignment",
        re.compile(r"(?i)(?:password|passwd|pwd)\s*[=:]\s*['\"]?[^\s'\"]{8,}['\"]?"),
        CredentialSeverity.MEDIUM,
    ),
    (
        "Secret Assignment",
        re.compile(
            r"(?i)(?:secret[_\-]?key?|api[_\-]?key|auth[_\-]?token)\s*[=:]\s*['\"]?[^\s'\"]{8,}['\"]?"
        ),
        CredentialSeverity.MEDIUM,
    ),
    (
        "Token Assignment",
        re.compile(
            r"(?i)(?:access[_\-]?token|refresh[_\-]?token|auth[_\-]?token)\s*[=:]\s*['\"]?[^\s'\"]{8,}['\"]?"
        ),
        CredentialSeverity.MEDIUM,
    ),
    # --- GitHub Tokens ---
    (
        "GitHub Personal Access Token",
        re.compile(r"\bghp_[A-Za-z0-9]{36}\b"),
        CredentialSeverity.CRITICAL,
    ),
    (
        "GitHub OAuth Token",
        re.compile(r"\bgho_[A-Za-z0-9]{36}\b"),
        CredentialSeverity.HIGH,
    ),
    (
        "GitHub Fine-grained Token",
        re.compile(r"\bgithub_pat_[A-Za-z0-9_]{82}\b"),
        CredentialSeverity.CRITICAL,
    ),
    # --- Slack Tokens ---
    (
        "Slack Bot Token",
        re.compile(r"\bxoxb-[0-9]{10,13}-[0-9]{10,13}-[a-zA-Z0-9]{24}\b"),
        CredentialSeverity.HIGH,
    ),
    (
        "Slack User Token",
        re.compile(r"\bxoxp-[0-9]{10,13}-[0-9]{10,13}-[0-9]{10,13}-[a-zA-Z0-9]{24}\b"),
        CredentialSeverity.HIGH,
    ),
    # --- Stripe ---
    (
        "Stripe Secret Key",
        re.compile(r"\bsk_live_[0-9a-zA-Z]{24,}\b"),
        CredentialSeverity.CRITICAL,
    ),
    (
        "Stripe Restricted Key",
        re.compile(r"\brk_live_[0-9a-zA-Z]{24,}\b"),
        CredentialSeverity.HIGH,
    ),
    # --- Telegram Bot Token ---
    (
        "Telegram Bot Token",
        re.compile(r"\b[0-9]{8,10}:[a-zA-Z0-9_-]{35}\b"),
        CredentialSeverity.HIGH,
    ),
    # --- Feishu / Lark ---
    (
        "Feishu App Secret",
        re.compile(
            r"(?i)(?:feishu|lark)[_-]?app[_-]?secret\s*[=:]\s*['\"]?[a-zA-Z0-9]{20,}['\"]?"
        ),
        CredentialSeverity.HIGH,
    ),
    # --- WeCom ---
    (
        "WeCom Corp Secret",
        re.compile(
            r"(?i)(?:wecom|wechat[_-]?work)[_-]?corp[_-]?secret\s*[=:]\s*['\"]?[a-zA-Z0-9]{20,}['\"]?"
        ),
        CredentialSeverity.HIGH,
    ),
]

# Patterns for which we show partial match (first/last few chars) instead of full mask
_PARTIAL_REVEAL_PATTERNS = frozenset({
    "OpenAI API Key",
    "OpenAI API Key (short)",
    "Anthropic API Key",
    "Anthropic API Key (alt)",
    "GitHub Personal Access Token",
    "GitHub Fine-grained Token",
    "Stripe Secret Key",
})


def _redact_match(pattern_name: str, matched_text: str) -> str:
    """Generate a redacted version of the matched credential.

    For key-like patterns: show first 4 and last 4 chars.
    For connection strings: mask the password part.
    For private keys: show header only.
    For assignments: mask the value part.
    """
    # Private keys
    if "Private Key" in pattern_name:
        return "-----BEGIN [REDACTED PRIVATE KEY]-----"

    # Connection strings — mask password after ://user:
    if "Connection String" in pattern_name:
        return re.sub(
            r"(://[^:]+:)([^@]+)(@)",
            r"\1***\3",
            matched_text,
        )

    # Bearer token
    if pattern_name == "Bearer Token":
        parts = matched_text.split(" ", 1)
        if len(parts) == 2 and len(parts[1]) > 8:
            return f"Bearer {parts[1][:4]}...{parts[1][-4:]}"
        return "Bearer ***"

    # Key-like patterns — partial reveal
    if pattern_name in _PARTIAL_REVEAL_PATTERNS and len(matched_text) > 12:
        return f"{matched_text[:4]}...{matched_text[-4:]}"

    # Assignments — mask value
    if "Assignment" in pattern_name:
        return re.sub(
            r"([=:]\s*['\"]?)([^\s'\"]{4,})(['\"]?)",
            lambda m: f"{m.group(1)}***{m.group(3)}",
            matched_text,
        )

    # Default — full mask
    if len(matched_text) > 8:
        return f"{matched_text[:3]}***{matched_text[-3:]}"
    return "***"


class CredentialGuard:
    """Detect and redact leaked credentials in text content.

    Usage:
        guard = CredentialGuard()
        result = guard.scan(llm_output)
        if result.has_leaks:
            logger.warning("Credential leak detected: %s", result.summary)
            safe_output = result.redacted_text
    """

    def __init__(
        self,
        enabled: bool = True,
        auto_redact: bool = True,
        alert_on_detect: bool = True,
        min_severity: CredentialSeverity = CredentialSeverity.MEDIUM,
        extra_patterns: list[tuple[str, str, CredentialSeverity]] | None = None,
    ) -> None:
        self.enabled = enabled
        self.auto_redact = auto_redact
        self.alert_on_detect = alert_on_detect
        self.min_severity = min_severity

        # Build compiled pattern list
        self._patterns: list[tuple[str, re.Pattern, CredentialSeverity]] = list(
            _CREDENTIAL_PATTERNS
        )

        # Add custom patterns
        if extra_patterns:
            for name, pattern_str, severity in extra_patterns:
                self._patterns.append((name, re.compile(pattern_str), severity))

    def scan(self, text: str) -> ScanResult:
        """Scan text for credential leaks.

        Args:
            text: The text to scan (typically LLM output).

        Returns:
            ScanResult with matches, redacted text, and summary.
        """
        if not self.enabled or not text:
            return ScanResult(has_leaks=False, redacted_text=text)

        matches: list[CredentialMatch] = []

        for pattern_name, pattern, severity in self._patterns:
            # Skip patterns below minimum severity
            if self._severity_rank(severity) < self._severity_rank(self.min_severity):
                continue

            for m in pattern.finditer(text):
                matched_text = m.group(0)
                redacted = _redact_match(pattern_name, matched_text)
                matches.append(CredentialMatch(
                    pattern_name=pattern_name,
                    severity=severity,
                    start=m.start(),
                    end=m.end(),
                    matched_text=matched_text,
                    redacted_text=redacted,
                ))

        # Sort matches by position (reverse for safe replacement)
        matches.sort(key=lambda x: x.start, reverse=True)

        # Build redacted text
        redacted_text = text
        if self.auto_redact and matches:
            for match in matches:
                redacted_text = (
                    redacted_text[:match.start]
                    + match.redacted_text
                    + redacted_text[match.end:]
                )

        # Re-sort matches by position for summary
        matches.sort(key=lambda x: x.start)

        summary = ""
        if matches:
            counts: dict[str, int] = {}
            for m in matches:
                counts[m.pattern_name] = counts.get(m.pattern_name, 0) + 1
            parts = [f"{name} x{count}" for name, count in counts.items()]
            summary = f"Detected {len(matches)} credential(s): {', '.join(parts)}"

            if self.alert_on_detect:
                logger.warning("CredentialGuard: %s", summary)

        return ScanResult(
            has_leaks=len(matches) > 0,
            matches=matches,
            redacted_text=redacted_text,
            summary=summary,
        )

    def redact(self, text: str) -> str:
        """Quick redact — returns redacted text without detailed results."""
        result = self.scan(text)
        return result.redacted_text

    def check_and_redact(self, text: str) -> tuple[str, list[CredentialMatch]]:
        """Check text and return (redacted_text, matches).

        Useful for integration points where you need both the safe output
        and the list of matches for logging/alerting.
        """
        result = self.scan(text)
        return result.redacted_text, result.matches

    @staticmethod
    def _severity_rank(severity: CredentialSeverity) -> int:
        """Convert severity to numeric rank for comparison."""
        return {
            CredentialSeverity.LOW: 0,
            CredentialSeverity.MEDIUM: 1,
            CredentialSeverity.HIGH: 2,
            CredentialSeverity.CRITICAL: 3,
        }[severity]


# ----------------------------------------------------------------------
# Global instance for easy import
# ----------------------------------------------------------------------
_default_guard: CredentialGuard | None = None


def get_credential_guard() -> CredentialGuard:
    """Get the global CredentialGuard instance (lazy-init)."""
    global _default_guard
    if _default_guard is None:
        _default_guard = CredentialGuard()
    return _default_guard


def scan_for_credentials(text: str) -> ScanResult:
    """Convenience function: scan text using the global CredentialGuard."""
    return get_credential_guard().scan(text)


def redact_credentials(text: str) -> str:
    """Convenience function: redact text using the global CredentialGuard."""
    return get_credential_guard().redact(text)
