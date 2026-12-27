"""Paper writing, app scaffolding, patch and sub-agent/job tools.

Extracted from entelechy.tools.register_builtin_tools; call order preserves
the original tool registration order.
"""
from __future__ import annotations

from entelechy.tools.registry import ToolRegistry


def register_paper_agent_tools(registry: ToolRegistry) -> None:
    from entelechy.tools import (
        browser_close,
        skill_install,
        skill_list,
        skill_run,
        skill_search,
        skill_uninstall,
        skill_update,
    )

    @registry.register(
        name="delegate_task",
        description=(
            "P1-4 native sub-agent: delegate a self-contained sub-task to an isolated sub-agent "
            "with its own context and optional tool allowlist. Only the structured conclusion "
            "is returned (findings / evidence or artifact paths / unresolved issues). Use for "
            "parallelizable research, independent verification or side tasks; sub-agents do not "
            "see the parent conversation."
        ),
        parameters={
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "Self-contained sub-task description with expected output"},
                "name": {"type": "string", "description": "Short role name, e.g. 'researcher' / 'reviewer'"},
                "tools": {"type": "array", "items": {"type": "string"}, "description": "Optional allowlist of tool names for the sub-agent (default: inherit parent tools)"},
                "max_iterations": {"type": "integer", "default": 8},
                "max_tool_calls": {"type": "integer", "default": 25},
                "handle_id": {
                    "type": "string",
                    "description": "Continue a previous sub-agent handle; task is the follow-up message",
                },
            },
            "required": ["task"],
        },
        category="agent",
    )
    async def _delegate_task(**kwargs):
        from entelechy.core.native_subagent import continue_subagent, run_subagent

        context = kwargs.get("context") or {}
        runner = context.get("_runner")
        if runner is None:
            return {"success": False, "error": "delegate_task 只能在原生 runner 运行上下文中调用"}
        handle_id = str(kwargs.get("handle_id") or "").strip()
        if handle_id:
            return await continue_subagent(
                runner, handle_id, str(kwargs.get("task") or "")
            )
        return await run_subagent(
            runner,
            task=str(kwargs.get("task") or ""),
            name=str(kwargs.get("name") or "subagent"),
            tools=kwargs.get("tools"),
            max_iterations=int(kwargs.get("max_iterations") or 8),
            max_tool_calls=int(kwargs.get("max_tool_calls") or 25),
            session_id=str(context.get("session_id") or ""),
        )

    @registry.register(
        name="spawn_job",
        description=(
            "P1-4 background job: start a native sub-agent job asynchronously so the main "
            "conversation can continue. Returns a job_id; poll results later with job_status."
        ),
        parameters={
            "type": "object",
            "properties": {
                "title": {"type": "string", "description": "Short job title"},
                "prompt": {"type": "string", "description": "Self-contained job instructions"},
                "max_iterations": {"type": "integer", "default": 10},
                "max_tool_calls": {"type": "integer", "default": 30},
            },
            "required": ["prompt"],
        },
        category="agent",
    )
    async def _spawn_job(**kwargs):
        from entelechy.core.native_jobs import NativeJobManager

        context = kwargs.get("context") or {}
        runner = context.get("_runner")
        db_path = getattr(getattr(runner, "store", None), "db_path", None) if runner is not None else None
        if runner is None or not db_path:
            return {"success": False, "error": "spawn_job 需要原生 runner 运行上下文与 RunStore"}
        manager = NativeJobManager.for_db(db_path)
        job = manager.submit(
            parent_runner=runner,
            title=str(kwargs.get("title") or "后台作业"),
            prompt=str(kwargs.get("prompt") or ""),
            session_id=str(context.get("session_id") or ""),
            max_iterations=int(kwargs.get("max_iterations") or 10),
            max_tool_calls=int(kwargs.get("max_tool_calls") or 30),
        )
        return {
            "success": True,
            "result": f"后台作业已启动：{job.get('job_id')}（{job.get('title')}）。主对话可继续，稍后用 job_status 查询结果。",
            "job": job,
        }

    @registry.register(
        name="job_status",
        description=(
            "P1-4 background job status: get one job by job_id, or list recent jobs of the "
            "current session when job_id is omitted (status/result/error/iterations)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "job_id": {"type": "string", "description": "Job id returned by spawn_job (omit to list)"},
                "limit": {"type": "integer", "default": 10},
            },
        },
        category="agent",
    )
    async def _job_status(**kwargs):
        from entelechy.core.native_jobs import NativeJobManager

        context = kwargs.get("context") or {}
        runner = context.get("_runner")
        db_path = getattr(getattr(runner, "store", None), "db_path", None) if runner is not None else None
        if not db_path:
            return {"success": False, "error": "job_status 需要原生 runner 运行上下文"}
        manager = NativeJobManager.for_db(db_path)
        job_id = str(kwargs.get("job_id") or "").strip()
        if job_id:
            job = manager.get(job_id)
            if job is None:
                return {"success": False, "error": f"作业不存在: {job_id}"}
            return {"success": True, "job": job}
        jobs = manager.list(
            session_id=str(context.get("session_id") or "") or None,
            limit=int(kwargs.get("limit") or 10),
        )
        return {"success": True, "jobs": jobs, "count": len(jobs)}

    @registry.register(
        name="task_board",
        description=(
            "P1-4 shared task board for parent/child agent collaboration (Kanban semantics). "
            "action=add(title, detail?) | list(status?) | claim(task_id, owner) | "
            "complete(task_id, detail?) | update(task_id, status/owner/detail/title)."
        ),
        parameters={
            "type": "object",
            "properties": {
                "action": {"type": "string", "enum": ["add", "list", "claim", "complete", "update"]},
                "task_id": {"type": "string"},
                "title": {"type": "string"},
                "detail": {"type": "string"},
                "status": {"type": "string", "enum": ["pending", "in_progress", "blocked", "done", "cancelled"]},
                "owner": {"type": "string"},
                "limit": {"type": "integer", "default": 30},
            },
            "required": ["action"],
        },
        category="agent",
    )
    async def _task_board(**kwargs):
        from entelechy.core.task_board import SharedTaskBoard

        context = kwargs.get("context") or {}
        runner = context.get("_runner")
        db_path = getattr(getattr(runner, "store", None), "db_path", None) if runner is not None else None
        if not db_path:
            return {"success": False, "error": "task_board 需要原生 runner 运行上下文"}
        board = SharedTaskBoard(db_path)
        action = str(kwargs.get("action") or "list").lower()
        session_id = str(kwargs.get("session_id") or context.get("session_id") or "")
        try:
            if action == "add":
                task = board.add(
                    title=str(kwargs.get("title") or ""),
                    session_id=session_id,
                    detail=str(kwargs.get("detail") or ""),
                    owner=str(kwargs.get("owner") or ""),
                    status=str(kwargs.get("status") or "pending"),
                )
                return {"success": True, "task": task}
            if action == "list":
                tasks = board.list(
                    session_id=session_id or None,
                    status=kwargs.get("status") or None,
                    limit=int(kwargs.get("limit") or 30),
                )
                return {"success": True, "tasks": tasks, "count": len(tasks)}
            task_id = str(kwargs.get("task_id") or "")
            if action == "claim":
                task = board.claim(task_id, str(kwargs.get("owner") or "agent"))
            elif action == "complete":
                task = board.complete(task_id, detail=kwargs.get("detail"))
            elif action == "update":
                task = board.update(
                    task_id,
                    status=kwargs.get("status") or None,
                    owner=kwargs.get("owner") or None,
                    detail=kwargs.get("detail") or None,
                    title=kwargs.get("title") or None,
                )
            else:
                return {"success": False, "error": f"不支持的 action: {action}"}
            if task is None:
                return {"success": False, "error": f"任务不存在: {task_id}"}
            return {"success": True, "task": task}
        except ValueError as exc:
            return {"success": False, "error": str(exc)}

    @registry.register(
        name="run_stata_analysis",
        description=(
            "Run Stata .do file for statistical analysis. Requires Stata installed. "
            "Use this for econometrics, regression analysis, or when user asks for Stata work. "
            "Pass the .do file content as 'do_file'."
        ),
        parameters={
            "type": "object",
            "properties": {
                "do_file": {"type": "string", "description": "Stata .do file content"},
                "data_file": {"type": "string", "description": "Optional path to .dta data file"},
                "filename": {"type": "string", "description": "Base name for output files"},
            },
            "required": ["do_file"],
        },
        category="analysis",
    )
    async def _run_stata_analysis(**kwargs):
        from entelechy.tools.document_gen import run_stata_analysis
        return await run_stata_analysis(
            do_file=kwargs.get("do_file", ""),
            data_file=kwargs.get("data_file", ""),
            filename=kwargs.get("filename", "stata_analysis"),
        )

    # ---------------------------------------------------------------------------
    # Parallel multi-agent & Deep research (P1-1 / P1-3)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="parallel_solve",
        description=(
            "Dispatch a complex task to a team of specialist sub-agents that run IN PARALLEL "
            "(researcher / analyst / writer / critic), each in an isolated workspace, then merge "
            "their outputs into one coherent answer. Use this for tasks that benefit from multiple "
            "perspectives or heavy decomposition. Pass 'task' as the goal; optionally 'roles' as a "
            "list of {name, system, task} to customize the team."
        ),
        parameters={
            "type": "object",
            "properties": {
                "task": {"type": "string", "description": "The complex task or question to solve"},
                "roles": {
                    "type": "array",
                    "description": "Optional custom team: list of {name, system, task}",
                    "items": {"type": "object"},
                },
                "synthesize": {
                    "type": "boolean",
                    "default": True,
                    "description": "Whether to merge sub-agent outputs into a final answer",
                },
            },
            "required": ["task"],
        },
        category="agent",
        # Parallel sub-agent team: same long-budget treatment as deep_research.
        timeout=600.0,
    )
    async def _parallel_solve(**kwargs):
        from entelechy.config import AgentConfig
        from entelechy.swarm.parallel import ParallelSwarm

        task = kwargs.get("task") or kwargs.get("query") or ""
        roles = kwargs.get("roles")
        synthesize = kwargs.get("synthesize", True)
        # P1-4: when invoked from the native main loop, fan out through native
        # sub-agents (isolated runs in the same RunStore) instead of legacy ReActAgent.
        context = kwargs.get("context") or {}
        native_runner = context.get("_runner")
        if native_runner is not None:
            from entelechy.core.native_subagent import run_parallel_subagents

            native_res = await run_parallel_subagents(
                native_runner, task=task, roles=roles, synthesize=synthesize,
            )
            return {
                "success": native_res["success"],
                "synthesis": native_res["synthesis"],
                "sub_results": [
                    {"role": s["role"], "answer": s["answer"][:2000], "ok": s["ok"], "error": s["error"]}
                    for s in native_res["sub_results"]
                ],
                "duration": native_res["duration"],
                "engine": "native",
            }
        cfg = AgentConfig.load_default()
        swarm = ParallelSwarm(cfg)
        progress = (kwargs.get("context") or {}).get("progress_callback")
        try:
            res = await swarm.run(
                task, roles=roles, synthesize=synthesize,
                on_progress=progress if callable(progress) else None,
            )
        finally:
            await swarm.close()
        return {
            "success": True,
            "synthesis": res.synthesis,
            "sub_results": [
                {"role": s.role, "answer": s.answer[:2000], "ok": s.ok, "error": s.error}
                for s in res.sub_results
            ],
            "duration": res.duration,
        }

    @registry.register(
        name="deep_research",
        description=(
            "Run a deep-research flow on a topic: automatically plan 3-4 research sub-questions, "
            "spawn parallel researcher agents that search the web (including PDFs via web_fetch "
            "allow_pdf) and verify facts, then produce a structured, citation-bearing markdown "
            "report with a verified reference list, Word (.docx) version, and optionally a "
            "ready-to-edit PPTX deck (export_pptx=true). Result includes sources, source_count, "
            "citation_audit (verified/unverified citations) and download links. Use this for "
            "'research', '调研', '深度研究', '行业分析', or '写一篇带引用的报告/汇报材料' requests."
        ),
        parameters={
            "type": "object",
            "properties": {
                "topic": {"type": "string", "description": "The research topic or question"},
                "max_sources": {
                    "type": "integer",
                    "default": 8,
                    "description": "Max web sources per facet",
                },
                "facets": {
                    "type": "array",
                    "description": "Optional explicit research sub-questions (overrides auto-plan)",
                    "items": {"type": "string"},
                },
                "export_pptx": {
                    "type": "boolean",
                    "default": False,
                    "description": "Also generate a PPTX deck from the report and return its link",
                },
            },
            "required": ["topic"],
        },
        category="agent",
        # Deep research fans out to several researcher agents; the generic 60s
        # default cut it off mid-flight (P0-6). Give it its own long budget.
        timeout=600.0,
    )
    async def _deep_research(**kwargs):
        from entelechy.config import AgentConfig
        from entelechy.research.deep_research import run_deep_research

        cfg = AgentConfig.load_default()
        topic = kwargs.get("topic") or kwargs.get("query") or ""
        facets = kwargs.get("facets")
        max_sources = kwargs.get("max_sources", 8)
        export_pptx = bool(kwargs.get("export_pptx", False))
        extra = {"export_pptx": True} if export_pptx else {}
        progress = (kwargs.get("context") or {}).get("progress_callback")

        async def _on_progress(phase: str, detail: str, done: int = 0, total: int = 0) -> None:
            if callable(progress):
                try:
                    progress({"phase": phase, "detail": detail, "done": done, "total": total})
                except Exception:  # noqa: BLE001
                    pass

        return await run_deep_research(
            topic, cfg, max_sources=max_sources, facets=facets,
            on_progress=_on_progress if callable(progress) else None,
            **extra,
        )

    # ---------------------------------------------------------------------------
    # Proactive suggestions (P1-5)
    # ---------------------------------------------------------------------------

    @registry.register(
        name="suggest_next",
        description=(
            "Proactively surface the next-best actions for the user by reading the five-layer memory "
            "(recent sessions to resume, learned skills to try, recurring work to automate, a deep-research "
            "pass on the latest topic, plus a rotating daily tip). Returns a ranked list of suggestion cards. "
            "Call this when the user asks 'what should I do next', '有什么建议', '接下来做什么', or when you "
            "want to proactively recommend a follow-up."
        ),
        parameters={
            "type": "object",
            "properties": {
                "limit": {
                    "type": "integer",
                    "default": 6,
                    "description": "Max number of suggestions to return",
                },
            },
            "required": [],
        },
        category="memory",
    )
    async def _suggest_next(**kwargs):
        from entelechy.api_server import _api_state
        from entelechy.suggestions.engine import SuggestionEngine

        engine: SuggestionEngine | None = _api_state.get("suggestion_engine")
        if engine is None:
            return {"success": False, "suggestions": []}
        sugs = await engine.gather(limit=kwargs.get("limit", 6))
        return {
            "success": True,
            "count": len(sugs),
            "suggestions": [s.to_dict() for s in sugs],
        }

    # ---------------------------------------------------------------------------
    # Skill marketplace (P1-2): discover / search / install / run community skills
    # ---------------------------------------------------------------------------

    @registry.register(
        name="skill_list",
        description=(
            "List all locally available skills (built-in, user-installed, and project-level). "
            "Use this to see what capabilities are already on hand before deciding to install more."
        ),
        parameters={"type": "object", "properties": {}},
        category="skills",
    )
    async def _skill_list(**kwargs):
        return await skill_list()

    @registry.register(
        name="skill_search",
        description=(
            "Search the skill marketplace for a capability. Combines local skills with remote "
            "SkillHub results (when reachable) and gracefully falls back to local-only results "
            "when offline. Pass 'query' as a keyword or short phrase (e.g. 'pdf', 'ppt', '翻译'). "
            "Returns slugs you can install with skill_install."
        ),
        parameters={
            "type": "object",
            "properties": {
                "query": {"type": "string", "description": "Search keywords / phrase"},
                "limit": {"type": "integer", "default": 20, "description": "Max remote results"},
            },
            "required": ["query"],
        },
        category="skills",
    )
    async def _skill_search(**kwargs):
        return await skill_search(
            query=kwargs.get("query", ""),
            limit=kwargs.get("limit", 20),
        )

    @registry.register(
        name="skill_install",
        description=(
            "Install a skill from the marketplace by slug (e.g. 'pdf-tools'). Requires the SkillHub "
            "CLI or a reachable download endpoint; returns a clear message when the environment is "
            "offline. After install, run it with skill_run."
        ),
        parameters={
            "type": "object",
            "properties": {
                "slug": {"type": "string", "description": "Skill slug to install"},
                "source": {"type": "string", "default": "skillhub", "description": "Marketplace source"},
            },
            "required": ["slug"],
        },
        category="skills",
    )
    async def _skill_install(**kwargs):
        return await skill_install(
            slug=kwargs.get("slug", ""),
            source=kwargs.get("source", "skillhub"),
        )

    @registry.register(
        name="skill_uninstall",
        description="Uninstall a previously installed skill by name.",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Installed skill name"}},
            "required": ["name"],
        },
        category="skills",
    )
    async def _skill_uninstall(**kwargs):
        return await skill_uninstall(kwargs.get("name", ""))

    @registry.register(
        name="skill_update",
        description="Update an installed skill to the latest available version.",
        parameters={
            "type": "object",
            "properties": {"name": {"type": "string", "description": "Installed skill name"}},
            "required": ["name"],
        },
        category="skills",
    )
    async def _skill_update(**kwargs):
        return await skill_update(kwargs.get("name", ""))

    @registry.register(
        name="skill_run",
        description=(
            "Run a skill by name. If the skill ships an executable (scripts/main.py or scripts/run.sh) "
            "it is executed in a sandboxed subprocess and the output is returned; otherwise the skill's "
            "SKILL.md instructions + references are returned so you can act on them directly. Use this to "
            "apply a known skill to the current task."
        ),
        parameters={
            "type": "object",
            "properties": {
                "name": {"type": "string", "description": "Skill name to run"},
                "args": {"type": "object", "description": "Optional arguments passed to the skill"},
            },
            "required": ["name"],
        },
        category="skills",
    )
    async def _skill_run(**kwargs):
        return await skill_run(name=kwargs.get("name", ""), args=kwargs.get("args"))

    # ---- browser_close (companion to the browser tools registered above) ----
    @registry.register(
        name="browser_close",
        description="Close the current browser session and release resources.",
        parameters={"type": "object", "properties": {}},
        category="browser",
    )
    async def _browser_close(**kwargs):
        return await browser_close()
