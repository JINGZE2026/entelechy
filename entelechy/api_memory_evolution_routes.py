"""Skills, evolution, memory and suggestion routes.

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
    CandidatePromotionRequest,
    MemoryEpisodeUpdate,
    SkillItem,
)

def register_memory_evolution_routes(app: FastAPI, *, AgentConfig, Any, HTTPException, Path, SkillMemory, _api_state, _get_explicit_memory_store, _read_candidate, asyncio, logger, os) -> None:
    @app.get("/skills", response_model=list[SkillItem])
    async def list_skills():
        config: AgentConfig = _api_state["config"]
        skill_memory = SkillMemory(skill_dir=config.evolution.skill_dir)
        all_skills = skill_memory.list_skills()
        return [
            SkillItem(
                name=s.name,
                version=str(s.metadata.get("version", "-")),
                use_count=s.metadata.get("use_count", 0),
                success_rate=s.metadata.get("success_rate", 1.0),
                created_at=s.metadata.get("created_at", "-")[:10],
            )
            for s in all_skills
        ]

    @app.get("/evolution")
    async def evolution_overview(limit: int = 30):
        """Observable state of the self-evolution loop.

        The evolution engine previously ran invisibly — and, before the agent's
        memory wiring was fixed, never ran at all (``_trigger_auto_evolution``
        returned early when ``self.memory`` was ``None``). Surfacing episodes,
        reflections and crystallised skills makes the project's core claim
        verifiable by the user instead of taken on faith.
        """
        import sqlite3 as _sq

        # Prefer the config populated by the lifespan handler; fall back to a
        # freshly loaded default so the endpoint also works under a bare
        # TestClient (whose startup/lifespan never runs) and stays resilient if
        # the server state was somehow reset.
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        db_path = config.memory.db_path
        stats: dict[str, Any] = {
            "episodes": 0,
            "reflections": 0,
            "skills": 0,
            "success_rate": None,
            "success_rate_audited": False,
            "learning_freeze": bool(getattr(config.evolution, "learning_freeze", True)),
        }
        episodes: list[dict] = []
        reflections: list[dict] = []
        error: str | None = None

        def _clip(text: str, n: int = 240) -> str:
            text = (text or "").strip().replace("\n", " ")
            return text if len(text) <= n else text[:n] + "…"

        try:
            with _sq.connect(db_path) as conn:
                conn.row_factory = _sq.Row

                def _count(table: str) -> int:
                    try:
                        return int(conn.execute(f"SELECT COUNT(*) FROM {table}").fetchone()[0])
                    except _sq.Error:
                        return 0

                stats["episodes"] = _count("episodes")
                stats["reflections"] = _count("reflections")

                if stats["episodes"]:
                    ok = int(
                        conn.execute("SELECT COUNT(*) FROM episodes WHERE success = 1").fetchone()[0]
                    )
                    stats["success_rate"] = round(ok / stats["episodes"], 4)
                    for row in conn.execute(
                        "SELECT id, query, response, success, created_at FROM episodes "
                        "ORDER BY id DESC LIMIT ?",
                        (limit,),
                    ):
                        episodes.append(
                            {
                                "id": row["id"],
                                "query": _clip(row["query"], 160),
                                "response": _clip(row["response"]),
                                "success": bool(row["success"]),
                                "created_at": row["created_at"],
                            }
                        )

                if stats["reflections"]:
                    for row in conn.execute(
                        "SELECT id, episode_id, failure_point, root_cause, strategy, "
                        "linked_skill, created_at FROM reflections ORDER BY id DESC LIMIT ?",
                        (limit,),
                    ):
                        reflections.append(
                            {
                                "id": row["id"],
                                "episode_id": row["episode_id"],
                                "failure_point": _clip(row["failure_point"], 160),
                                "root_cause": _clip(row["root_cause"]),
                                "strategy": _clip(row["strategy"]),
                                "linked_skill": row["linked_skill"],
                                "created_at": row["created_at"],
                            }
                        )
        except _sq.Error as exc:  # pragma: no cover - depends on local db state
            error = str(exc)

        skills: list[dict] = []
        try:
            skill_memory = SkillMemory(skill_dir=config.evolution.skill_dir)
            for s in skill_memory.list_skills():
                meta = s.metadata or {}
                skills.append(
                    {
                        "name": s.name,
                        "version": str(meta.get("version", "-")),
                        "use_count": meta.get("use_count", 0),
                        "success_rate": meta.get("success_rate", 1.0),
                        "created_at": str(meta.get("created_at", "-"))[:10],
                        "summary": _clip(meta.get("description") or s.content, 180),
                    }
                )
        except Exception as exc:  # noqa: BLE001 - skills dir may be absent
            if error is None:
                error = str(exc)
        stats["skills"] = len(skills)

        return {
            "ok": error is None,
            "error": error,
            "db_path": db_path,
            "skill_dir": config.evolution.skill_dir,
            "stats": stats,
            "episodes": episodes,
            "reflections": reflections,
            "skills": skills,
        }

    @app.get("/memory/search")
    async def search_memory(query: str = "", limit: int = 20, include_archived: bool = False, project: str = "", tag: str = "", semantic: bool = True):
        """Search durable episodic memory for the Memory Center.

        This endpoint is intentionally read-only.  It exposes the same FTS5
        ranking used by the agent, while clipping payloads for a responsive
        desktop panel and never returning the raw trace unless requested by a
        future audit endpoint.
        """
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        try:
            from entelechy.memory.episodic_store import EpisodicStore

            store = EpisodicStore(db_path=config.memory.db_path)
            q = str(query or "").strip()
            if q:
                rows = await store.search(q, top_k=max(1, min(int(limit), 100))) if semantic else store._fts_search(q, max(1, min(int(limit), 100)))
                import sqlite3 as _sq
                with _sq.connect(config.memory.db_path) as conn:
                    filters = []
                    params: list[object] = []
                    if project: filters.append("project = ?"); params.append(project)
                    if tag: filters.append("(',' || tags || ',') LIKE ?"); params.append(f"%,{tag},%")
                    if not include_archived: filters.append("archived = 0")
                    clause = ("WHERE " + " AND ".join(filters)) if filters else ""
                    ids = {int(r[0]) for r in conn.execute(f"SELECT id FROM episodes {clause}", params)}
                if project or tag or not include_archived:
                    rows = [row for row in rows if int(row.id) in ids]
            else:
                import sqlite3 as _sq
                with _sq.connect(config.memory.db_path) as conn:
                    conn.row_factory = _sq.Row
                    filters = []
                    params: list[object] = []
                    if not include_archived: filters.append("archived = 0")
                    if project: filters.append("project = ?"); params.append(project)
                    if tag: filters.append("(',' || tags || ',') LIKE ?"); params.append(f"%,{tag},%")
                    where = ("WHERE " + " AND ".join(filters)) if filters else ""
                    raw = conn.execute(
                        f"SELECT id, query, response, success, created_at, project, tags, archived FROM episodes {where} ORDER BY id DESC LIMIT ?",
                        (*params, max(1, min(int(limit), 100))),
                    ).fetchall()
                from types import SimpleNamespace
                rows = [
                    SimpleNamespace(
                        id=r["id"], query=r["query"], response=r["response"], project=r["project"], tags=r["tags"].split(",") if r["tags"] else [],
                        success=bool(r["success"]), timestamp=r["created_at"], score=0.0, archived=bool(r["archived"]),
                    )
                    for r in raw
                ]
            return {
                "ok": True,
                "query": q,
                "items": [
                    {
                        "id": int(row.id),
                        "query": str(row.query)[:300],
                        "response": str(row.response)[:600],
                        "success": bool(row.success),
                        "created_at": row.timestamp,
                        "score": float(getattr(row, "score", 0.0) or 0.0),
                        "project": getattr(row, "project", project or "default"),
                        "tags": getattr(row, "tags", []),
                        "archived": bool(getattr(row, "archived", False)),
                    }
                    for row in rows
                ],
            }
        except Exception as exc:  # noqa: BLE001
            logger.exception("Memory search failed")
            return {"ok": False, "query": str(query or ""), "items": [], "error": str(exc)}

    @app.patch("/memory/episodes/{episode_id}")
    async def update_memory_episode(episode_id: int, req: MemoryEpisodeUpdate):
        """Edit or archive one durable memory entry."""
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        import sqlite3 as _sq
        fields: list[str] = []
        values: list[Any] = []
        if req.query is not None:
            fields.append("query = ?"); values.append(req.query.strip())
        if req.response is not None:
            fields.append("response = ?"); values.append(req.response.strip())
        if req.archived is not None:
            fields.append("archived = ?"); values.append(1 if req.archived else 0)
        if not fields:
            raise HTTPException(status_code=400, detail="没有可更新字段")
        values.append(int(episode_id))
        try:
            with _sq.connect(config.memory.db_path) as conn:
                cur = conn.execute(f"UPDATE episodes SET {', '.join(fields)} WHERE id = ?", values)
                if cur.rowcount == 0:
                    raise HTTPException(status_code=404, detail="记忆不存在")
                conn.commit()
            return {"ok": True, "id": int(episode_id), "archived": req.archived}
        except HTTPException:
            raise
        except _sq.Error as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.delete("/memory/episodes/{episode_id}")
    async def delete_memory_episode(episode_id: int):
        """Permanently delete one memory entry and its linked reflections."""
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        import sqlite3 as _sq
        try:
            with _sq.connect(config.memory.db_path) as conn:
                cur = conn.execute("DELETE FROM episodes WHERE id = ?", (int(episode_id),))
                conn.execute("DELETE FROM reflections WHERE episode_id = ?", (int(episode_id),))
                if cur.rowcount == 0:
                    raise HTTPException(status_code=404, detail="记忆不存在")
                conn.commit()
            return {"ok": True, "id": int(episode_id)}
        except HTTPException:
            raise
        except _sq.Error as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.patch("/evolution/reflections/{reflection_id}")
    async def update_evolution_reflection(reflection_id: int, req: dict):
        """Edit one reflection (failure point / root cause / strategy)."""
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        import sqlite3 as _sq

        fields: list[str] = []
        values: list[Any] = []
        for key in ("failure_point", "root_cause", "strategy"):
            if req.get(key) is not None:
                fields.append(f"{key} = ?")
                values.append(str(req[key]).strip())
        if not fields:
            raise HTTPException(status_code=400, detail="没有可更新字段")
        values.append(int(reflection_id))
        try:
            with _sq.connect(config.memory.db_path) as conn:
                cur = conn.execute(f"UPDATE reflections SET {', '.join(fields)} WHERE id = ?", values)
                if cur.rowcount == 0:
                    raise HTTPException(status_code=404, detail="反思不存在")
                conn.commit()
            return {"ok": True, "id": int(reflection_id)}
        except HTTPException:
            raise
        except _sq.Error as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.delete("/evolution/reflections/{reflection_id}")
    async def delete_evolution_reflection(reflection_id: int):
        """Delete one reflection."""
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        import sqlite3 as _sq

        try:
            with _sq.connect(config.memory.db_path) as conn:
                cur = conn.execute("DELETE FROM reflections WHERE id = ?", (int(reflection_id),))
                if cur.rowcount == 0:
                    raise HTTPException(status_code=404, detail="反思不存在")
                conn.commit()
            return {"ok": True, "id": int(reflection_id)}
        except HTTPException:
            raise
        except _sq.Error as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.patch("/evolution/skills/{name}")
    async def update_evolution_skill(name: str, req: dict):
        """Update the human-readable summary stored in a skill's meta.json."""
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        import json as _json

        summary = req.get("summary")
        if summary is None:
            raise HTTPException(status_code=400, detail="summary is required")
        meta_path = os.path.join(config.evolution.skill_dir, name, "meta.json")
        if not os.path.isfile(meta_path):
            raise HTTPException(status_code=404, detail="技能不存在")
        try:
            with open(meta_path, "r", encoding="utf-8") as fh:
                meta = _json.load(fh)
            meta["description"] = str(summary).strip()
            with open(meta_path, "w", encoding="utf-8") as fh:
                _json.dump(meta, fh, ensure_ascii=False, indent=2)
            return {"ok": True, "name": name}
        except (OSError, ValueError) as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.delete("/evolution/skills/{name}")
    async def delete_evolution_skill(name: str):
        """Archive a crystallised skill (moved to <skill_dir>/_archive/<name>)."""
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        import json as _json
        import shutil as _shutil
        import time as _time

        root = Path(config.evolution.skill_dir)
        src = root / name
        if not src.is_dir():
            raise HTTPException(status_code=404, detail="技能不存在")
        dest = root / "_archive" / name
        try:
            dest.parent.mkdir(parents=True, exist_ok=True)
            if dest.exists():
                _shutil.rmtree(dest)
            _shutil.move(str(src), str(dest))
            (dest / ".archive_provenance.json").write_text(
                _json.dumps({"archived_at": _time.time(), "reason": "user_archived"}, ensure_ascii=False),
                encoding="utf-8",
            )
            return {"ok": True, "name": name, "archived": True}
        except OSError as exc:
            raise HTTPException(status_code=500, detail=str(exc)) from exc

    @app.get("/evolution/candidates")
    async def list_evolution_candidates(status: str | None = None):
        """List isolated skill candidates awaiting evidence-backed promotion."""
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        candidate_dir = Path(config.evolution.skill_dir) / "_candidates"
        items: list[dict[str, Any]] = []
        if candidate_dir.is_dir():
            for path in sorted(candidate_dir.glob("*.json"), key=lambda p: p.stat().st_mtime, reverse=True):
                try:
                    candidate = _read_candidate(path.stem, config.evolution.skill_dir)
                except HTTPException:
                    continue
                if status and candidate.status != status:
                    continue
                items.append({
                    "candidate_id": candidate.candidate_id,
                    "name": candidate.name,
                    "content": candidate.content,
                    "preconditions": candidate.preconditions,
                    "plan": candidate.plan,
                    "tools": candidate.tools,
                    "validators": candidate.validators,
                    "permissions": candidate.permissions,
                    "fallback": candidate.fallback,
                    "source_task_id": candidate.source_task_id,
                    "evidence_ids": candidate.evidence_ids,
                    "status": candidate.status,
                    "created_at": candidate.created_at,
                })
        return {"candidates": items, "count": len(items)}

    @app.post("/evolution/candidates/{candidate_id}/promote")
    async def promote_evolution_candidate(candidate_id: str, req: CandidatePromotionRequest):
        """Promote a candidate only after explicit deterministic evidence."""
        if req.regression_passed > req.regression_total:
            raise HTTPException(status_code=400, detail="regression_passed cannot exceed regression_total")
        if req.attack_passed > req.attack_total:
            raise HTTPException(status_code=400, detail="attack_passed cannot exceed attack_total")
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        candidate = _read_candidate(candidate_id, config.evolution.skill_dir)
        if candidate.status == "promoted":
            raise HTTPException(status_code=409, detail="Candidate already promoted")

        from entelechy.evolution.promotion_gate import PromotionEvidence, PromotionGate

        evidence = PromotionEvidence(
            regression_total=req.regression_total,
            regression_passed=req.regression_passed,
            attack_total=req.attack_total,
            attack_passed=req.attack_passed,
            transfer_gain_confirmed=req.transfer_gain_confirmed,
            judge_approved=req.judge_approved,
            evidence_ids=req.evidence_ids,
        )

        def _register_promoted(name: str, content: str) -> bool:
            agents = _api_state.get("agents", {})
            if not agents:
                return True
            registered = False
            for agent in agents.values():
                try:
                    agent.registry.register_skill(name, content)
                    registered = True
                except Exception:
                    logger.warning("Failed to register promoted skill in session", exc_info=True)
            return registered

        from entelechy.evolution.candidate_safety import snapshot_before_promote

        await asyncio.to_thread(
            snapshot_before_promote, config.evolution.skill_dir, candidate.name, candidate.candidate_id
        )
        decision = PromotionGate(SkillMemory(config.evolution.skill_dir)).promote(
            candidate,
            evidence,
            baseline_permissions=req.baseline_permissions,
            on_promoted=_register_promoted,
        )
        if not decision.passed:
            return {
                "promoted": False,
                "candidate_id": decision.candidate_id,
                "status": decision.status,
                "reasons": decision.reasons,
            }
        return {
            "promoted": True,
            "candidate_id": decision.candidate_id,
            "status": decision.status,
            "reasons": [],
            "skill": {
                "name": decision.promoted_skill.name if decision.promoted_skill else candidate.name,
                "path": decision.promoted_skill.path if decision.promoted_skill else None,
            },
        }

    @app.post("/evolution/candidates")
    async def stage_evolution_candidate(request: Request):
        """Stage a candidate in the isolated area with evidence refs (never auto-promotes)."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="candidate staging requires a local client")
        from entelechy.evolution.candidate_safety import stage_candidate

        data = await request.json()
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        try:
            candidate = await asyncio.to_thread(
                stage_candidate,
                config.evolution.skill_dir,
                name=str(data.get("name") or ""),
                content=str(data.get("content") or ""),
                evidence_ids=list(data.get("evidence_ids") or []),
                source_task_id=data.get("source_task_id"),
                plan=str(data.get("plan") or ""),
                preconditions=list(data.get("preconditions") or []),
                tools=list(data.get("tools") or []),
                validators=list(data.get("validators") or []),
                permissions=list(data.get("permissions") or []),
                fallback=str(data.get("fallback") or ""),
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"isolated": True, "promoted": False, "candidate": candidate}

    @app.post("/evolution/candidates/{candidate_id}/rollback")
    async def rollback_evolution_candidate(candidate_id: str, request: Request):
        """Explicit rollback of a promoted candidate (restore snapshot or remove skill)."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="candidate rollback requires a local client")
        from entelechy.evolution.candidate_safety import rollback_promoted_candidate

        config: AgentConfig = _api_state.get("config") or AgentConfig.load_default()
        try:
            result = await asyncio.to_thread(
                rollback_promoted_candidate, config.evolution.skill_dir, candidate_id
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        except FileNotFoundError:
            raise HTTPException(status_code=404, detail="candidate not found")
        return result

    # ------------------------------------------------------------------
    # W14: explicit memory, project controls and shadow retrieval
    # ------------------------------------------------------------------
    @app.get("/memory/explicit")
    async def list_explicit_memories(
        project: str | None = None,
        kind: str | None = None,
        include_deleted: bool = False,
        include_expired: bool = False,
    ):
        store = _get_explicit_memory_store()
        items = store.list_memories(
            project=project, kind=kind, include_deleted=include_deleted, include_expired=include_expired
        )
        return {"memories": items, "count": len(items)}

    @app.post("/memory/explicit")
    async def add_explicit_memory(request: Request):
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="memory write requires a local client")
        data = await request.json()
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        store = _get_explicit_memory_store()
        try:
            memory = store.add(
                str(data.get("kind") or ""),
                str(data.get("content") or ""),
                project=str(data.get("project") or "*"),
                source=str(data.get("source") or "user"),
                source_ref=data.get("source_ref"),
                expires_at=data.get("expires_at"),
                metadata=data.get("metadata") if isinstance(data.get("metadata"), dict) else {},
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return memory

    @app.get("/memory/explicit/{memory_id}")
    async def get_explicit_memory(memory_id: str, include_deleted: bool = False):
        memory = _get_explicit_memory_store().get(memory_id, include_deleted=include_deleted)
        if memory is None:
            raise HTTPException(status_code=404, detail="memory not found")
        return {"memory": memory, "versions": _get_explicit_memory_store().versions(memory_id)}

    @app.post("/memory/explicit/{memory_id}")
    async def update_explicit_memory(memory_id: str, request: Request):
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="memory write requires a local client")
        data = await request.json()
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        store = _get_explicit_memory_store()
        changes = {k: data[k] for k in ("kind", "content", "project", "expires_at", "metadata") if k in data}
        try:
            memory = store.update(memory_id, **changes)
        except KeyError:
            raise HTTPException(status_code=404, detail="memory not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return {"memory": memory, "versions": store.versions(memory_id)}

    @app.delete("/memory/explicit/{memory_id}")
    async def delete_explicit_memory(memory_id: str, request: Request, hard: bool = False):
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="memory write requires a local client")
        store = _get_explicit_memory_store()
        if hard:
            purged = store.purge(memory_id)
            if not purged:
                raise HTTPException(status_code=404, detail="memory not found")
            return {"ok": True, "memory_id": memory_id, "hard": True, "purged": True}
        try:
            tombstone = store.delete(memory_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="memory not found")
        return {"ok": True, "tombstone": tombstone, "versions": store.versions(memory_id)}

    @app.post("/memory/explicit-index/rebuild")
    async def rebuild_explicit_memory_index(request: Request):
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="memory rebuild requires a local client")
        return _get_explicit_memory_store().rebuild_index()

    @app.get("/memory/projects/controls")
    async def explicit_memory_project_controls():
        return {"controls": _get_explicit_memory_store().project_controls()}

    @app.post("/memory/projects/disable")
    async def disable_memory_project(request: Request):
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="memory write requires a local client")
        data = await request.json()
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        try:
            result = _get_explicit_memory_store().set_project_disabled(
                str(data.get("project") or ""), bool(data.get("disabled", True))
            )
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))
        return result

    @app.post("/memory/shadow/retrieve")
    async def shadow_memory_retrieve(request: Request):
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="shadow retrieval requires a local client")
        data = await request.json()
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        query = str(data.get("query") or "")
        if not query.strip():
            raise HTTPException(status_code=400, detail="query is required")
        return _get_explicit_memory_store().shadow_retrieve(
            query, str(data.get("project") or ""), top_k=max(1, min(50, int(data.get("top_k", 5) or 5)))
        )

    @app.get("/memory/shadow/logs")
    async def shadow_memory_logs(limit: int = 50):
        items = _get_explicit_memory_store().list_shadow_logs(limit=max(1, min(200, int(limit or 50))))
        return {"logs": items, "count": len(items)}

    @app.get("/memory/eval/tasks")
    async def memory_eval_tasks():
        from entelechy.eval.memory_tasks import MEMORY_TASKS

        return {"count": len(MEMORY_TASKS), "tasks": [dict(t) for t in MEMORY_TASKS]}

    @app.post("/memory/eval/golden")
    async def memory_eval_golden(request: Request):
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="memory evaluation requires a local client")
        from entelechy.eval.memory_tasks import run_memory_golden_evaluation

        return await run_memory_golden_evaluation()
