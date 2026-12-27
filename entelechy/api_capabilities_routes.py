"""Capability center and session export routes.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

def register_capabilities_routes(app: FastAPI, *, AgentConfig, HTTPException, JSONResponse, PlainTextResponse, SessionManager, _api_state, datetime, get_marketplace) -> None:
    # ------------------------------------------------------------------
    # Capability center: DSH-style capability config + capability inventory
    # ------------------------------------------------------------------
    @app.get("/capabilities/config")
    async def capabilities_config_get():
        """Read-only snapshot of every editable capability namespace."""
        from entelechy.capabilities import get_capabilities_config

        cfg: AgentConfig = _api_state["config"]
        return get_capabilities_config(cfg)

    @app.post("/capabilities/config")
    async def capabilities_config_save(payload: dict):
        """Apply a staged patch; stale revisions are rejected with 409."""
        from entelechy.capabilities import (
            CapabilityConflictError,
            CapabilityValidationError,
            save_capabilities_config,
        )

        cfg: AgentConfig = _api_state["config"]
        body = payload if isinstance(payload, dict) else {}
        try:
            config = save_capabilities_config(
                cfg,
                str(body.get("namespace") or ""),
                body.get("patch"),
                str(body.get("revision") or ""),
            )
        except CapabilityConflictError as exc:
            return JSONResponse(
                status_code=409,
                content={"ok": False, "code": "conflict", "detail": str(exc)},
            )
        except CapabilityValidationError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except (PermissionError, OSError) as exc:
            raise HTTPException(status_code=500, detail=f"cannot save capability config: {exc}") from exc
        return {"ok": True, "config": config}

    @app.get("/capabilities/inventory")
    async def capabilities_inventory():
        """Live inventory of tool profiles, skills, MCP, gateway, browser, computer."""
        from entelechy.capabilities import build_inventory

        cfg: AgentConfig = _api_state["config"]
        marketplace = _api_state.get("skill_marketplace") or get_marketplace()
        return await build_inventory(cfg, marketplace=marketplace)

    @app.get("/capabilities/market")
    async def capabilities_market(query: str = "", limit: int = 24):
        """Local skill catalog + SkillHub ecosystem for the capability market view."""
        from entelechy.capabilities import search_market

        marketplace = _api_state.get("skill_marketplace") or get_marketplace()
        return await search_market(query=query, limit=limit, marketplace=marketplace)

    @app.post("/capabilities/market/key")
    async def capabilities_market_key_save(payload: dict):
        """Bind (or clear) the SkillHub API key that unlocks the remote ecosystem."""
        from entelechy.capabilities import save_market_key, verify_market_key

        body = payload if isinstance(payload, dict) else {}
        key = str(body.get("api_key") or "").strip()
        if len(key) > 512:
            raise HTTPException(status_code=400, detail="api_key too long")
        if key:
            valid, note = await verify_market_key(key)
        else:
            valid, note = True, ""
        try:
            saved = save_market_key(key)
        except (PermissionError, OSError) as exc:
            raise HTTPException(status_code=500, detail=f"cannot save skillhub key: {exc}") from exc
        return {"ok": True, "configured": saved["configured"], "valid": valid, "note": note}

    @app.get("/session/export")
    async def session_export(session_id: str, format: str = "md"):
        """Export a session's transcript as Markdown or JSON."""
        sm: SessionManager = _api_state["session_mgr"]
        sess = sm.get_session(session_id)
        if sess is None:
            raise HTTPException(status_code=404, detail="session not found")
        msgs = sm.get_messages(session_id, limit=100000)
        if format == "json":
            return {
                "session_id": session_id,
                "title": sess.title,
                "messages": [
                    {"role": m.role, "content": m.content, "timestamp": m.timestamp}
                    for m in msgs
                ],
            }
        lines = [
            f"# {sess.title or session_id}",
            "",
            f"> Exported {datetime.utcnow().isoformat()} · {len(msgs)} messages",
            "",
        ]
        for m in msgs:
            lines.append(f"## {m.role.capitalize()}\n\n{m.content}\n")
        return PlainTextResponse("\n".join(lines), media_type="text/markdown")
