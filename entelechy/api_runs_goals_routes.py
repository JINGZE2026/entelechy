"""Tools listing, sandbox status, workspace trust, runs, approvals, checkpoints and goals routes.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

from fastapi import Request

def register_runs_goals_routes(app: FastAPI, *, AgentConfig, Any, HTTPException, _api_state, _ensure_run_task, _get_goal_store, _get_or_create_run_store, build_goal_resume_prompt, logger, os) -> None:
    @app.get("/tools")
    async def list_tools():
        """List built-in and currently active runtime tools.

        A fresh registry contains the deterministic built-in catalog. Session
        agents may add MCP, sub-agent, and promoted-skill tools at runtime, so
        this endpoint merges those live specs and reports the scope explicitly.
        """
        try:
            from entelechy.tools import register_builtin_tools
            from entelechy.tools.registry import ToolRegistry

            cfg: AgentConfig = _api_state["config"]
            reg = ToolRegistry(cfg.tools)
            register_builtin_tools(reg)
            specs = {t.name: t for t in reg.list_tools()}
            for agent in _api_state.get("agents", {}).values():
                for spec in getattr(getattr(agent, "registry", None), "list_tools", lambda: [])():
                    specs.setdefault(spec.name, spec)
            tools = [
                {
                    "name": t.name,
                    "description": t.description,
                    "category": t.category,
                    "source": t.source,
                    "parameters": t.parameters,
                    "requires_confirm": t.requires_confirm,
                    "examples": t.examples,
                    "read_only": t.read_only,
                    "side_effect_scope": t.side_effect_scope,
                    "retry_policy": t.retry_policy,
                    "idempotency_support": t.idempotency_support,
                    "sandbox_requirement": t.sandbox_requirement,
                    "tool_version": t.tool_version,
                    "profiles": t.profiles,
                    "metadata_complete": t.metadata_complete,
                }
                for t in specs.values()
            ]
            categories = sorted({t["category"] for t in tools})
            by_source: dict[str, int] = {}
            for tool in tools:
                source = tool["source"]
                by_source[source] = by_source.get(source, 0) + 1
            return {
                "count": len(tools),
                "builtin_count": sum(1 for t in tools if t["source"] == "builtin"),
                "runtime_count": sum(1 for t in tools if t["source"] != "builtin"),
                "count_scope": "builtins + active session runtime tools",
                "categories": categories,
                "by_source": dict(sorted(by_source.items())),
                "default_profile": getattr(cfg.tools, "default_profile", "core"),
                "profile_stats": reg.all_profile_stats(),
                "tools": tools,
            }
        except Exception as exc:
            logger.exception("Failed to list tools")
            return {"count": 0, "categories": [], "tools": [], "error": str(exc)}

    # ------------------------------------------------------------------
    # Workspace trust (W03)
    # ------------------------------------------------------------------

    @app.get("/sandbox/status")
    async def get_sandbox_status():
        """Report restricted-execution availability and degradation state."""
        from entelechy.core.seatbelt import get_seatbelt_status

        status = get_seatbelt_status()
        return {
            "available": status.available,
            "degraded": status.degraded,
            "backend": status.backend,
            "reason": status.reason,
            "network_default": status.network_default,
            "sandbox": status.to_dict(),
        }

    @app.get("/workspace/trust")
    async def get_workspace_trust(folder: str = ""):
        """Return the trust state for a workspace folder."""
        from entelechy.core.workspace_trust import WorkspaceTrustStore

        cfg = _api_state.get("config")
        workspace = folder or getattr(cfg, "workspace", None) or os.getcwd()
        store = WorkspaceTrustStore()
        status = store.status(workspace)
        return {
            "workspace": store.normalize(workspace),
            "status": status,
            "trusted": status == "trusted",
            "project_instructions_allowed": store.project_instructions_allowed(workspace),
            "auto_execution_allowed": store.auto_execution_allowed(workspace),
        }

    @app.post("/workspace/trust")
    async def set_workspace_trust(request: Request):
        """Mark a workspace as trusted or untrusted."""
        from entelechy.core.workspace_trust import WorkspaceTrustStore

        try:
            data = await request.json()
        except Exception:
            raise HTTPException(status_code=400, detail="JSON body with 'folder' is required")
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        folder = str(data.get("folder") or data.get("workspace") or "").strip()
        if not folder:
            raise HTTPException(status_code=400, detail="folder is required")
        store = WorkspaceTrustStore()
        if bool(data.get("trusted", True)):
            result = store.trust(folder)
        else:
            result = store.untrust(folder)
        result["workspace"] = store.normalize(folder)
        result["status"] = store.status(folder)
        result["trusted"] = result["status"] == "trusted"
        result["project_instructions_allowed"] = store.project_instructions_allowed(folder)
        result["auto_execution_allowed"] = store.auto_execution_allowed(folder)
        return result

    @app.get("/runs/active")
    async def list_active_runs(limit: int = 50):
        """List non-terminal runs so the desktop UI can show live task state in the sidebar."""
        store = _get_or_create_run_store()
        items: list[dict[str, Any]] = []
        for status in ("running", "waiting_approval", "paused", "queued"):
            for run in store.list_runs(status=status, limit=max(1, min(limit, 100))):
                spec = run.get("spec") if isinstance(run.get("spec"), dict) else {}
                items.append({
                    "run_id": run.get("run_id"),
                    "session_id": run.get("session_id"),
                    "status": run.get("status"),
                    "task": (spec or {}).get("task") or "",
                    "created_at": run.get("created_at"),
                    "updated_at": run.get("updated_at"),
                })
        items.sort(key=lambda x: float(x.get("updated_at") or 0), reverse=True)
        return {"runs": items[: max(1, min(limit, 100))]}

    @app.get("/runs/{run_id}")
    async def get_run_detail(run_id: str):
        """Return canonical run state, invocations, approvals and transcript."""
        store = _get_or_create_run_store()
        run = store.get_run(run_id)
        if run is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        return {
            "run": run,
            "invocations": store.list_tool_invocations(run_id),
            "approvals": store.list_approvals(run_id),
            "transcript": store.get_transcript(run_id),
        }

    @app.get("/approvals/pending")
    async def list_pending_approvals(session_id: str | None = None, run_id: str | None = None):
        """List pending approvals (survives restarts; used by desktop UI)."""
        store = _get_or_create_run_store()
        approvals = store.list_approvals(run_id, pending_only=True)
        items = []
        for approval in approvals:
            run = store.get_run(approval["run_id"]) or {}
            if session_id and run.get("session_id") != session_id:
                continue
            inv = store.get_tool_invocation(approval["invocation_id"]) or {}
            spec = run.get("spec") if isinstance(run.get("spec"), dict) else {}
            from entelechy.core.approval_preview import preview_for_approval

            items.append({
                **approval,
                "arguments": inv.get("arguments") or {},
                "preview": preview_for_approval(approval, inv, run),
                "session_id": run.get("session_id"),
                "run_status": run.get("status"),
                "folder": spec.get("folder", "") if isinstance(spec, dict) else "",
                "task": spec.get("task") if isinstance(spec, dict) else None,
            })
        return {"approvals": items, "count": len(items)}

    @app.get("/runs/{run_id}/events")
    async def stream_run(run_id: str, request: Request, after: int = 0, follow: bool = True, format: str = "v1"):
        """SSE replay of committed RunEvent v1 (or legacy phase/answer events)."""
        from fastapi.responses import StreamingResponse
        from entelechy.core.run_events import format_sse, stream_legacy_events, stream_run_events
        from entelechy.core.run_store import RunStore

        if format not in {"v1", "legacy"}:
            raise HTTPException(status_code=400, detail="format must be 'v1' or 'legacy'")
        store = _api_state.get("run_store")
        if store is None:
            cfg = _api_state.get("config")
            if cfg is None:
                raise HTTPException(status_code=503, detail="RunStore not initialized")
            store = RunStore(cfg.memory.db_path)
            _api_state["run_store"] = store
        if store.get_run(run_id) is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        last_event_id = request.headers.get("last-event-id")

        async def _gen():
            if format == "legacy":
                async for ev in stream_legacy_events(
                    store, run_id, after_seq=after, last_event_id=last_event_id, follow=follow
                ):
                    yield format_sse(ev, event_id=ev.get("seq"))
            else:
                async for ev in stream_run_events(
                    store, run_id, after_seq=after, last_event_id=last_event_id, follow=follow
                ):
                    yield format_sse(ev, event_id=ev["seq"])

        return StreamingResponse(
            _gen(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    def _require_run_store():
        from entelechy.core.run_store import RunStore

        store = _api_state.get("run_store")
        if store is None:
            cfg = _api_state.get("config")
            if cfg is None:
                raise HTTPException(status_code=503, detail="RunStore not initialized")
            store = RunStore(cfg.memory.db_path)
            _api_state["run_store"] = store
        return store

    @app.post("/runs/{run_id}/cancel")
    async def cancel_run_endpoint(run_id: str, request: Request):
        """Persist a cancellation request; never starts new side effects."""
        from entelechy.core.run_store import RunNotFoundError

        store = _require_run_store()
        try:
            body = await request.json()
        except Exception:
            body = {}
        reason = str((body or {}).get("reason") or "user_cancelled") if isinstance(body, dict) else "user_cancelled"
        try:
            return store.cancel_run(run_id, reason=reason)
        except RunNotFoundError:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")

    @app.post("/runs/{run_id}/pause")
    async def pause_run_endpoint(run_id: str):
        """Request pause; runner pauses at the next safe commit point."""
        from entelechy.core.run_store import RunNotFoundError

        store = _require_run_store()
        try:
            return store.request_pause(run_id)
        except RunNotFoundError:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")

    @app.post("/runs/{run_id}/resume")
    async def resume_run_endpoint(run_id: str):
        """Resume a paused run (same Run id and event sequence)."""
        from entelechy.core.run_store import RunConflictError, RunNotFoundError

        store = _require_run_store()
        try:
            resumed = store.resume_run(run_id)
        except RunNotFoundError:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        except RunConflictError as exc:
            raise HTTPException(status_code=409, detail=str(exc))
        # Resuming is a control action, not a passive status flip: schedule the
        # canonical runner so the same Run continues without re-sending a task.
        run = store.get_run(run_id) or {}
        if run.get("status") in {"queued", "running"}:
            spec = run.get("spec") if isinstance(run.get("spec"), dict) else {}
            folder = str(spec.get("folder") or "")
            try:
                await _ensure_run_task(
                    run_id,
                    run.get("session_id") or "default",
                    folder=folder,
                    auto_confirm=False,
                )
            except Exception:  # noqa: BLE001
                logger.exception("Failed to schedule resume for run %s", run_id)
        return resumed

    @app.get("/runs/{run_id}/checkpoints")
    async def list_run_checkpoints_endpoint(run_id: str):
        """P0-2: list event-sourced checkpoints for a run."""
        from entelechy.core.run_store import RunNotFoundError

        store = _require_run_store()
        if store.get_run(run_id) is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        return {"run_id": run_id, "checkpoints": store.list_checkpoints(run_id)}

    @app.post("/runs/{run_id}/checkpoint")
    async def create_run_checkpoint_endpoint(run_id: str, request: Request):
        """P0-2: append a checkpoint marker (event seq is the rewind address)."""
        from entelechy.core.run_store import RunNotFoundError

        store = _require_run_store()
        try:
            body = await request.json()
        except Exception:
            body = {}
        label = str((body or {}).get("label") or "") if isinstance(body, dict) else ""
        try:
            return store.checkpoint_run(run_id, label=label)
        except RunNotFoundError:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")

    @app.post("/runs/{run_id}/rewind")
    async def rewind_run_endpoint(run_id: str, request: Request):
        """P0-2: event-sourced rewind to a checkpoint/event seq (append-only)."""
        from entelechy.core.run_store import RunConflictError, RunNotFoundError

        store = _require_run_store()
        try:
            body = await request.json()
        except Exception:
            body = {}
        if not isinstance(body, dict) or "to_seq" not in body:
            raise HTTPException(status_code=422, detail="to_seq is required")
        try:
            return store.rewind_run(
                run_id, int(body.get("to_seq")), reason=str(body.get("reason") or "")
            )
        except RunNotFoundError:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        except (RunConflictError, ValueError) as exc:
            raise HTTPException(status_code=409, detail=str(exc))

    @app.post("/runs/{run_id}/fork")
    async def fork_run_endpoint(run_id: str, request: Request):
        """P0-2: fork a run at an event seq into a new paused run."""
        from entelechy.core.run_store import RunNotFoundError

        store = _require_run_store()
        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        at_seq = body.get("at_seq")
        try:
            return store.fork_run(
                run_id,
                at_seq=int(at_seq) if at_seq is not None else None,
                session_id=str(body.get("session_id") or "") or None,
            )
        except RunNotFoundError:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")

    from entelechy.api.observability import register_observability_routes

    register_observability_routes(
        app,
        state=_api_state,
        require_run_store=_require_run_store,
        get_run_store=_get_or_create_run_store,
    )

    @app.get("/goals")
    async def list_goals_endpoint(
        session_id: str | None = None, resumable_only: bool = False, limit: int = 50
    ):
        """C7: list persisted goals (newest first; resumable_only for the continue entry)."""
        goal_store, store = _get_goal_store()
        goals = goal_store.list(
            session_id=session_id, resumable_only=resumable_only, limit=limit
        )
        for goal in goals:
            run = store.get_run(str(goal.get("run_id") or "")) or {}
            goal["run_status"] = run.get("status")
        return {"goals": goals, "count": len(goals)}

    @app.post("/goals/{goal_id}/resume")
    async def resume_goal_endpoint(goal_id: str):
        """C7: 断点续跑 — 暂停/预算超限复用原 run；失败/中断新建续跑 run。"""
        from entelechy.core.run_store import RunConflictError
        from entelechy.core.runner import AgentRuntimePolicy
        from entelechy.tools.profiles import resolve_task_profile

        goal_store, store = _get_goal_store()
        goal = goal_store.get(goal_id)
        if goal is None:
            raise HTTPException(status_code=404, detail=f"Goal not found: {goal_id}")
        if goal.get("status") == "completed":
            raise HTTPException(status_code=409, detail="goal already completed")
        session_id = str(goal.get("session_id") or "default")
        folder = str(goal.get("folder") or "")
        run_id = str(goal.get("run_id") or "")
        run = store.get_run(run_id) or {}
        status = str(run.get("status") or "")
        mode = "same_run"
        if status in {"paused", "budget_exceeded"}:
            try:
                store.resume_run(run_id)
            except RunConflictError as exc:
                raise HTTPException(status_code=409, detail=str(exc))
            goal_store.mark_resumed(goal_id, status="running")
        elif status in {"queued", "running", "waiting_approval"}:
            goal_store.mark_resumed(goal_id, status="running")
        else:
            # failed / cancelled / missing run → 新建续跑 run（保留原 goal 行，指向新 run）。
            mode = "new_run"
            prompt = build_goal_resume_prompt(goal)
            cfg = _api_state.get("config")
            policy_dict = (
                AgentRuntimePolicy.from_config(cfg).to_dict()
                if cfg is not None else AgentRuntimePolicy().to_dict()
            )
            selected_profile = resolve_task_profile(prompt, policy_dict, None)
            spec = {
                "task": prompt,
                "project": "default",
                "folder": folder,
                "file_ids": [],
                "tool_profile": selected_profile,
                "resumed_from_goal": goal_id,
            }
            new_run = store.create_run(
                session_id=session_id, kind="native_agent", spec=spec, policy=policy_dict
            )
            run_id = new_run["run_id"]
            store.add_run_message(run_id, session_id, "user", prompt)
            goal_store.mark_resumed(goal_id, new_run_id=run_id, status="running")
        try:
            await _ensure_run_task(run_id, session_id, folder=folder, auto_confirm=False)
        except Exception:  # noqa: BLE001
            logger.exception("Failed to schedule resumed goal run %s", run_id)
        return {
            "goal": goal_store.get(goal_id),
            "run_id": run_id,
            "mode": mode,
            "run": store.get_run(run_id),
        }
