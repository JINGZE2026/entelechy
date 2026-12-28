"""Task streaming, trace, evolution trigger, permissions, sandbox health, index and MCP routes.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

import entelechy.api_server as _api_server

def _is_loopback_client(*args, **kwargs):
    return _api_server._is_loopback_client(*args, **kwargs)

from fastapi import Request

from entelechy.api_server import (
    PermissionApprovalRequest,
    TaskRequest,
)

def register_task_permissions_index_routes(app: FastAPI, *, StreamingResponse, AgentConfig, Any, HTTPException, Path, SkillMarketplace, SkillMemory, _agent_pool, _api_state, _attachment_context_for, _ensure_run_task, _get_or_create_run_store, asyncio, get_marketplace, logger, os) -> None:
    @app.post("/task/stream")
    async def task_stream(req: TaskRequest, request: Request):
        """Create/get a canonical Run and subscribe to legacy-compatible SSE.

        The HTTP response lifecycle is decoupled from execution: disconnecting
        only closes this subscriber, while the Run keeps running/awaiting approval.
        """
        if req.auto_confirm and not _is_loopback_client(request):
            raise HTTPException(
                status_code=403,
                detail="auto_confirm is only allowed for loopback clients",
            )
        from entelechy.core.run_events import format_sse, stream_legacy_events
        from entelechy.core.runner import AgentRuntimePolicy

        store = _get_or_create_run_store()
        session_mgr = _api_state.get("session_mgr")
        folder = req.folder or ""
        if req.run_id:
            run = store.get_run(req.run_id)
            if run is None:
                raise HTTPException(status_code=404, detail=f"Run not found: {req.run_id}")
            run_id = run["run_id"]
            session_id = run.get("session_id") or req.session_id or "default"
            if req.task and not any(
                m.get("role") == "user" for m in store.get_transcript(run_id)
            ):
                store.add_run_message(run_id, session_id, "user", req.task)
        else:
            if not req.task.strip():
                raise HTTPException(status_code=422, detail="task is required")
            if req.session_id:
                session_id = req.session_id
            elif session_mgr is not None:
                session_id = session_mgr.create_session(
                    title=req.task[:30], project=req.project, folder=folder
                )
            else:
                session_id = f"session_{os.urandom(6).hex()}"
            cfg = _api_state.get("config")
            policy_dict = (
                AgentRuntimePolicy.from_config(cfg).to_dict()
                if cfg is not None
                else AgentRuntimePolicy().to_dict()
            )
            file_ids = [str(fid).strip() for fid in (req.file_ids or []) if str(fid).strip()]
            from entelechy.tools.profiles import resolve_task_profile

            selected_profile = resolve_task_profile(req.task, policy_dict, req.tool_profile)
            spec: dict[str, Any] = {
                "task": req.task,
                "project": req.project,
                "folder": folder,
                "file_ids": file_ids,
                "tool_profile": selected_profile,
            }
            attachment_ctx = _attachment_context_for(file_ids, req.task, cfg) if file_ids else None
            if attachment_ctx is not None:
                spec["attachments"] = [m.public_dict() for m in attachment_ctx.manifests]
            run = store.create_run(
                session_id=session_id,
                kind="native_agent",
                spec=spec,
                policy=policy_dict,
            )
            run_id = run["run_id"]
            store.add_run_message(run_id, session_id, "user", req.task)

        run = store.get_run(run_id)
        if run is not None and run.get("status") in {"queued", "running"}:
            await _ensure_run_task(
                run_id, session_id, folder=folder, auto_confirm=req.auto_confirm
            )
        last_event_id = request.headers.get("last-event-id")

        async def _stream():
            async for ev in stream_legacy_events(
                store,
                run_id,
                last_event_id=last_event_id,
                follow=True,
                poll_interval=0.05,
            ):
                yield format_sse(ev, event_id=ev.get("seq"))

        return StreamingResponse(
            _stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/trace/history")
    async def get_trace_history(limit: int = 30):
        """Return recent bounded execution summaries, newest first."""
        try:
            size = max(1, min(int(limit), 100))
        except (TypeError, ValueError):
            size = 30
        history = _api_state.get("trace_history", [])
        items = list(reversed(history[-size:]))
        return {"items": items, "total": len(history)}

    @app.get("/sessions/{session_id}/trace")
    async def get_session_trace(session_id: str):
        """Return the latest execution summary associated with a session."""
        summary = _api_state.get("trace_by_session", {}).get(session_id)
        if summary is None:
            raise HTTPException(status_code=404, detail="trace not found for session")
        return summary

    @app.post("/evolve")
    async def evolve():
        config: AgentConfig = _api_state["config"]
        skill_memory = SkillMemory(skill_dir=config.evolution.skill_dir)
        from entelechy.memory.episodic_store import EpisodicStore
        store = EpisodicStore(db_path=config.memory.db_path)

        skills_list = skill_memory.list_skills()
        reflections = await store.get_reflections(query="", top_k=50)

        candidates = []
        for skill in skills_list:
            use_count = skill.metadata.get("use_count", 0)
            success_rate = skill.metadata.get("success_rate", 1.0)
            if (
                use_count >= config.evolution.optimize_min_calls
                and success_rate < config.evolution.optimize_success_threshold
            ):
                candidates.append(skill.name)

        return {
            "skills_analyzed": len(skills_list),
            "optimization_candidates": len(candidates),
            "reflections": len(reflections),
            "candidates": candidates,
        }

    @app.get("/permissions")
    async def get_permissions():
        """Get current permission configuration."""
        pool = _agent_pool()
        if not pool:
            return {
                "mode": _api_state.get("permission_mode", "suggest"),
                "rules_count": 0,
                "denied_count": 0,
                "approved_count": 0,
                "workspace": str(Path.cwd()),
                "writable_paths": ["(workspace)"],
                "blocked_commands_count": 0,
                "audit_count": 0,
                "recent_audit": [],
            }
        return next(iter(pool.values())).permissions.get_status()

    @app.get("/permissions/audit")
    async def get_permission_audit(limit: int = 50):
        """Return recent permission decisions for audit and review."""
        pool = _agent_pool()
        if not pool:
            return {"items": [], "total": 0}
        manager = next(iter(pool.values())).permissions
        items = manager.get_audit(limit)
        return {"items": items, "total": len(items)}

    @app.post("/permissions/mode")
    async def set_permission_mode(mode: str):
        """Set the permission mode (suggest, auto_edit, full_auto, plan)."""
        from entelechy.core.permissions import PermissionMode
        mode_map = {
            "suggest": PermissionMode.SUGGEST,
            "auto_edit": PermissionMode.AUTO_EDIT,
            "full_auto": PermissionMode.FULL_AUTO,
            "plan": PermissionMode.PLAN,
        }
        pm = mode_map.get(mode)
        if not pm:
            raise HTTPException(status_code=400, detail=f"Unknown permission mode: {mode}")
        _api_state["permission_mode"] = mode
        pool = _agent_pool()
        for agent in pool.values():
            agent.permissions.set_mode(pm)
        # 原生会话运行时同样持有一份 PermissionManager；只更新旧 Agent 池会让
        # 界面显示「完全自主」而实际会话仍逐次弹审批。
        updated_native = 0
        for runtime in (_api_state.get("native_runtimes") or {}).values():
            manager = getattr(runtime, "permissions", None)
            if manager is not None:
                manager.set_mode(pm)
                updated_native += 1
        return {
            "mode": mode,
            "status": "updated",
            "updated_sessions": len(pool) + updated_native,
        }

    @app.post("/permissions/approve")
    async def approve_permission(req: PermissionApprovalRequest, request: Request):
        """Decide a persistent approval by request_id, or apply a legacy tool rule."""
        if req.request_id:
            if not _is_loopback_client(request):
                raise HTTPException(
                    status_code=403,
                    detail="approval decisions require a local authenticated client",
                )
            from entelechy.core.approval_service import ApprovalAuthorizationError, ApprovalService
            from entelechy.core.run_store import ApprovalConflictError, RunNotFoundError, RunStore

            store = _api_state.get("run_store")
            if store is None:
                cfg = _api_state.get("config")
                if cfg is None:
                    raise HTTPException(status_code=503, detail="RunStore not initialized")
                store = RunStore(cfg.memory.db_path)
                _api_state["run_store"] = store
            service = ApprovalService(store)
            try:
                approval = service.decide(
                    req.request_id,
                    req.decision,
                    authorizer=req.authorizer,
                    client_kind="local",
                    reason=req.reason,
                )
            except ApprovalAuthorizationError as exc:
                raise HTTPException(status_code=403, detail=str(exc))
            except RunNotFoundError as exc:
                raise HTTPException(status_code=404, detail=f"Approval not found: {req.request_id}")
            except ApprovalConflictError as exc:
                raise HTTPException(status_code=409, detail=str(exc))
            except ValueError as exc:
                raise HTTPException(status_code=400, detail=str(exc))
            # W09: a decision resumes the canonical runner (SSE clients only subscribe).
            # Only native_agent runs are driven by NativeAgentRunner; legacy
            # "task" runs must just persist the decision without being scheduled.
            run_id = approval.get("run_id") if isinstance(approval, dict) else None
            if run_id:
                run = store.get_run(run_id)
                if (
                    run is not None
                    and run.get("kind") == "native_agent"
                    and run.get("status") == "running"
                ):
                    run_spec = run.get("spec") if isinstance(run.get("spec"), dict) else {}
                    try:
                        await _ensure_run_task(
                            run_id,
                            run.get("session_id", "default"),
                            folder=run_spec.get("folder", "") if isinstance(run_spec, dict) else "",
                        )
                    except Exception:
                        logger.warning("Failed to schedule resumed run %s", run_id, exc_info=True)
            return {
                "ok": True,
                "request_id": req.request_id,
                "decision": approval.get("decision"),
                "run_id": approval.get("run_id"),
                "approval": approval,
            }

        # Legacy path (old non-RunStore approval rule) until W09 UI switch.
        if not req.tool:
            raise HTTPException(status_code=400, detail="tool is required when request_id is not provided")
        from entelechy.core.permissions import ActionType, PermissionRule
        pool = _agent_pool()
        session_id = str(req.session_id or "").strip()
        config_workspace = str(getattr(_api_state.get("config"), "workspace", "") or "").strip()

        def _matches(obj: Any) -> bool:
            if session_id:
                return str(getattr(obj, "session_id", "") or "") == session_id
            if not config_workspace:
                return False
            ws = str(getattr(obj, "session_workspace", "") or "")
            if not ws:
                ws = str(getattr(getattr(obj, "config", None), "workspace", "") or "")
            try:
                return Path(ws).expanduser().resolve() == Path(config_workspace).expanduser().resolve()
            except OSError:
                return False

        trust_store = None
        if req.scope == "project":
            try:
                from entelechy.core.workspace_trust import WorkspaceTrustStore

                trust_store = WorkspaceTrustStore()
            except Exception:
                trust_store = None
        targets = [agent for agent in pool.values() if _matches(agent)]
        for agent in targets:
            if req.scope == "project":
                agent.permissions.allow_tool(req.tool)
                if trust_store is not None:
                    ws = str(getattr(agent, "session_workspace", "") or "")
                    if not ws:
                        ws = str(getattr(getattr(agent, "config", None), "workspace", "") or "")
                    if ws:
                        trust_store.allow_tool(ws, req.tool)
            else:
                agent.permissions.add_rule(PermissionRule(
                    ActionType.TOOL_CALL, req.tool, allowed=True,
                    requires_confirmation=False, description=f"用户批准（{req.scope}）", one_shot=True,
                ))
        # 原生运行时（默认执行路径）也必须收到「本项目总是允许」的规则。
        updated_native = 0
        for runtime in (_api_state.get("native_runtimes") or {}).values():
            if not _matches(runtime):
                continue
            manager = getattr(runtime, "permissions", None)
            if manager is None:
                continue
            if req.scope == "project":
                manager.allow_tool(req.tool)
                if trust_store is not None:
                    ws = str(getattr(runtime, "session_workspace", "") or "")
                    if ws:
                        trust_store.allow_tool(ws, req.tool)
            else:
                manager.add_rule(PermissionRule(
                    ActionType.TOOL_CALL, req.tool, allowed=True,
                    requires_confirmation=False, description=f"用户批准（{req.scope}）", one_shot=True,
                ))
            updated_native += 1
        return {
            "ok": True,
            "tool": req.tool,
            "scope": req.scope,
            "updated_sessions": len(targets) + updated_native,
        }

    @app.get("/sandbox/health")
    async def sandbox_health():
        """Check sandbox health and configuration."""
        pool = _agent_pool()
        if not pool:
            return {"error": "No active sessions"}
        agent = next(iter(pool.values()))
        return await agent.sandbox.health_check()

    def _resolve_index_workspace(explicit: str | None = None) -> str:
        if explicit and str(explicit).strip():
            return str(Path(str(explicit)).expanduser().resolve())
        pool = _api_state.get("agents") or {}
        for agent in pool.values():
            ws = getattr(agent, "session_workspace", None) or getattr(
                getattr(agent, "config", None), "workspace", None
            )
            if ws:
                return str(Path(ws).expanduser().resolve())
        cfg = _api_state.get("config")
        workspace = getattr(cfg, "workspace", None) or os.getcwd()
        return str(Path(workspace).expanduser().resolve())

    def _get_or_create_code_indexer(workspace: str):
        from entelechy.core.code_indexer import CodeIndexer

        resolved = str(Path(workspace).expanduser().resolve())
        cache = _api_state.setdefault("code_indexers", {})
        indexer = cache.get(resolved)
        if indexer is None:
            indexer = CodeIndexer(resolved)
            cache[resolved] = indexer
        _api_state["code_indexer"] = indexer
        _api_state["code_indexer_workspace"] = resolved
        return indexer

    @app.post("/index")
    async def index_repository(request: Request, folder: str = ""):
        """Index a repository workspace (W13a: works without an active agent pool)."""
        body: dict[str, Any] = {}
        try:
            parsed = await request.json()
            if isinstance(parsed, dict):
                body = parsed
        except Exception:
            body = {}
        explicit = folder or str(body.get("folder") or body.get("path") or body.get("workspace") or "")
        workspace = _resolve_index_workspace(explicit)
        if not Path(workspace).is_dir():
            raise HTTPException(status_code=400, detail=f"workspace not found: {workspace}")
        indexer = _get_or_create_code_indexer(workspace)
        stats = await asyncio.to_thread(indexer.index_repository)
        overview = await asyncio.to_thread(indexer.get_repository_overview)
        for agent in _agent_pool().values():
            try:
                agent._code_indexer = indexer
            except Exception:
                pass
        return {"ok": True, "workspace": workspace, "stats": stats, "overview": overview}

    @app.get("/index/search")
    async def search_code(q: str, limit: int = 10, folder: str = ""):
        """Search code symbols in an indexed workspace."""
        workspace = _resolve_index_workspace(folder)
        indexer = _api_state.get("code_indexer") if not folder else None
        if indexer is None:
            if not Path(workspace).is_dir():
                raise HTTPException(status_code=400, detail=f"workspace not found: {workspace}")
            indexer = _get_or_create_code_indexer(workspace)
            if not getattr(indexer, "_file_index", None):
                await asyncio.to_thread(indexer.index_repository)
        results = await asyncio.to_thread(indexer.search_symbols, q, max(1, min(100, int(limit or 10))))
        return {
            "workspace": str(indexer.workspace),
            "results": [
                {
                    "name": r.symbol.name,
                    "kind": r.symbol.kind.value,
                    "file": r.symbol.file_path,
                    "line": r.symbol.line_start,
                    "score": r.score,
                    "match": r.match_type,
                }
                for r in results
            ],
        }

    @app.get("/index/context")
    async def code_context_search(query: str, folder: str = "", max_files: int = 5):
        """Retrieve relevant file overviews for a natural-language coding query."""
        workspace = _resolve_index_workspace(folder)
        if not Path(workspace).is_dir():
            raise HTTPException(status_code=400, detail=f"workspace not found: {workspace}")
        indexer = _get_or_create_code_indexer(workspace)
        await asyncio.to_thread(indexer.index_repository)
        contexts = await asyncio.to_thread(
            indexer.get_context_for_query, query, max(1, min(20, int(max_files or 5)))
        )
        return {
            "ok": True,
            "workspace": str(indexer.workspace),
            "query": query,
            "count": len(contexts),
            "files": contexts,
        }

    @app.get("/skills/list")
    async def list_skills():
        """List all installed skills."""
        from entelechy.core.skill_manager import SkillManager
        import os
        mgr = SkillManager(os.getcwd())
        return {"skills": mgr.get_skill_list()}

    # ------------------------------------------------------------------
    # Skill marketplace (P1-2): discover / search / install / run skills
    # ------------------------------------------------------------------

    @app.get("/skills/market/catalog")
    async def skill_market_catalog():
        """List every locally available skill (built-in / user / project)."""
        mp: SkillMarketplace = _api_state.get("skill_marketplace") or get_marketplace()
        items = mp.list_local()
        return {"count": len(items), "skills": [s.to_dict() for s in items]}

    @app.get("/skills/market/search")
    async def skill_market_search(q: str = "", limit: int = 20):
        """Search the marketplace (local + remote SkillHub, with offline fallback)."""
        mp: SkillMarketplace = _api_state.get("skill_marketplace") or get_marketplace()
        res = await mp.search(q, remote=True, limit=limit)
        return res.to_dict()

    @app.post("/skills/market/install")
    async def skill_market_install(payload: dict):
        mp: SkillMarketplace = _api_state.get("skill_marketplace") or get_marketplace()
        slug = (payload or {}).get("slug") or (payload or {}).get("name")
        source = (payload or {}).get("source", "skillhub")
        if not slug:
            raise HTTPException(status_code=400, detail="missing 'slug'")
        meta = {
            "namespace": (payload or {}).get("namespace", ""),
            "version": (payload or {}).get("version", ""),
            "name": (payload or {}).get("name", ""),
        }
        res = await mp.install(slug, source=source, meta=meta)
        return res.to_dict()

    @app.post("/skills/market/uninstall")
    async def skill_market_uninstall(payload: dict):
        mp: SkillMarketplace = _api_state.get("skill_marketplace") or get_marketplace()
        name = (payload or {}).get("name") or (payload or {}).get("slug")
        if not name:
            raise HTTPException(status_code=400, detail="missing 'name'")
        res = await mp.uninstall(name)
        return res.to_dict()

    @app.post("/skills/market/update")
    async def skill_market_update(payload: dict):
        mp: SkillMarketplace = _api_state.get("skill_marketplace") or get_marketplace()
        name = (payload or {}).get("name")
        if not name:
            raise HTTPException(status_code=400, detail="missing 'name'")
        res = await mp.update(name)
        return res.to_dict()

    @app.post("/skills/market/run")
    async def skill_market_run(payload: dict):
        mp: SkillMarketplace = _api_state.get("skill_marketplace") or get_marketplace()
        name = (payload or {}).get("name")
        if not name:
            raise HTTPException(status_code=400, detail="missing 'name'")
        res = await mp.run(name, args=(payload or {}).get("args"))
        return res.to_dict()

    # ------------------------------------------------------------------
    # P2-1: MCP connectors (servers config + tool call passthrough)
    # ------------------------------------------------------------------
    @app.get("/mcp/servers")
    async def mcp_list_servers():
        from entelechy.tools.mcp_runtime import get_runtime

        return {"servers": await get_runtime().list_servers()}

    @app.post("/mcp/servers")
    async def mcp_add_server(payload: dict):
        from entelechy.tools.mcp_runtime import get_runtime

        try:
            return await get_runtime().add_server(payload or {})
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"MCP 服务器连接失败：{type(exc).__name__}: {exc}"
            ) from exc

    @app.delete("/mcp/servers/{name}")
    async def mcp_remove_server(name: str):
        from entelechy.tools.mcp_runtime import get_runtime

        removed = await get_runtime().remove_server(name)
        return {"ok": True, "removed": removed}

    @app.post("/mcp/servers/{name}/refresh")
    async def mcp_refresh_server(name: str):
        from entelechy.tools.mcp_runtime import get_runtime

        total = await get_runtime().refresh(name)
        return {"ok": True, "tools": total}

    @app.post("/mcp/call")
    async def mcp_call_tool(payload: dict):
        from entelechy.tools.mcp_runtime import get_runtime

        server = str((payload or {}).get("server") or "").strip()
        tool = str((payload or {}).get("tool") or "").strip()
        arguments = (payload or {}).get("arguments") or {}
        if not server or not tool:
            raise HTTPException(status_code=400, detail="server and tool are required")
        try:
            result = await get_runtime().call_tool(server, tool, arguments if isinstance(arguments, dict) else {})
        except (KeyError, ConnectionError) as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"MCP 调用失败：{type(exc).__name__}: {exc}") from exc
        return {"ok": True, "result": result}

    from entelechy.api_approval_routes import register_approval_routes

    register_approval_routes(
        app,
        state=_api_state,
        ensure_run_task=_ensure_run_task,
        is_loopback_client=_is_loopback_client,
        HTTPException=HTTPException,
    )
