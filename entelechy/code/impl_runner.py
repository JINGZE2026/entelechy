"""Subprocess entrypoint that drives the canonical NativeAgentRunner in a worktree.

W13a: CodeAgent implementation now uses the unified canonical Runner
(``NativeAgentRunner`` + ``RunStore`` + approval lifecycle) instead of the
legacy ReAct agent, while staying in an isolated git worktree. Repository
context retrieval is injected from ``CodeIndexer``.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
from pathlib import Path
from typing import Any


async def run_task_in_worktree(
    data: dict[str, Any],
    *,
    gateway: Any | None = None,
    config: Any | None = None,
) -> dict[str, Any]:
    """Execute one code task in its worktree via NativeAgentRunner.

    Returns the mutated session dict (also used by tests with a fake gateway).
    """
    worktree = data.get("worktree_path")
    session_id = str(data.get("id") or "code-session")
    task = str(data.get("task") or "")
    repair_context = data.get("repair_context")
    if repair_context:
        task = (
            f"{task}\n\n"
            "## 上一轮验证失败\n"
            "请根据下面的真实测试输出定位根因并修复。不要规避、删除或弱化测试；"
            "完成后保留修改，由外层重新运行完整测试。\n\n"
            f"{repair_context}"
        )
    if not worktree:
        data["status"] = "failed"
        data["error"] = "缺少 worktree_path"
        data["termination_reason"] = "missing_worktree"
        return data
    worktree_path = Path(str(worktree)).expanduser().resolve()
    worktree_path.mkdir(parents=True, exist_ok=True)

    # ---- repository index context (W13a) ----
    index_context = ""
    context_files: list[str] = []
    try:
        from entelechy.core.code_indexer import CodeIndexer

        indexer = CodeIndexer(str(worktree_path))
        index_stats = indexer.index_repository(force=True)
        contexts = indexer.get_context_for_query(task, max_files=5)
        context_files = [str(item.get("path")) for item in contexts if item.get("path")]
        lines: list[str] = []
        for item in contexts:
            symbols = ", ".join(
                f"{sym.get('kind')} {sym.get('name')} (L{sym.get('line')})"
                for sym in (item.get("symbols") or [])[:12]
            )
            lines.append(f"- {item.get('path')}: {symbols or '无符号'}")
        index_context = "\n".join(lines)
        data["index_stats"] = index_stats
        data["context_files"] = context_files
    except Exception as exc:  # noqa: BLE001
        data.setdefault("log", []).append(f"INDEX WARN: {exc}")

    full_prompt = task
    if index_context:
        full_prompt += (
            "\n\n## 仓库索引检索上下文（仅供参考，可能与当前任务相关）\n"
            + index_context
        )

    from entelechy.config import AgentConfig
    from entelechy.core.approval_service import ApprovalService
    from entelechy.core.executor import Executor
    from entelechy.core.permissions import PermissionManager, PermissionMode
    from entelechy.core.run_store import RunStore
    from entelechy.core.runner import AgentRuntimePolicy, NativeAgentRunner
    from entelechy.core.workspace_trust import WorkspaceTrustStore
    from entelechy.models.llm_adapter import create_adapter
    from entelechy.tools import register_builtin_tools
    from entelechy.tools.registry import ToolRegistry

    cfg = config.model_copy(deep=True) if config is not None and hasattr(config, "model_copy") else (
        config or AgentConfig.load_default()
    )
    try:
        cfg.workspace = str(worktree_path)
    except Exception:
        pass
    llm = gateway or create_adapter(cfg)
    registry = ToolRegistry(cfg.tools)
    register_builtin_tools(registry)
    executor = Executor(registry, cfg)
    # A code session was explicitly requested by the user for this isolated
    # worktree: file tools stay jailed to the worktree (hard harness) while
    # interactive write approvals are auto-approved through the canonical
    # approval lifecycle below.
    executor.set_permission_manager(
        PermissionManager(mode=PermissionMode.FULL_AUTO, workspace=str(worktree_path))
    )

    store = RunStore(cfg.memory.db_path)
    # C1: CodeAgent 单编辑任务自带外层验证/修复循环，不叠加意图规划。
    policy = AgentRuntimePolicy(
        max_tool_calls=int(getattr(cfg, "max_tool_calls", 50)),
        enable_planning=False,
    )
    trusted = WorkspaceTrustStore().is_trusted(str(worktree_path))
    runner = NativeAgentRunner(
        store=store,
        gateway=llm,
        executor=executor,
        policy=policy,
        worker_id=f"code-worker-{session_id}",
        tool_profile=getattr(cfg.tools, "default_profile", "core") or "core",
        context={
            "workspace": str(worktree_path),
            "workspace_trusted": trusted,
            "session_id": f"code:{session_id}",
            "code_session_id": session_id,
        },
    )
    run = store.create_run(
        session_id=f"code:{session_id}",
        kind="native_agent",
        spec={
            "task": task,
            "code_session_id": session_id,
            "worktree_path": str(worktree_path),
            "context_files": context_files,
        },
        policy=policy.to_dict(),
    )
    run_id = run["run_id"]
    store.add_run_message(run_id, f"code:{session_id}", "user", full_prompt)
    data["run_id"] = run_id
    result = await runner.run("", session_id=f"code:{session_id}", run_id=run_id)
    # Canonical approval lifecycle: auto-approve pending tool requests raised by
    # the canonical runner inside this explicit worktree session.
    approvals = ApprovalService(store)
    for _ in range(50):
        if result.status != "waiting_approval":
            break
        pending = approvals.pending(run_id)
        if not pending:
            break
        for approval in pending:
            try:
                approvals.approve(
                    approval["request_id"], authorizer="code-agent", client_kind="cli"
                )
            except Exception as exc:  # noqa: BLE001
                data.setdefault("log", []).append(f"APPROVAL ERROR: {exc}")
        result = await runner.resume(run_id)

    data["termination_reason"] = result.status
    if result.status == "succeeded":
        data.setdefault("log", []).append(
            "IMPLEMENT OK: " + (getattr(result, "answer", "") or "")[:2000]
        )
        data["status"] = "implemented"
        data["error"] = None
        data["diff"] = _git_diff(str(worktree_path))
    else:
        message = getattr(result, "error", None) or f"Runner 终止状态: {result.status}"
        data.setdefault("log", []).append(f"IMPLEMENT ERROR: {message}"[:2000])
        data["status"] = "failed"
        data["error"] = str(message)[:2000]
    return data


async def _main() -> int:
    if len(sys.argv) < 2:
        print("usage: impl_runner.py <session_file>", file=sys.stderr)
        return 2
    session_file = Path(sys.argv[1])
    if not session_file.exists():
        print(f"session file missing: {session_file}", file=sys.stderr)
        return 2
    try:
        with open(session_file, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except Exception as exc:  # noqa: BLE001
        print(f"cannot read session: {exc}", file=sys.stderr)
        return 2

    exit_code = 0
    worktree = data.get("worktree_path")
    if worktree:
        try:
            Path(worktree).mkdir(parents=True, exist_ok=True)
            os.chdir(worktree)
        except Exception as exc:  # noqa: BLE001
            data.setdefault("log", []).append(f"CHDIR ERROR: {exc}")
            with open(session_file, "w", encoding="utf-8") as fh:
                json.dump(data, fh, default=str, ensure_ascii=False)
            return 1
    try:
        data = await run_task_in_worktree(data)
        if data.get("status") != "implemented":
            exit_code = 1
    except Exception as exc:  # noqa: BLE001
        data.setdefault("log", []).append(f"IMPLEMENT ERROR: {exc!r}"[:2000])
        data["status"] = "failed"
        data["error"] = str(exc)[:2000]
        data["termination_reason"] = "exception"
        exit_code = 1
    finally:
        with open(session_file, "w", encoding="utf-8") as fh:
            json.dump(data, fh, default=str, ensure_ascii=False, indent=2)
    return exit_code


def _git_diff(worktree: str | None) -> str | None:
    if not worktree:
        return None
    import subprocess

    try:
        proc = subprocess.run(
            ["git", "diff", "HEAD", "--stat"],
            cwd=worktree,
            capture_output=True,
            text=True,
            timeout=30,
        )
        return proc.stdout.strip() or None
    except Exception:  # noqa: BLE001
        return None


if __name__ == "__main__":
    raise SystemExit(asyncio.run(_main()))
