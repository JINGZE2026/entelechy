"""Batch approval and IM reminder routes (local-only mutations)."""
from __future__ import annotations

import logging
import uuid
from typing import Any, Callable

from fastapi import Request

logger = logging.getLogger(__name__)


def register_approval_routes(
    app: Any,
    *,
    state: dict[str, Any],
    ensure_run_task: Callable[..., Any],
    is_loopback_client: Callable[[Any], bool],
    HTTPException: Any,
) -> None:
    def _store() -> Any:
        from entelechy.core.run_store import RunStore

        store = state.get("run_store")
        if store is None:
            cfg = state.get("config")
            if cfg is None:
                raise HTTPException(status_code=503, detail="RunStore not initialized")
            store = RunStore(cfg.memory.db_path)
            state["run_store"] = store
        return store

    @app.post("/approvals/batch")
    async def batch_decide_approvals(request: Request):
        """Decide multiple pending approvals (partial success per item)."""
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="approval decisions require a local client")
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        body = body if isinstance(body, dict) else {}
        items = body.get("items")
        if not isinstance(items, list) or not items:
            raise HTTPException(status_code=422, detail="items must be a non-empty list")
        if len(items) > 50:
            raise HTTPException(status_code=422, detail="at most 50 approval decisions per batch")
        from entelechy.core.approval_service import ApprovalAuthorizationError, ApprovalService

        store = _store()
        service = ApprovalService(store)
        batch_id = str(body.get("batch_id") or f"batch_{uuid.uuid4().hex[:12]}")
        authorizer = str(body.get("authorizer") or "local-ui")
        try:
            result = service.decide_batch(
                items,
                authorizer=authorizer,
                client_kind="local",
                batch_id=batch_id,
                reason=body.get("reason") if isinstance(body.get("reason"), str) else None,
            )
        except ApprovalAuthorizationError as exc:
            raise HTTPException(status_code=403, detail=str(exc))
        except ValueError as exc:
            raise HTTPException(status_code=422, detail=str(exc))
        scheduled: set[str] = set()
        for item in result.get("results") or []:
            if not item.get("ok"):
                continue
            run_id = str(item.get("run_id") or "")
            if not run_id or run_id in scheduled:
                continue
            run = store.get_run(run_id)
            if not run or run.get("kind") != "native_agent" or run.get("status") != "running":
                continue
            scheduled.add(run_id)
            spec = run.get("spec") if isinstance(run.get("spec"), dict) else {}
            try:
                await ensure_run_task(
                    run_id, run.get("session_id", "default"),
                    folder=spec.get("folder", "") if isinstance(spec, dict) else "",
                )
            except Exception:  # noqa: BLE001
                logger.warning("Failed to schedule resumed run %s", run_id, exc_info=True)
        result["scheduled_runs"] = sorted(scheduled)
        return result

    @app.post("/approvals/{request_id}/notify")
    async def notify_pending_approval(request_id: str, request: Request):
        """Send a summary-only reminder to the bound push channel (never decides)."""
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="approval notification requires a local client")
        from entelechy.core.approval_service import ApprovalService

        try:
            result = await ApprovalService(_store()).notify(request_id)
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Approval not found: {request_id}")
        if not result.get("ok"):
            raise HTTPException(status_code=409, detail=result.get("error") or "no push channel")
        return {"ok": True, "channel": result.get("channel"), "title": result.get("title")}
