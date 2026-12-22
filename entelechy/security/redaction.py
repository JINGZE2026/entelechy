"""Credential redaction helpers for W07 boundaries.

Applies the existing CredentialGuard plus conservative token/assignment patterns
to tool outputs, run messages, events/traces and error strings.
"""
from __future__ import annotations

import re
from typing import Any

from entelechy.security.credential_guard import redact_credentials

REDACTED = "[REDACTED]"

_TOKEN_PATTERNS = (
    re.compile(r"\b(?:sk|rk|pk)-(?:proj-|ant-)?[A-Za-z0-9_\-]{8,}\b"),
    re.compile(r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{10,}\b"),
    re.compile(r"\bxox[baprs]-[A-Za-z0-9\-]{10,}\b"),
    re.compile(r"\bAKIA[0-9A-Z]{16}\b"),
    re.compile(r"(?i)(Bearer\s+)([A-Za-z0-9._\-]{8,})"),
)
_ASSIGN_PATTERN = re.compile(
    r"(?i)\b(api[_-]?key|secret|token|password|passwd|access[_-]?key|client[_-]?secret)\b"
    r"(\s*[:=]\s*)(['\"]?)([A-Za-z0-9_\-./+=]{8,})"
)
_SECRET_KEY_PATTERN = re.compile(
    r"(?i)^(?:api[_-]?key|apikey|secret|token|password|passwd|authorization|credential|"
    r"access[_-]?key|client[_-]?secret|auth[_-]?token|access[_-]?token|refresh[_-]?token|api[_-]?token)$"
)


def redact_text(text: Any) -> str:
    """Return text with detected credentials masked."""
    if text is None:
        return ""
    if not isinstance(text, str):
        text = str(text)
    if not text:
        return text
    try:
        result = redact_credentials(text)
    except Exception:
        result = text
    for pattern in _TOKEN_PATTERNS:
        if pattern.groups == 2:
            result = pattern.sub(lambda m: m.group(1) + REDACTED, result)
        else:
            result = pattern.sub(REDACTED, result)
    result = _ASSIGN_PATTERN.sub(
        lambda m: f"{m.group(1)}{m.group(2)}{m.group(3)}{REDACTED}{m.group(3)}",
        result,
    )
    return result


def redact_value(value: Any) -> Any:
    """Recursively redact strings and secret-looking mapping values."""
    if isinstance(value, str):
        return redact_text(value)
    if isinstance(value, dict):
        sanitized: dict[Any, Any] = {}
        for key, item in value.items():
            if _SECRET_KEY_PATTERN.search(str(key)) and isinstance(item, (str, int, float)):
                sanitized[key] = REDACTED
            else:
                sanitized[key] = redact_value(item)
        return sanitized
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value)
    return value


def contains_secret(text: str) -> bool:
    """Whether redaction would change the given text."""
    if not isinstance(text, str) or not text:
        return False
    return redact_text(text) != text
