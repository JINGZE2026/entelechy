"""P2-10: observability / developer-surface routes (split from api_server).

Covers trace inspector, benchmark scorecards, plugin discovery/install,
skill curation, native checkpoints and the latest-run trace endpoint.
"""
from __future__ import annotations

from typing import Any, Callable

from fastapi import HTTPException, Request

from entelechy.config import AgentConfig


def register_observability_routes(
    app: Any,
    *,
    state: dict[str, Any],
    require_run_store: Callable[[], Any],
    get_run_store: Callable[[], Any],
) -> None:
    @app.get("/runs/{run_id}/inspector")
    async def run_inspector_endpoint(
        run_id: str,
        include_messages: bool = True,
        max_result_chars: int = 400,
        include_schema: bool = False,
    ):
        """P1-7: trace inspector — per-turn prompt / tools / duration / schema view."""
        from entelechy.core.trace_inspector import build_run_inspector

        store = require_run_store()
        if store.get_run(run_id) is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        tools_schema = None
        if include_schema:
            cached = state.get("_schema_snapshot")
            if cached is None:
                try:
                    from entelechy.tools import register_builtin_tools
                    from entelechy.tools.registry import ToolRegistry

                    cfg = state.get("config") or AgentConfig.load_default()
                    registry = ToolRegistry(cfg.tools)
                    register_builtin_tools(registry)
                    cached = registry.to_openai_functions()
                except Exception:  # noqa: BLE001
                    cached = []
                state["_schema_snapshot"] = cached
            tools_schema = cached
        try:
            return build_run_inspector(
                store, run_id,
                include_messages=include_messages,
                max_result_chars=max(50, int(max_result_chars)),
                tools_schema=tools_schema,
            )
        except KeyError:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")

    @app.get("/benchmarks/scorecards")
    async def benchmark_scorecards_endpoint():
        """P1-7: benchmark scorecard observability center."""
        from entelechy.core.trace_inspector import load_scorecards

        return load_scorecards()

    @app.get("/plugins")
    async def list_plugins_endpoint():
        """P1-5: discovered local plugins with compatibility status."""
        from entelechy.core.plugin_system import PluginManager

        manager = PluginManager()
        return {"plugins_dir": str(manager.plugins_dir), "plugins": manager.discover()}

    @app.post("/plugins/install")
    async def install_plugin_endpoint(request: Request):
        """P1-5: install a local plugin directory (manifest + engines check)."""
        from entelechy.core.plugin_system import PluginError, PluginManager

        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        source = str(body.get("path") or "").strip()
        if not source:
            raise HTTPException(status_code=422, detail="path is required")
        try:
            return PluginManager().install_from_directory(source, replace=bool(body.get("replace")))
        except PluginError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/skills/curate")
    async def curate_skills_endpoint(request: Request):
        """P1-6: archive stale/low-success skills (reversible, respects pinned)."""
        from entelechy.core.skill_curator import curate_skills

        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        cfg = state.get("config") or AgentConfig.load_default()
        skill_dir = str(body.get("skill_dir") or cfg.evolution.skill_dir)
        return curate_skills(
            skill_dir,
            archive_unused_days=int(body.get("archive_unused_days") or 30),
            min_success_rate=body.get("min_success_rate"),
            dry_run=bool(body.get("dry_run", False)),
        )

    @app.get("/checkpoint")
    async def list_checkpoints():
        """P2-8: list native RunStore checkpoints across recent runs."""
        store = get_run_store()
        out: list[dict[str, Any]] = []
        for run in store.list_runs(limit=50):
            for cp in store.list_checkpoints(run["run_id"]):
                out.append({
                    "id": cp["checkpoint_id"],
                    "session_id": run.get("session_id") or "",
                    "created_at": cp.get("created_at") or 0,
                    "history_length": cp.get("message_count") or 0,
                    "label": cp.get("label") or None,
                    "run_id": run["run_id"],
                    "seq": cp.get("seq"),
                })
        out.sort(key=lambda item: item.get("created_at") or 0, reverse=True)
        return out

    @app.post("/checkpoint/save")
    async def save_checkpoint(session_id: str = "", label: str | None = None):
        """P2-8: save a native checkpoint marker for the latest run of a session."""
        store = get_run_store()
        runs = store.list_runs(session_id=session_id or None, limit=1)
        if not runs:
            return {"error": "No active agent sessions to checkpoint"}
        run = runs[0]
        cp = store.checkpoint_run(run["run_id"], label=label or "")
        return {
            "checkpoint_id": cp["checkpoint_id"],
            "session_id": run.get("session_id") or session_id,
            "run_id": run["run_id"],
            "seq": cp["seq"],
        }

    @app.post("/checkpoint/restore")
    async def restore_checkpoint(request: Request):
        """P2-8: restore a native checkpoint by forking the run at its seq."""
        from entelechy.core.run_store import RunNotFoundError

        try:
            body = await request.json()
        except Exception:
            body = {}
        body = body if isinstance(body, dict) else {}
        checkpoint_id = str(body.get("checkpoint_id") or "")
        session_id = str(body.get("session_id") or "")
        if not checkpoint_id.startswith("cp_") or "_" not in checkpoint_id[3:]:
            raise HTTPException(status_code=400, detail="Invalid checkpoint id")
        run_id, raw_seq = checkpoint_id[3:].rsplit("_", 1)
        try:
            seq = int(raw_seq)
        except ValueError:
            raise HTTPException(status_code=400, detail="Invalid checkpoint id")
        store = get_run_store()
        try:
            forked = store.fork_run(run_id, at_seq=seq, session_id=session_id or None)
        except RunNotFoundError:
            raise HTTPException(status_code=404, detail="Checkpoint not found")
        new_run = forked.get("run") if isinstance(forked, dict) else {}
        new_run = new_run if isinstance(new_run, dict) else {}
        return {
            "ok": True,
            "checkpoint_id": checkpoint_id,
            "session_id": new_run.get("session_id") or session_id or "",
            "run_id": new_run.get("run_id"),
        }

    @app.get("/trace")
    async def get_last_trace():
        """P2-8: return the latest native run inspector (no legacy agent.tracer)."""
        try:
            store = get_run_store()
            runs = store.list_runs(limit=1)
        except Exception:  # noqa: BLE001
            runs = []
        if runs:
            from entelechy.core.trace_inspector import build_run_inspector

            return build_run_inspector(store, runs[0]["run_id"], include_messages=False)
        history = state.get("trace_history") or []
        if history:
            return history[-1]
        return {"error": "No active sessions"}

    @app.get("/observability/summary")
    async def observability_summary_endpoint(session_id: str | None = None):
        """P1: aggregated cost/cache/budget/run dashboard data."""
        from entelechy.core.cost_tracker import get_cost_tracker
        from entelechy.core.observability_center import build_observability_summary

        cfg = state.get("config") or AgentConfig.load_default()
        store = get_run_store()
        return build_observability_summary(
            store, get_cost_tracker(), cfg, session_id=session_id or None
        )

    @app.get("/config/budget")
    async def get_budget_config_endpoint():
        """Return budget guardrail settings plus live status."""
        from entelechy.core.budget_guard import budget_settings, budget_status
        from entelechy.core.cost_tracker import get_cost_tracker

        cfg = state.get("config") or AgentConfig.load_default()
        return {
            "settings": budget_settings(cfg),
            "status": budget_status(cfg, tracker=get_cost_tracker()),
        }

    @app.post("/config/budget")
    async def update_budget_config_endpoint(request: Request):
        """Update daily/per-run budget guardrails and persist config.json."""
        from entelechy.api_server import _is_loopback_client
        from entelechy.capabilities import persist_config

        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="budget settings require a local client")
        try:
            body = await request.json()
        except Exception:  # noqa: BLE001
            body = {}
        body = body if isinstance(body, dict) else {}
        cfg = state.get("config")
        if cfg is None:
            raise HTTPException(status_code=503, detail="config not initialized")
        updates: dict[str, Any] = {}
        numeric_positive = {
            "daily_cost_usd": float,
            "max_cost_usd": float,
            "daily_token_limit": int,
            "max_total_tokens": int,
        }
        for key, cast in numeric_positive.items():
            if key not in body:
                continue
            raw = body.get(key)
            if raw is None or raw == "":
                updates[key] = None
                continue
            try:
                value = cast(raw)
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail=f"{key} must be a number or null")
            if value < 0 or (key in {"daily_token_limit", "max_total_tokens"} and value < 1000):
                raise HTTPException(status_code=422, detail=f"invalid value for {key}")
            updates[key] = value
        if "budget_action" in body:
            action = str(body.get("budget_action") or "warn")
            if action not in {"warn", "block"}:
                raise HTTPException(status_code=422, detail="budget_action must be warn or block")
            updates["budget_action"] = action
        if "budget_warn_ratio" in body:
            try:
                ratio = float(body.get("budget_warn_ratio"))
            except (TypeError, ValueError):
                raise HTTPException(status_code=422, detail="budget_warn_ratio must be numeric")
            if not 0.1 <= ratio <= 1.0:
                raise HTTPException(status_code=422, detail="budget_warn_ratio must be within 0.1..1.0")
            updates["budget_warn_ratio"] = ratio
        if not updates:
            raise HTTPException(status_code=422, detail="no budget fields supplied")
        old_values = {key: getattr(cfg, key, None) for key in updates}
        try:
            for key, value in updates.items():
                setattr(cfg, key, value)
            path = persist_config(cfg)
        except Exception as exc:  # noqa: BLE001
            for key, value in old_values.items():
                setattr(cfg, key, value)
            raise HTTPException(status_code=500, detail=f"failed to persist budget settings: {exc}")
        from entelechy.core.budget_guard import budget_settings, budget_status
        from entelechy.core.cost_tracker import get_cost_tracker

        return {
            "ok": True,
            "path": str(path),
            "settings": budget_settings(cfg),
            "status": budget_status(cfg, tracker=get_cost_tracker()),
        }
