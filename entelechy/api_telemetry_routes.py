"""Privacy-gated crash and anonymous quality telemetry routes (P4)."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request


def register_telemetry_routes(app: FastAPI, *, is_loopback_client) -> None:
    def _require_local(request: Request) -> None:
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="local client required")

    @app.get("/telemetry/settings")
    async def get_telemetry_settings(request: Request):
        _require_local(request)
        from entelechy.core.telemetry import get_telemetry

        return get_telemetry().settings()

    @app.post("/telemetry/settings")
    async def set_telemetry_settings(request: Request):
        _require_local(request)
        from entelechy.core.telemetry import get_telemetry

        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001
            payload = {}
        if not isinstance(payload, dict) or not isinstance(payload.get("enabled"), bool):
            raise HTTPException(status_code=400, detail="'enabled' boolean is required")
        return get_telemetry().update_settings(payload["enabled"])

    @app.get("/telemetry/events")
    async def list_telemetry_events(request: Request, limit: int = 50):
        _require_local(request)
        from entelechy.core.telemetry import get_telemetry

        service = get_telemetry()
        return {"events": service.events(limit), "settings": service.settings()}

    @app.delete("/telemetry/events")
    async def clear_telemetry_events(request: Request):
        _require_local(request)
        from entelechy.core.telemetry import get_telemetry

        removed = get_telemetry().clear_events()
        return {"ok": True, "removed": removed}

    @app.post("/telemetry/crash")
    async def report_telemetry_crash(request: Request):
        _require_local(request)
        from entelechy.core.telemetry import get_telemetry

        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001
            payload = {}
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        return get_telemetry().record_crash(
            str(payload.get("error_type") or "Error"),
            str(payload.get("message") or ""),
            str(payload.get("stack") or ""),
            source=str(payload.get("source") or "frontend"),
            component=str(payload.get("component") or ""),
            operation=str(payload.get("operation") or ""),
        )

    @app.post("/telemetry/quality")
    async def report_telemetry_quality(request: Request):
        _require_local(request)
        from entelechy.core.telemetry import get_telemetry

        try:
            payload = await request.json()
        except Exception:  # noqa: BLE001
            payload = {}
        if not isinstance(payload, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        try:
            return get_telemetry().record_quality(
                str(payload.get("metric") or ""),
                payload.get("value"),
                unit=str(payload.get("unit") or ""),
                component=str(payload.get("component") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc


def record_api_crash(method: str, path: str, exc: BaseException) -> None:
    """Best-effort telemetry hook for unhandled API exceptions (never raises)."""
    try:
        import traceback

        from entelechy.core.telemetry import get_telemetry

        get_telemetry().record_crash(
            type(exc).__name__,
            str(exc),
            traceback.format_exc(),
            source="backend",
            component="api",
            operation=f"{method} {path}",
        )
    except Exception:  # noqa: BLE001 - telemetry must never mask the original error
        pass
