"""Persistent approval service and authorization boundary (W05).

Local authenticated clients may approve/deny; remote/paired clients are
read-only by default and fail closed.  Every decision is consumed once against
the invocation's parameter/workspace/policy fingerprint in RunStore.
"""
from __future__ import annotations

import os
import time
from typing import Any

from entelechy.core.run_store import RunStore

LOCAL_CLIENT_KINDS = {"local", "local-ui", "desktop", "cli", "ide-local"}
# Pending approvals must not wait forever: a run left in waiting_approval
# should fail closed after this TTL unless the caller supplies an explicit
# expires_at.  Override for deployments with longer human review windows.
DEFAULT_APPROVAL_TTL_SECONDS = float(
    os.environ.get("ENTELECHY_APPROVAL_TTL_SECONDS", "1800")
)


class ApprovalAuthorizationError(Exception):
    """Raised when a client is not allowed to decide approvals."""


class ApprovalService:
    """Authorize and apply persistent approvals for canonical runs."""

    def __init__(self, store: RunStore) -> None:
        self.store = store

    def request(
        self,
        run_id: str,
        invocation_id: str,
        *,
        workspace: str = "",
        policy_revision: int | None = None,
        scope: str = "once",
        expires_at: float | None = None,
        ttl_seconds: float | None = None,
        request_id: str | None = None,
    ) -> dict[str, Any]:
        """Create (or return existing) pending approval and pause the run."""
        if expires_at is None:
            ttl = DEFAULT_APPROVAL_TTL_SECONDS if ttl_seconds is None else float(ttl_seconds)
            expires_at = time.time() + max(1.0, ttl)
        return self.store.request_approval(
            run_id,
            invocation_id,
            request_id=request_id,
            workspace=workspace,
            policy_revision=policy_revision,
            scope=scope,
            expires_at=expires_at,
        )

    def decide(
        self,
        request_id: str,
        decision: str = "allowed_once",
        *,
        authorizer: str = "local-ui",
        client_kind: str = "local",
        scope: str | None = None,
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Decide an approval after enforcing the local-only authorization boundary."""
        if not str(authorizer or "").strip():
            raise ApprovalAuthorizationError("authorizer is required")
        if client_kind not in LOCAL_CLIENT_KINDS:
            raise ApprovalAuthorizationError(
                f"client kind '{client_kind}' is read-only and cannot decide approvals"
            )
        return self.store.resolve_approval(
            request_id,
            decision,
            authorizer=authorizer,
            scope=scope,
            reason=reason,
        )

    def approve(
        self,
        request_id: str,
        *,
        authorizer: str = "local-ui",
        client_kind: str = "local",
        scope: str | None = None,
    ) -> dict[str, Any]:
        return self.decide(
            request_id, "allowed_once", authorizer=authorizer, client_kind=client_kind, scope=scope
        )

    def deny(
        self,
        request_id: str,
        *,
        authorizer: str = "local-ui",
        client_kind: str = "local",
        reason: str | None = None,
    ) -> dict[str, Any]:
        return self.decide(
            request_id, "denied", authorizer=authorizer, client_kind=client_kind, reason=reason
        )

    def expire(self, request_id: str) -> dict[str, Any]:
        return self.store.resolve_approval(
            request_id, "expired", authorizer="system", reason="approval_expired"
        )

    def fail_closed(self, request_id: str, *, reason: str = "approval_unavailable") -> dict[str, Any]:
        """No approver/timeout: never execute, fail the waiting run closed."""
        return self.store.resolve_approval(
            request_id, "unavailable", authorizer="system", reason=reason
        )

    def pending(self, run_id: str | None = None) -> list[dict[str, Any]]:
        return self.store.list_approvals(run_id, pending_only=True)

    def get(self, request_id: str) -> dict[str, Any] | None:
        return self.store.get_approval(request_id)
