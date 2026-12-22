"""Authentication and authorization middleware for Gateway inbound messages.

Middleware runs *before* the agent sees the message.  A middleware can:
  - **Allow** the message through (return None or an empty list).
  - **Deny** the message (raise MiddlewareAbort).
  - **Mutate** the message (return a list of modified IncomingMessage).

Typical use-cases:
  - Token / signature verification for webhook endpoints.
  - IP allowlist / denylist.
  - User-level permission checks (admin-only commands, etc.).
"""

from __future__ import annotations

import hashlib
import hmac
import logging
from abc import ABC, abstractmethod
from typing import Any

from . import IncomingMessage

logger = logging.getLogger(__name__)


class MiddlewareAbort(Exception):
    """Raised by middleware to reject an incoming message."""

    def __init__(self, reason: str = "rejected by middleware") -> None:
        self.reason = reason
        super().__init__(reason)


class GatewayMiddleware(ABC):
    """Base class for inbound message middleware."""

    @abstractmethod
    async def process(
        self, gateway_name: str, message: IncomingMessage,
    ) -> IncomingMessage | None:
        """Process an incoming message.

        Return the (possibly modified) message to allow it through.
        Raise ``MiddlewareAbort`` to reject it.
        Return ``None`` as a shorthand for "pass through unchanged".
        """


# ------------------------------------------------------------------
# Built-in middleware implementations
# ------------------------------------------------------------------


class TokenAuthMiddleware(GatewayMiddleware):
    """Verify a static token in ``metadata["auth_token"]``.

    Compares against a configurable set of valid tokens using
    ``hmac.compare_digest`` to prevent timing attacks.
    """

    def __init__(self, valid_tokens: set[str] | None = None) -> None:
        self._valid_tokens: set[str] = valid_tokens or set()

    def add_token(self, token: str) -> None:
        self._valid_tokens.add(token)

    def remove_token(self, token: str) -> None:
        self._valid_tokens.discard(token)

    async def process(
        self, gateway_name: str, message: IncomingMessage,
    ) -> IncomingMessage | None:
        token = message.metadata.get("auth_token", "")
        for valid in self._valid_tokens:
            if hmac.compare_digest(token, valid):
                return None  # allow
        raise MiddlewareAbort(f"invalid auth token on {gateway_name}")


class IPAllowlistMiddleware(GatewayMiddleware):
    """Only allow messages whose ``metadata["client_ip"]`` is in the allowlist.

    If the allowlist is empty, all IPs are allowed (open by default).
    """

    def __init__(self, allowed_ips: set[str] | None = None) -> None:
        self._allowed_ips: set[str] = allowed_ips or set()

    def add_ip(self, ip: str) -> None:
        self._allowed_ips.add(ip)

    def remove_ip(self, ip: str) -> None:
        self._allowed_ips.discard(ip)

    async def process(
        self, gateway_name: str, message: IncomingMessage,
    ) -> IncomingMessage | None:
        if not self._allowed_ips:
            return None  # open — no allowlist configured
        client_ip = message.metadata.get("client_ip", "")
        if client_ip in self._allowed_ips:
            return None
        raise MiddlewareAbort(f"IP {client_ip} not in allowlist on {gateway_name}")


class SignatureVerifyMiddleware(GatewayMiddleware):
    """Verify HMAC-SHA256 signature in ``metadata["signature"]``.

    The signature is computed over ``message.content`` using the shared
    secret.  This is useful for webhook endpoints that sign payloads.
    """

    def __init__(self, secret: str) -> None:
        self._secret = secret.encode("utf-8")

    async def process(
        self, gateway_name: str, message: IncomingMessage,
    ) -> IncomingMessage | None:
        provided_sig = message.metadata.get("signature", "")
        if not provided_sig:
            raise MiddlewareAbort(f"missing signature on {gateway_name}")
        expected_sig = hmac.new(
            self._secret, message.content.encode("utf-8"), hashlib.sha256,
        ).hexdigest()
        if hmac.compare_digest(provided_sig, expected_sig):
            return None
        raise MiddlewareAbort(f"signature mismatch on {gateway_name}")


class UserPermissionMiddleware(GatewayMiddleware):
    """Check user-level permissions before allowing a message.

    Supports:
      - **allowed_users**: if non-empty, only these user_ids may pass.
      - **blocked_users**: these user_ids are always denied.
      - **admin_commands**: commands starting with these prefixes require
        the user to be in ``admin_users``.
    """

    def __init__(
        self,
        allowed_users: set[str] | None = None,
        blocked_users: set[str] | None = None,
        admin_users: set[str] | None = None,
        admin_command_prefixes: tuple[str, ...] = ("/admin", "/config", "/restart"),
    ) -> None:
        self._allowed_users = allowed_users or set()
        self._blocked_users = blocked_users or set()
        self._admin_users = admin_users or set()
        self._admin_command_prefixes = admin_command_prefixes

    async def process(
        self, gateway_name: str, message: IncomingMessage,
    ) -> IncomingMessage | None:
        # Blocked users always denied
        if message.user_id in self._blocked_users:
            raise MiddlewareAbort(f"blocked user {message.user_id} on {gateway_name}")

        # If allowlist is set, user must be in it
        if self._allowed_users and message.user_id not in self._allowed_users:
            raise MiddlewareAbort(f"user {message.user_id} not in allowlist on {gateway_name}")

        # Admin commands require admin user
        content = message.content.strip()
        for prefix in self._admin_command_prefixes:
            if content.startswith(prefix):
                if message.user_id not in self._admin_users:
                    raise MiddlewareAbort(
                        f"user {message.user_id} not authorized for admin command on {gateway_name}"
                    )
                break

        return None


# ------------------------------------------------------------------
# Middleware chain runner
# ------------------------------------------------------------------


class MiddlewareChain:
    """Run a sequence of middleware on each incoming message.

    Middleware are executed in order.  If any middleware raises
    ``MiddlewareAbort``, the chain stops and the message is rejected.
    """

    def __init__(self) -> None:
        self._middleware: list[GatewayMiddleware] = []

    def add(self, mw: GatewayMiddleware) -> None:
        """Append a middleware to the chain."""
        self._middleware.append(mw)

    def remove(self, mw: GatewayMiddleware) -> None:
        """Remove a middleware from the chain."""
        try:
            self._middleware.remove(mw)
        except ValueError:
            pass

    @property
    def chain(self) -> list[GatewayMiddleware]:
        """Return the current middleware list (read-only view)."""
        return list(self._middleware)

    async def run(
        self, gateway_name: str, message: IncomingMessage,
    ) -> IncomingMessage:
        """Execute the middleware chain.

        Returns the (possibly mutated) message.
        Raises ``MiddlewareAbort`` if any middleware rejects the message.
        """
        current = message
        for mw in self._middleware:
            result = await mw.process(gateway_name, current)
            if result is not None:
                current = result
        return current
