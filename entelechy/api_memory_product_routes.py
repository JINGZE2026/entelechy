"""Memory productization routes: retention policy and project access controls."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request


def register_memory_product_routes(
    app: FastAPI,
    *,
    api_state: dict,
    is_loopback_client,
    get_explicit_memory_store,
) -> None:
    def _retention_days() -> int:
        cfg = api_state.get("config")
        try:
            if cfg is not None:
                return max(1, int(getattr(cfg.memory, "explicit_retention_days", 90)))
            from entelechy.config import AgentConfig

            return max(1, int(getattr(AgentConfig.load_default().memory, "explicit_retention_days", 90)))
        except Exception:  # noqa: BLE001
            return 90

    @app.get("/memory/retention/policy")
    async def memory_retention_policy():
        days = _retention_days()
        return {
            "explicit_retention_days": days,
            "policy": "deleted tombstones and expired explicit memories are purged after retention days",
        }

    @app.post("/memory/retention/cleanup")
    async def memory_retention_cleanup(request: Request):
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="memory write requires a local client")
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            data = {}
        if not isinstance(data, dict):
            data = {}
        raw_days = data.get("days")
        if raw_days is None:
            days = _retention_days()
        else:
            try:
                days = int(raw_days)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="days must be an integer")
            if days < 1:
                raise HTTPException(status_code=400, detail="days must be >= 1")
        result = get_explicit_memory_store().purge_expired(days)
        return {"ok": True, **result}

    @app.get("/memory/projects/access")
    async def memory_project_access(project: str = ""):
        key = str(project or "").strip()
        if not key:
            raise HTTPException(status_code=400, detail="project is required")
        disabled = bool(get_explicit_memory_store().is_project_disabled(key))
        return {"project": key, "allowed": not disabled, "disabled": disabled}

    @app.post("/memory/projects/access")
    async def set_memory_project_access(request: Request):
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="memory write requires a local client")
        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            data = {}
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        project = str(data.get("project") or "").strip()
        if not project:
            raise HTTPException(status_code=400, detail="project is required")
        allowed = bool(data.get("allowed", False))
        try:
            result = get_explicit_memory_store().set_project_disabled(project, disabled=not allowed)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {**result, "project": project, "allowed": allowed}
