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
        approval = self.store.request_approval(
            run_id,
            invocation_id,
            request_id=request_id,
            workspace=workspace,
            policy_revision=policy_revision,
            scope=scope,
            expires_at=expires_at,
        )
        if os.environ.get("ENTELECHY_APPROVAL_IM_NOTIFY", "0").strip().lower() in {"1", "true", "yes", "on"}:
            try:
                import asyncio

                req_id = str(approval.get("request_id") or "")
                if req_id:
                    asyncio.get_running_loop().create_task(self.notify(req_id))
            except RuntimeError:
                pass
        return approval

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

    def decide_batch(
        self,
        items: list[dict[str, Any]],
        *,
        authorizer: str = "local-ui",
        client_kind: str = "local",
        batch_id: str = "",
        reason: str | None = None,
    ) -> dict[str, Any]:
        """Apply multiple approval decisions with per-item isolation and audit."""
        from entelechy.core.run_store import ApprovalConflictError, RunNotFoundError

        if not isinstance(items, list) or not items:
            raise ValueError("items must be a non-empty list")
        if len(items) > 50:
            raise ValueError("at most 50 approval decisions per batch")
        if not str(authorizer or "").strip():
            raise ApprovalAuthorizationError("authorizer is required")
        if client_kind not in LOCAL_CLIENT_KINDS:
            raise ApprovalAuthorizationError(
                f"client kind '{client_kind}' is read-only and cannot decide approvals"
            )
        results: list[dict[str, Any]] = []
        seen: set[str] = set()
        for raw in items:
            item = raw if isinstance(raw, dict) else {}
            request_id = str(item.get("request_id") or "").strip()
            decision = str(item.get("decision") or "allowed_once")
            if not request_id:
                results.append({"request_id": "", "ok": False, "error_code": "invalid", "error": "request_id is required"})
                continue
            if request_id in seen:
                results.append({"request_id": request_id, "ok": False, "error_code": "duplicate", "error": "duplicate request_id in batch"})
                continue
            seen.add(request_id)
            item_reason = item.get("reason") if item.get("reason") is not None else reason
            if batch_id:
                item_reason = f"{item_reason} [batch:{batch_id}]" if item_reason else f"batch:{batch_id}"
            try:
                approval = self.decide(
                    request_id,
                    decision,
                    authorizer=authorizer,
                    client_kind=client_kind,
                    scope=item.get("scope"),
                    reason=item_reason,
                )
                results.append({
                    "request_id": request_id,
                    "ok": True,
                    "decision": approval.get("decision"),
                    "run_id": approval.get("run_id"),
                    "approval": approval,
                })
            except RunNotFoundError as exc:
                results.append({"request_id": request_id, "ok": False, "error_code": "not_found", "error": str(exc)})
            except ApprovalConflictError as exc:
                results.append({"request_id": request_id, "ok": False, "error_code": "conflict", "error": str(exc)})
            except ValueError as exc:
                results.append({"request_id": request_id, "ok": False, "error_code": "invalid", "error": str(exc)})
        succeeded = sum(1 for item in results if item.get("ok"))
        return {
            "ok": succeeded > 0,
            "batch_id": batch_id,
            "results": results,
            "succeeded": succeeded,
            "failed": len(results) - succeeded,
        }

    async def notify(self, request_id: str, *, gateway: Any | None = None) -> dict[str, Any]:
        """Send a summary-only IM reminder for a pending approval (never decides)."""
        from entelechy.core.approval_notify import send_approval_notification
        from entelechy.core.approval_preview import preview_for_approval

        approval = self.store.get_approval(request_id)
        if approval is None:
            raise KeyError(f"approval not found: {request_id}")
        inv = self.store.get_tool_invocation(approval["invocation_id"]) or {}
        run = self.store.get_run(approval["run_id"]) or {}
        preview = preview_for_approval(approval, inv, run)
        spec = run.get("spec") if isinstance(run.get("spec"), dict) else {}
        return await send_approval_notification(
            approval, preview=preview, task=str(spec.get("task") or ""), gateway=gateway
        )
