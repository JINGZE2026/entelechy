"""Automations, swarm, deep research, background tasks and research stream routes.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

from entelechy.api_server import (
    AutomationCreate,
)

def register_automations_research_routes(app: FastAPI, *, StreamingResponse, AutomationEngine, HTTPException, Path, _api_state, _get_native_runtime, _get_or_create_run_store, _schedule_session_summary, _serialize_automation, asyncio, json, logger, os) -> None:
    # ------------------------------------------------------------------
    # Automations (scheduled background tasks)
    # ------------------------------------------------------------------

    @app.get("/automations")
    async def list_automations():
        """List all scheduled automations."""
        engine: AutomationEngine = _api_state["automation_engine"]
        items = await engine.list_all()
        return {"count": len(items), "automations": [_serialize_automation(a) for a in items]}

    @app.post("/automations")
    async def create_automation(req: AutomationCreate):
        """Create a scheduled automation."""
        engine: AutomationEngine = _api_state["automation_engine"]
        try:
            a = await engine.create(
                name=req.name,
                prompt=req.prompt,
                schedule_type=req.schedule_type,
                at=req.at,
                interval_seconds=req.interval_seconds,
                hour=req.hour,
                minute=req.minute,
                weekdays=req.weekdays,
                enabled=req.enabled,
                notify=req.notify,
                notify_channel=req.notify_channel,
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return _serialize_automation(a)

    @app.get("/automations/{auto_id}")
    async def get_automation(auto_id: str):
        """Get a single automation."""
        engine: AutomationEngine = _api_state["automation_engine"]
        a = await engine.get(auto_id)
        if a is None:
            raise HTTPException(status_code=404, detail="automation not found")
        return _serialize_automation(a)

    @app.delete("/automations/{auto_id}")
    async def delete_automation(auto_id: str):
        """Delete an automation."""
        engine: AutomationEngine = _api_state["automation_engine"]
        ok = await engine.delete(auto_id)
        return {"deleted": ok, "id": auto_id}

    @app.post("/automations/{auto_id}/toggle")
    async def toggle_automation(auto_id: str, payload: dict | None = None):
        """Enable or disable an automation."""
        engine: AutomationEngine = _api_state["automation_engine"]
        enabled = bool((payload or {}).get("enabled", True))
        a = await engine.set_enabled(auto_id, enabled)
        if a is None:
            raise HTTPException(status_code=404, detail="automation not found")
        return _serialize_automation(a)

    @app.post("/automations/{auto_id}/run")
    async def run_automation_now(auto_id: str):
        """Force-run an automation immediately (independent of its schedule)."""
        engine: AutomationEngine = _api_state["automation_engine"]
        a = await engine.force_run(auto_id)
        if a is None:
            raise HTTPException(status_code=404, detail="automation not found")
        return _serialize_automation(a)

    # ------------------------------------------------------------------
    # Parallel multi-agent & Deep research (P1-1 / P1-3)
    # ------------------------------------------------------------------

    @app.post("/swarm/run")
    async def swarm_run(payload: dict):
        """Dispatch a task to a parallel specialist swarm and return the merged answer."""
        task = payload.get("task") or payload.get("query") or ""
        if not task:
            raise HTTPException(status_code=400, detail="'task' is required")
        roles = payload.get("roles")
        synthesize = payload.get("synthesize", True)
        max_concurrent = max(1, min(int(payload.get("max_concurrent", 4)), 32))
        timeout_per = max(1.0, min(float(payload.get("timeout_per", 180.0)), 3600.0))
        from entelechy.config import AgentConfig
        from entelechy.core.native_subagent import run_parallel_subagents
        from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner

        cfg = _api_state.get("config") or AgentConfig.load_default()
        session_id = str(payload.get("session_id") or "swarm")
        runtime = _get_native_runtime(session_id)
        agent_cfg = getattr(runtime, "config", None) or cfg
        policy = AgentRuntimePolicy.from_config(agent_cfg)
        try:
            from dataclasses import replace as _dc_replace

            policy = _dc_replace(policy, enable_planning=False, enable_rubric_gate=False)
        except Exception:  # noqa: BLE001
            pass
        runner = NativeAgentRunner(
            store=_get_or_create_run_store(),
            gateway=getattr(runtime, "llm", None),
            executor=getattr(runtime, "executor", None),
            policy=policy,
            worker_id="swarm-native",
            tool_profile=getattr(agent_cfg.tools, "default_profile", "core") or "core",
            context={
                "workspace": str(getattr(agent_cfg, "workspace", None) or os.getcwd()),
                "session_id": session_id,
            },
        )
        native_res = await run_parallel_subagents(
            runner, task=task, roles=roles, synthesize=synthesize,
            max_concurrent=max_concurrent, timeout_per=timeout_per,
        )
        return {
            "success": native_res["success"],
            "task": task,
            "synthesis": native_res["synthesis"],
            "sub_results": [
                {
                    "role": s["role"],
                    "answer": str(s.get("answer") or "")[:3000],
                    "ok": s["ok"],
                    "error": s.get("error"),
                    "elapsed": s.get("elapsed"),
                    "run_id": s.get("run_id"),
                    "session_id": s.get("session_id"),
                }
                for s in native_res["sub_results"]
            ],
            "duration": native_res["duration"],
            "engine": "native",
        }

    @app.post("/swarm/retry")
    async def swarm_retry(payload: dict):
        """Retry failed swarm roles from a generated manifest only."""
        manifest_raw = payload.get("manifest_path") or ""
        if not manifest_raw:
            raise HTTPException(status_code=400, detail="'manifest_path' is required")
        from entelechy.generated import get_generated_dir
        from entelechy.config import AgentConfig
        from entelechy.swarm.parallel import ParallelSwarm

        generated_root = get_generated_dir().resolve()
        manifest = Path(manifest_raw).expanduser().resolve()
        try:
            manifest.relative_to(generated_root)
        except ValueError:
            raise HTTPException(status_code=403, detail="manifest must be inside generated output")
        if manifest.name != "manifest.json" or not manifest.is_file():
            raise HTTPException(status_code=404, detail="manifest not found")
        swarm, previous = ParallelSwarm.from_manifest(manifest, AgentConfig.load_default())
        try:
            result = await swarm.retry_failed(
                previous,
                timeout_per=max(1.0, min(float(payload.get("timeout_per", 180.0)), 3600.0)),
                synthesize=bool(payload.get("synthesize", True)),
            )
        finally:
            await swarm.close()
        return result.to_dict()

    @app.post("/research/plan")
    async def research_plan(payload: dict):
        """Suggest an editable research outline (3-4 facets) for a topic."""
        topic = str(payload.get("topic") or "").strip()
        if not topic:
            raise HTTPException(status_code=400, detail="'topic' is required")
        from entelechy.config import AgentConfig
        from entelechy.research.deep_research import plan_facets

        cfg = AgentConfig.load_default()
        facets = await plan_facets(topic, cfg)
        return {"topic": topic, "facets": facets}

    @app.post("/research/facet")
    async def research_facet_single(payload: dict):
        """Run/retry a single research facet (used by outline editing & re-run UI)."""
        facet = str(payload.get("facet") or payload.get("query") or "").strip()
        if not facet:
            raise HTTPException(status_code=400, detail="'facet' is required")
        max_sources = int(payload.get("max_sources", 6))
        timeout_per = float(payload.get("timeout_per", 180.0))
        from entelechy.config import AgentConfig
        from entelechy.research.deep_research import research_facet

        cfg = AgentConfig.load_default()
        return await research_facet(facet, cfg, max_sources=max_sources, timeout_per=timeout_per)

    @app.post("/research/run")
    async def research_run(payload: dict):
        """Run the deep-research flow on a topic and return a cited markdown report."""
        topic = payload.get("topic") or payload.get("query") or ""
        if not topic:
            raise HTTPException(status_code=400, detail="'topic' is required")
        max_sources = int(payload.get("max_sources", 8))
        facets = payload.get("facets")
        from entelechy.config import AgentConfig
        from entelechy.research.deep_research import run_deep_research

        cfg = AgentConfig.load_default()
        extra = {"export_pptx": True} if payload.get("export_pptx") else {}
        return await run_deep_research(
            topic, cfg, max_sources=max_sources, facets=facets, **extra
        )

    # ------------------------------------------------------------------
    # Background / async tasks (parallel sub-agents)
    # ------------------------------------------------------------------

    @app.post("/tasks/background")
    async def spawn_background_task(payload: dict):
        """Spawn a background sub-agent task. Returns immediately with a handle."""
        prompt = payload.get("prompt") or ""
        if not prompt:
            raise HTTPException(status_code=400, detail="'prompt' is required")
        session_id = payload.get("session_id") or "default"
        title = payload.get("title") or "后台任务"
        depth = int(payload.get("depth", 0))
        priority = int(payload.get("priority", 0))
        max_retries = int(payload.get("max_retries", 1))
        depends_on = payload.get("depends_on") or []
        if not isinstance(depends_on, list):
            raise HTTPException(status_code=400, detail="depends_on 必须是任务 ID 数组")
        parent_task_id = payload.get("parent_task_id")
        manager = _api_state["background_tasks"]
        try:
            task = manager.spawn(session_id=session_id, prompt=prompt, title=title, depth=depth,
                                 priority=priority, max_retries=max_retries, depends_on=depends_on,
                                 parent_task_id=parent_task_id)
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"task": task.to_dict()}

    @app.get("/tasks/background")
    async def list_background_tasks(session_id: str | None = None):
        manager = _api_state["background_tasks"]
        return {"tasks": [t.to_dict() for t in manager.list_tasks(session_id)]}

    @app.get("/tasks/background/{task_id}")
    async def get_background_task(task_id: str):
        manager = _api_state["background_tasks"]
        task = manager.get(task_id)
        if task is None:
            raise HTTPException(status_code=404, detail=f"Unknown task: {task_id}")
        return {"task": task.to_dict(), "events": manager.replay(task_id)}

    @app.get("/tasks/background/{task_id}/stream")
    async def stream_background_task(task_id: str):
        """SSE: replay buffered events, then follow live until terminal state."""
        manager = _api_state["background_tasks"]
        if manager.get(task_id) is None:
            raise HTTPException(status_code=404, detail=f"Unknown task: {task_id}")

        async def _gen():
            try:
                async for event in manager.stream(task_id):
                    yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"
            except Exception as exc:
                logger.exception("background task stream failed")
                yield f"data: {json.dumps({'type': 'error', 'content': str(exc)}, ensure_ascii=False)}\n\n"
            yield f"data: {json.dumps({'type': 'done'}, ensure_ascii=False)}\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")

    @app.post("/tasks/background/{task_id}/cancel")
    async def cancel_background_task(task_id: str):
        manager = _api_state["background_tasks"]
        if manager.get(task_id) is None:
            raise HTTPException(status_code=404, detail=f"Unknown task: {task_id}")
        ok = manager.cancel(task_id)
        return {"cancelled": ok}

    @app.post("/tasks/background/{task_id}/pause")
    async def pause_background_task(task_id: str):
        manager = _api_state["background_tasks"]
        if manager.get(task_id) is None:
            raise HTTPException(status_code=404, detail=f"Unknown task: {task_id}")
        ok = manager.pause(task_id)
        if not ok:
            raise HTTPException(status_code=409, detail="Only queued or running tasks can be paused")
        return {"paused": True, "task": manager.get(task_id).to_dict()}

    @app.post("/tasks/background/{task_id}/resume")
    async def resume_background_task(task_id: str):
        manager = _api_state["background_tasks"]
        if manager.get(task_id) is None:
            raise HTTPException(status_code=404, detail=f"Unknown task: {task_id}")
        task = manager.resume(task_id)
        if task is None:
            raise HTTPException(status_code=409, detail="Only paused tasks can be resumed")
        return {"resumed": True, "task": task.to_dict()}

    @app.post("/tasks/background/{task_id}/retry")
    async def retry_background_task(task_id: str):
        manager = _api_state["background_tasks"]
        if manager.get(task_id) is None:
            raise HTTPException(status_code=404, detail=f"Unknown task: {task_id}")
        task = manager.retry(task_id)
        if task is None:
            raise HTTPException(status_code=409, detail="Only failed or cancelled tasks can be retried")
        return {"task": task.to_dict()}

    @app.post("/research/stream")
    async def research_stream(payload: dict):
        """SSE deep-research: real progress events, then the report.

        Events: {"type":"progress","phase","detail","done","total"} then
                {"type":"done","result":{...}}.
        The final report is also persisted into the session (if supplied) so the
        research lives on in chat history.
        """
        topic = payload.get("topic") or payload.get("query") or ""
        if not topic:
            raise HTTPException(status_code=400, detail="'topic' is required")
        session_id = payload.get("session_id")
        max_sources = int(payload.get("max_sources", 8))
        facets = payload.get("facets")

        import asyncio as _asyncio
        from entelechy.config import AgentConfig
        from entelechy.research.deep_research import run_deep_research

        cfg = AgentConfig.load_default()
        session_mgr = _api_state.get("session_mgr")
        q: _asyncio.Queue = _asyncio.Queue()

        async def _progress(phase: str, detail: str, done: int, total: int) -> None:
            await q.put({"phase": phase, "detail": detail, "done": done, "total": total})

        async def _gen():
            extra = {"export_pptx": True} if payload.get("export_pptx") else {}
            task = _asyncio.create_task(
                run_deep_research(
                    topic, cfg, max_sources=max_sources, facets=facets,
                    on_progress=_progress, **extra,
                )
            )
            # Stream progress until the research task finishes.
            while not task.done():
                try:
                    ev = await _asyncio.wait_for(q.get(), timeout=0.5)
                    yield f"data: {json.dumps({'type': 'progress', **ev}, ensure_ascii=False)}\n\n"
                except _asyncio.TimeoutError:
                    continue
            result = task.result()
            # Persist the report into the session so it survives reloads.
            if session_id and session_mgr is not None:
                try:
                    session_mgr.add_message(
                        session_id, "assistant",
                        f"# 深度研究：{topic}\n\n{result.get('report', '')}",
                    )
                except Exception as exc:
                    logger.warning("research persist failed: %s", exc)
                # SessionEnd hook (claude-mem style): background summary.
                agent = _api_state.get("agents", {}).get(session_id)
                if agent is not None:
                    asyncio.create_task(_schedule_session_summary(session_id, agent))
            yield f"data: {json.dumps({'type': 'done', 'result': result}, ensure_ascii=False)}\n\n"

        return StreamingResponse(_gen(), media_type="text/event-stream")
