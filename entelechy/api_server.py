"""FastAPI REST API server for Entelechy."""
from __future__ import annotations

import asyncio
import hashlib
import ipaddress
import json
import logging
import os
import platform
import re
import signal
import threading
import time
import uuid
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Any

from fastapi import FastAPI, File, UploadFile, HTTPException, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import PlainTextResponse, JSONResponse, FileResponse, HTMLResponse, Response
from pydantic import BaseModel, Field

import httpx

from entelechy import __version__ as ENTELECHY_VERSION
from entelechy.artifacts import (
    ArtifactPreviewError,
    build_artifact_preview,
    warm_preview_imports,
)
from entelechy.config import AgentConfig, PROVIDER_PRESETS, get_config_dir, get_data_paths
from entelechy.daemon import daemon_status, install as install_daemon, uninstall as uninstall_daemon
from entelechy.core.agent import ReActAgent
from entelechy.memory.session_manager import SessionManager
from entelechy.memory.skill_memory import SkillMemory
from entelechy.memory.memory_manager import MemoryManager
from entelechy.monitoring import get_metrics, metrics, health_checker, HealthStatus, configure_logging
from entelechy.tools.file_processor import FileProcessor
from entelechy.generated import get_generated_dir
from entelechy.automation.engine import Automation, AutomationEngine, get_engine
from entelechy.suggestions.engine import SuggestionEngine
from entelechy.code.agent import CodeAgent, get_code_agent
from entelechy.browser.automation import get_engine as get_browser_engine
from entelechy.voice.stt import get_stt
from entelechy.models.media_gen import get_media_gen
from entelechy.remote.gateway import get_remote_gateway
from entelechy.gateway.manager import CHANNEL_DEFS
from entelechy.skills.marketplace import get_marketplace, SkillMarketplace
from entelechy.models.llm_adapter import (
    GATEWAY_COMPRESSION_MESSAGE,
    friendly_gateway_error,
)

if TYPE_CHECKING:
    from entelechy.remote.gateway import RemoteGateway

logger = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Pydantic models
# ---------------------------------------------------------------------------

class ChatRequest(BaseModel):
    message: str = Field(..., description="User message")
    session_id: str | None = Field(None, description="Session ID for continuity")
    stream: bool = Field(False, description="Stream response via SSE")
    file_ids: list[str] | None = Field(None, description="List of uploaded file IDs to process")
    project: str = Field("default", description="Project folder to group this session under")
    folder: str = Field("", description="Local source directory (Codex source-folder parity)")


class ChatResponse(BaseModel):
    answer: str
    session_id: str
    mode: str = "chat"  # "chat" or "task"


class TaskRequest(BaseModel):
    task: str = Field(..., description="Task description")
    session_id: str | None = Field(None, description="Session ID for continuity")
    run_id: str | None = Field(None, description="Existing Run ID to subscribe to")
    file_ids: list[str] | None = Field(None, description="List of uploaded file IDs to process")
    project: str = Field("default", description="Project folder to group this session under")
    folder: str = Field("", description="Local source directory (Codex source-folder parity)")
    auto_confirm: bool = Field(
        False,
        description="Automatically approve tool calls for this run (IDE integrations "
                    "without a confirmation UI). Only meaningful for loopback clients.",
    )
    tool_profile: str | None = Field(
        None,
        description="Optional explicit tool profile override (core/coding/office/web/admin/all). "
                    "When omitted, coding-style tasks automatically use the 'coding' profile.",
    )


class TaskResponse(BaseModel):
    answer: str
    iterations: int
    tool_calls: list[dict]
    session_id: str


class MemoryEpisodeUpdate(BaseModel):
    query: str | None = Field(None, min_length=1, max_length=20000)
    response: str | None = Field(None, min_length=1, max_length=50000)
    archived: bool | None = None


class PermissionApprovalRequest(BaseModel):
    tool: str | None = Field(None, min_length=1, max_length=120)
    scope: str = Field("once", pattern="^(once|project)$")
    session_id: str | None = None
    # W05 persistent approval path
    request_id: str | None = None
    decision: str = Field("allowed_once", pattern="^(allowed_once|denied|expired|unavailable)$")
    authorizer: str = "local-ui"
    reason: str | None = None


class DiffDecisionRequest(BaseModel):
    file: str = Field(..., min_length=1, max_length=500)
    decision: str = Field(..., pattern="^(accept|reject|undo)$")


class CheckpointRestoreRequest(BaseModel):
    checkpoint_id: str = Field(..., min_length=1, description="Checkpoint identifier")
    session_id: str | None = Field(None, description="Optional target session")


class SkillItem(BaseModel):
    name: str
    version: str
    use_count: int
    success_rate: float
    created_at: str


class SessionItem(BaseModel):
    id: str
    title: str
    message_count: int
    created_at: str
    updated_at: str
    project: str = "default"
    folder: str = ""


class MessageItem(BaseModel):
    role: str
    content: str
    timestamp: str
    deliverables: list[dict[str, Any]] | None = None


class ConfigResponse(BaseModel):
    llm: dict
    memory: dict
    evolution: dict
    tools: dict


class StreamEvent(BaseModel):
    type: str  # "thought" | "action" | "observation" | "answer" | "error"
    content: str | None = None
    tool: str | None = None
    arguments: dict | None = None
    cached: bool | None = None


class AutomationCreate(BaseModel):
    name: str = ""
    prompt: str
    schedule_type: str = "daily"  # once | interval | daily | weekly
    at: float | None = None
    interval_seconds: int | None = None
    hour: int | None = None
    minute: int | None = None
    weekdays: list[int] | None = None
    enabled: bool = True
    notify: bool = False
    notify_channel: str | None = None


class CandidatePromotionRequest(BaseModel):
    """Evidence required before a generated skill can enter production."""

    regression_total: int = Field(..., ge=1)
    regression_passed: int = Field(..., ge=0)
    attack_total: int = Field(..., ge=1)
    attack_passed: int = Field(..., ge=0)
    transfer_gain_confirmed: bool = False
    judge_approved: bool = False
    evidence_ids: list[str] = Field(default_factory=list)
    baseline_permissions: list[str] = Field(default_factory=list)


# ---------------------------------------------------------------------------
# Global state (managed via lifespan)
# Each session now gets its own Agent instance to avoid concurrent
# data races on _conversation_history.
# ---------------------------------------------------------------------------

_api_state: dict = {}


def _candidate_path(candidate_id: str, skill_dir: str) -> Path:
    """Resolve a candidate id without allowing path traversal."""
    if not candidate_id or Path(candidate_id).name != candidate_id:
        raise HTTPException(status_code=400, detail="Invalid candidate id")
    return Path(skill_dir) / "_candidates" / f"{candidate_id}.json"


def _read_candidate(candidate_id: str, skill_dir: str):
    from entelechy.evolution.promotion_gate import SkillCandidate

    path = _candidate_path(candidate_id, skill_dir)
    if not path.is_file():
        raise HTTPException(status_code=404, detail="Candidate not found")
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        candidate = SkillCandidate.from_dict(data)
    except (OSError, ValueError, json.JSONDecodeError) as exc:
        raise HTTPException(status_code=500, detail=f"Invalid candidate record: {exc}") from exc
    if candidate.candidate_id != candidate_id:
        raise HTTPException(status_code=400, detail="Candidate id mismatch")
    return candidate


def _load_trace_history() -> None:
    """Restore bounded execution summaries from the local config directory."""
    path: Path = _api_state.get("trace_history_path") or (get_config_dir() / "trace_history.json")
    history: list[dict[str, Any]] = []
    try:
        if path.is_file():
            raw = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(raw, list):
                history = [item for item in raw if isinstance(item, dict)][-100:]
    except (OSError, ValueError, json.JSONDecodeError):
        logger.warning("Unable to restore trace history", exc_info=True)
    _api_state["trace_history_path"] = path
    _api_state["trace_history"] = history
    _api_state["trace_by_session"] = {
        str(item["session_id"]): item
        for item in history
        if item.get("session_id")
    }


def _persist_trace_history() -> None:
    """Persist trace summaries atomically; observability must never break a task."""
    path: Path = _api_state.get("trace_history_path") or (get_config_dir() / "trace_history.json")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".tmp")
        tmp.write_text(json.dumps(_api_state.get("trace_history", [])[-100:], ensure_ascii=False), encoding="utf-8")
        tmp.replace(path)
    except OSError:
        logger.warning("Unable to persist trace history", exc_info=True)


def _record_trace(session_id: str, agent: ReActAgent) -> dict[str, Any]:
    """Store a bounded, UI-friendly execution summary for the session."""
    trace = agent.tracer.to_dict()
    spans = trace.get("spans", [])
    events = [event for span in spans for event in span.get("events", [])]
    summary = {
        "trace_id": trace.get("trace_id"),
        "session_id": session_id,
        "recorded_at": datetime.utcnow().timestamp(),
        "total_duration_ms": trace.get("total_duration_ms"),
        "span_count": len(spans),
        "event_count": len(events),
        "tool_calls": sum(1 for event in events if event.get("name") == "tool_result"),
        "errors": sum(1 for span in spans if span.get("status") == "error"),
        "mode": trace.get("global_attributes", {}).get("mode"),
        # Keep historical drill-down useful without persisting prompts,
        # arguments, or tool output that may contain sensitive workspace data.
        "span_details": [
            {
                "name": str(span.get("name") or "span"),
                "duration_ms": span.get("duration_ms"),
                "status": str(span.get("status") or "ok"),
                "event_count": len(span.get("events") or []),
            }
            for span in spans[:80]
        ],
    }
    history = _api_state.setdefault("trace_history", [])
    history.append(summary)
    if len(history) > 100:
        del history[:-100]
    _api_state.setdefault("trace_by_session", {})[session_id] = summary
    _persist_trace_history()
    return summary


async def _schedule_session_summary(session_id: str, agent: ReActAgent) -> None:
    """Fire-and-forget claude-mem-style session summary (SessionEnd hook).

    Runs in a background task so it never blocks the response. Uses its own
    LLM adapter instance (not the agent's) to avoid racing a concurrent run,
    and closes it afterwards.
    """
    try:
        session_mgr: SessionManager | None = _api_state.get("session_mgr")
        if session_mgr is None:
            return
        # Skip already-summarized very short sessions (greetings/chit-chat).
        msgs = session_mgr.get_messages(session_id, limit=1)
        if not msgs:
            return
        cfg = getattr(agent, "config", None)
        if cfg is None:
            return
        from entelechy.models.llm_adapter import create_adapter

        llm = create_adapter(cfg)
        try:
            await session_mgr.summarize_session(session_id, llm)
        finally:
            try:
                await llm.close()
            except Exception:
                pass
    except Exception as exc:
        logger.debug("Background session summary skipped: %s", exc)


# The module-level name is kept for backwards compatibility with tests/routes
# that imported it.  ``lifespan`` points it at the same dict as
# ``_api_state["agents"]`` so there is exactly one per-session agent pool.
agents: dict = {}


def _agent_pool() -> dict:
    """Return the active per-session agent pool (never a stale empty shim)."""
    pool = _api_state.get("agents")
    if pool is not None:
        return pool
    return agents

# Language detection for source-file highlighting in the desktop client.
_LANG_MAP = {
    ".py": "python", ".js": "javascript", ".ts": "typescript", ".tsx": "tsx",
    ".jsx": "jsx", ".rs": "rust", ".go": "go", ".java": "java", ".c": "c",
    ".cpp": "cpp", ".h": "c", ".hpp": "cpp", ".json": "json", ".yaml": "yaml",
    ".yml": "yaml", ".toml": "toml", ".md": "markdown", ".sh": "bash",
    ".bash": "bash", ".zsh": "bash", ".html": "html", ".css": "css",
    ".sql": "sql", ".xml": "xml", ".diff": "diff", ".patch": "diff",
    ".txt": "text", ".rb": "ruby", ".php": "php", ".kt": "kotlin",
    ".swift": "swift", ".lua": "lua", ".r": "r", ".pl": "perl",
}
_IGNORE_DIRS = {".git", "node_modules", "__pycache__", ".workbuddy", ".venv", "venv", "target", "dist"}
_MAX_UPLOAD_BYTES = 25 * 1024 * 1024
_MAX_FS_WRITE_BYTES = 5 * 1024 * 1024
_FS_IO_TIMEOUT = 15.0
_FS_IO_TIMEOUT_DETAIL = (
    "文件系统访问超时：macOS 可能正在等待文件夹授权（TCC），"
    "请在系统弹窗中允许访问后重试。"
)


async def _run_fs_blocking(fn):
    """Run synchronous filesystem work off the event loop with a timeout.

    macOS TCC prompts (e.g. for ~/Documents) block ``os.listdir``/``stat``
    inside the kernel; executing that synchronously on the asyncio event loop
    freezes every HTTP endpoint, including /health. A worker thread plus a
    timeout keeps the API responsive and turns the hang into an actionable 504.
    """
    try:
        return await asyncio.wait_for(asyncio.to_thread(fn), timeout=_FS_IO_TIMEOUT)
    except asyncio.TimeoutError as exc:
        raise HTTPException(status_code=504, detail=_FS_IO_TIMEOUT_DETAIL) from exc
_MAX_TERMINAL_COMMAND_CHARS = 2000
_MAX_TERMINAL_OUTPUT_BYTES = 64 * 1024
_MAX_TERMINAL_CONCURRENT = 2
_MAX_TERMINAL_AUDIT_BYTES = 2 * 1024 * 1024
_MAX_PTY_SESSIONS = 2
_MAX_PTY_BUFFER_BYTES = 256 * 1024
_TERMINAL_DEFAULT_TIMEOUT = 15
_TERMINAL_MAX_TIMEOUT = 25
_TERMINAL_SECRET_ENV_HINTS = ("KEY", "SECRET", "TOKEN", "PASSWORD", "PASSWD", "CREDENTIAL")
# Host/runtime variables that must not leak into user shell commands:
# PyInstaller bootloader vars, Entelechy's own daemon flags, and interpreter /
# matplotlib paths that point at temporary locations inside the frozen process.
_TERMINAL_HOST_ENV_PREFIXES = ("_PYI_", "ENTELECHY_")
_TERMINAL_HOST_ENV_KEYS = frozenset({
    "MPLCONFIGDIR",
    "PYTHONHOME",
    "PYTHONPATH",
    "PYTHONSTARTUP",
    "PYTHONEXECUTABLE",
    "LD_LIBRARY_PATH",
    "DYLD_LIBRARY_PATH",
    "DYLD_INSERT_LIBRARIES",
    "DYLD_FALLBACK_LIBRARY_PATH",
})

# Origins that may drive state-changing requests against the local API:
# native Tauri webview origins plus local dev servers.
_TRUSTED_LOCAL_ORIGINS = frozenset({
    "http://localhost:1420",
    "http://localhost:5173",
    "http://127.0.0.1:1420",
    "http://127.0.0.1:5173",
    "tauri://localhost",
    "http://tauri.localhost",
    "https://tauri.localhost",
})
_MUTATING_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# High-risk mutations that only a local client (desktop/webview/CLI) may call.
_LOCAL_ONLY_MUTATION_PREFIXES = (
    "/fs/write",
    "/fs/mkdir",
    "/fs/rename",
    "/fs/delete",
    "/fs/roots/authorize",
    "/terminal/",
    "/config/save",
    "/workspace/trust",
    "/permissions/approve",
    "/permissions/mode",
    "/daemon/install",
    "/daemon/uninstall",
    "/browser/install",
    "/browser/policy",
    "/python/install-science",
    "/voice/install",
    "/skills/market/install",
    "/skills/market/uninstall",
    "/llm/proxy/activate",
    "/llm/proxy/deactivate",
)


def _terminal_env() -> dict[str, str]:
    """Build a stripped environment so shell commands never inherit API secrets
    or host runtime variables from the frozen sidecar."""
    env: dict[str, str] = {}
    for key, value in os.environ.items():
        upper = key.upper()
        if any(hint in upper for hint in _TERMINAL_SECRET_ENV_HINTS):
            continue
        if key.upper() in _TERMINAL_HOST_ENV_KEYS:
            continue
        if any(key.startswith(prefix) for prefix in _TERMINAL_HOST_ENV_PREFIXES):
            continue
        env[key] = value
    # Put the managed science venv on PATH when installed so `python3 script.py`
    # in the terminal gets the full data-science stack.
    try:
        from entelechy.core.python_env import science_venv_python

        science_py = science_venv_python()
        if science_py:
            venv_bin = os.path.dirname(science_py)
            env["PATH"] = venv_bin + os.pathsep + env.get("PATH", "/usr/bin:/bin")
            env["VIRTUAL_ENV"] = os.path.dirname(venv_bin)
    except Exception:
        pass
    return env


def _terminal_audit_path() -> Path:
    override = os.environ.get("ENTELECHY_TERMINAL_AUDIT_LOG")
    if override:
        return Path(override).expanduser()
    return get_config_dir() / "terminal_audit.jsonl"


def _append_terminal_audit(entry: dict) -> None:
    """Append one JSON line to the terminal audit log (best-effort, rotated)."""
    path = _terminal_audit_path()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        if path.exists() and path.stat().st_size > _MAX_TERMINAL_AUDIT_BYTES:
            rotated = path.with_name(path.name + ".1")
            rotated.unlink(missing_ok=True)
            path.rename(rotated)
        record = {"ts": datetime.now(timezone.utc).isoformat(), **entry}
        with path.open("a", encoding="utf-8") as fh:
            fh.write(json.dumps(record, ensure_ascii=False) + "\n")
    except OSError:
        logger.warning("terminal audit log write failed", exc_info=True)


def _terminal_policy_reason(command: str) -> str | None:
    """Evaluate a terminal command against the same hard-blocked patterns as the agent."""
    from entelechy.core.hard_harness import DANGEROUS_COMMAND_PATTERNS, PRIVILEGE_ESCALATION_PATTERNS

    for pattern in DANGEROUS_COMMAND_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE | re.DOTALL):
            return "command matches a blocked dangerous pattern"
    for pattern in PRIVILEGE_ESCALATION_PATTERNS:
        if re.search(pattern, command, re.IGNORECASE):
            return "privilege escalation commands are blocked"
    return None


def _kill_process_group(proc: asyncio.subprocess.Process) -> None:
    """Kill the whole process group started with ``start_new_session=True``."""
    if proc.returncode is not None:
        return
    try:
        if hasattr(os, "killpg"):
            # start_new_session makes the child its own group leader (pgid == pid).
            os.killpg(proc.pid, signal.SIGKILL)
        else:
            proc.kill()
    except (ProcessLookupError, PermissionError, OSError):
        try:
            if proc.returncode is None:
                proc.kill()
        except (ProcessLookupError, OSError):
            pass


async def _communicate_after_kill(proc: asyncio.subprocess.Process, grace: float = 3.0) -> tuple[bytes, bytes]:
    """Collect remaining output after killing a process without hanging forever.

    Grandchildren that escaped the process group (or still hold inherited pipe
    descriptors) can keep ``communicate()`` waiting indefinitely; a bounded
    wait plus transport teardown guarantees the HTTP handler returns promptly.
    """
    try:
        return await asyncio.wait_for(proc.communicate(), timeout=grace)
    except asyncio.TimeoutError:
        transport = getattr(proc, "_transport", None)
        if transport is not None:
            try:
                transport.close()
            except Exception:
                pass
        return b"", b""


def _is_loopback_client(request: Request) -> bool:
    host = request.client.host if request.client else ""
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return host.lower() == "localhost"


def _host_is_local(host: str) -> bool:
    host = (host or "").strip().lower()
    # "testclient" only comes from in-process ASGI tests, never a network peer.
    if host in {"localhost", "testclient"}:
        return True
    try:
        return ipaddress.ip_address(host).is_loopback
    except ValueError:
        return False


def _is_local_or_test_client(request: Request) -> bool:
    return _host_is_local(request.client.host if request.client else "")


def _is_trusted_local_origin(origin: str) -> bool:
    return origin.strip().rstrip("/").lower() in _TRUSTED_LOCAL_ORIGINS


def _local_request_denial(method: str, path: str, origin: str | None, client_host: str) -> str | None:
    """Return a denial reason for cross-site or remote state-changing requests."""
    if method.upper() not in _MUTATING_METHODS:
        return None
    local = _host_is_local(client_host)
    if local and origin and not _is_trusted_local_origin(origin):
        return "untrusted origin"
    if not local and path.startswith(_LOCAL_ONLY_MUTATION_PREFIXES):
        return "local request required"
    return None


def _initial_workspace_roots() -> set[Path]:
    configured = os.environ.get("ENTELECHY_WORKSPACE_ROOTS")
    if configured:
        raw_roots = [p for p in configured.split(os.pathsep) if p.strip()]
    else:
        raw_roots = [os.environ.get("ENTELECHY_WORKSPACE", os.getcwd())]
    roots: set[Path] = set()
    for raw in raw_roots:
        try:
            root = Path(raw).expanduser().resolve()
        except (OSError, RuntimeError, ValueError):
            continue
        if root.is_dir():
            roots.add(root)
    return roots or {Path.cwd().resolve()}


def _is_sensitive_local_path(path: Path) -> bool:
    home = Path.home().resolve()
    sensitive = {
        home / ".ssh", home / ".aws", home / ".kube", home / ".gnupg",
        home / ".entelechy", home / ".config" / "entelechy",
        home / ".netrc", home / ".npmrc", home / ".pypirc",
    }
    return any(path == item or item in path.parents for item in sensitive)


def _find_web_dist() -> Path | None:
    """Locate the built React client in source, installed, or frozen layouts."""
    candidates: list[Path] = []
    if configured := os.environ.get("ENTELECHY_WEB_DIST"):
        candidates.append(Path(configured).expanduser())
    if resource_root := os.environ.get("ENTELECHY_RESOURCE_ROOT"):
        candidates.append(Path(resource_root) / "client" / "dist")
        candidates.append(Path(resource_root) / "web_dist")
    candidates.append(Path(__file__).resolve().parent.parent / "client" / "dist")
    for candidate in candidates:
        try:
            resolved = candidate.resolve()
        except (OSError, RuntimeError):
            continue
        if (resolved / "index.html").is_file():
            return resolved
    return None


def _guess_lang(name: str) -> str:
    ext = os.path.splitext(name)[1].lower()
    return _LANG_MAP.get(ext, "text")


def _serialize_automation(a: "Automation") -> dict:
    """Convert an Automation into a JSON-friendly view for the client."""
    d = a.to_dict()
    d["next_run_iso"] = (
        datetime.fromtimestamp(a.next_run).isoformat() if a.next_run else None
    )
    d["last_run_iso"] = (
        datetime.fromtimestamp(a.last_run).isoformat() if a.last_run else None
    )
    d["created_iso"] = datetime.fromtimestamp(a.created_at).isoformat()
    d["runs"] = [
        {
            "run_at": datetime.fromtimestamp(r.run_at).isoformat(),
            "status": r.status,
            "output": (r.output or "")[:600],
            "error": r.error,
        }
        for r in a.runs[:10]
    ]
    return d


@asynccontextmanager
async def lifespan(app):
    """Manage agent lifecycle."""
    config = AgentConfig.load_default()
    _api_state["config"] = config
    _api_state["session_mgr"] = SessionManager(config.memory.db_path)
    # W02: execution state/transcript shares entelechy.db with sessions.
    from entelechy.core.run_store import RunStore

    _api_state["run_store"] = RunStore(config.memory.db_path)
    # Per-session agent pool: session_id → ReActAgent.  Reuse the module-level
    # dict so legacy route references and `_api_state["agents"]` never diverge.
    agents.clear()
    _api_state["agents"] = agents
    _api_state["permission_mode"] = "suggest"
    _api_state["trace_history"] = []
    _api_state["trace_by_session"] = {}
    _load_trace_history()
    # Lock to protect the agent pool dict
    _api_state["agents_lock"] = asyncio.Lock()

    # ---- Automation engine ----
    # Each scheduled automation runs a fresh agent via the factory below; if it
    # has `notify` enabled, the on_run hook pushes the result out.
    engine = get_engine()
    engine.set_agent_factory(_automation_agent_factory)
    engine.set_on_run(_automation_on_run)
    await engine.ensure_started()
    _api_state["automation_engine"] = engine
    # Background/async task manager (parallel sub-agents)
    from entelechy.core.background_tasks import BackgroundTaskManager

    bg_manager = BackgroundTaskManager.get_engine()
    bg_manager.configure_persistence(get_config_dir() / "background_tasks.json")
    # Background tasks still rely on legacy run_stream/checkpoint surfaces
    # during the W16 observation window (see _background_agent_factory).
    bg_manager.set_agent_factory(_background_agent_factory)
    bg_manager.set_session_manager(_api_state["session_mgr"])
    await bg_manager.resume_pending()
    _api_state["background_tasks"] = bg_manager

    # ---- Message gateway: resume iLink long-poll if a bot was bound ----
    from entelechy.gateway.manager import get_gateway

    gw = get_gateway()
    if gw.status()["channels"].get("ilink", {}).get("bound"):
        await gw.start_ilink_polling()
    # resume wecom/feishu long-connection bots
    for cid in ("wecom", "feishu"):
        if gw.status()["channels"].get(cid, {}).get("bound"):
            gw.start_bot(cid)
    _api_state["gateway"] = gw

    # ---- Proactive suggestion engine (P1-5) ----
    skill_mem = SkillMemory(skill_dir=config.evolution.skill_dir)
    _api_state["skill_memory"] = skill_mem
    _api_state["suggestion_engine"] = SuggestionEngine(
        session_mgr=_api_state["session_mgr"],
        skill_memory=skill_mem,
        automation_engine=engine,
    )

    # ---- Skill marketplace (P1-2) ----
    _api_state["skill_marketplace"] = get_marketplace()

    # ---- A4: run watchdog -------------------------------------------------
    # A worker that dies (or a process that is killed) leaves its run in
    # ``running`` with an expired lease forever.  Sweep periodically so such
    # runs reach a terminal/recoverable state instead of hanging the UI.
    async def _run_watchdog() -> None:
        store = _api_state.get("run_store")
        while True:
            try:
                await asyncio.sleep(60.0)
                if store is None:
                    continue
                recovered = await asyncio.to_thread(store.recover_interrupted_runs)
                if recovered:
                    logger.warning("run watchdog recovered interrupted runs: %s", recovered)
            except asyncio.CancelledError:
                raise
            except Exception:  # noqa: BLE001
                logger.debug("run watchdog sweep failed", exc_info=True)

    _api_state["run_watchdog"] = asyncio.create_task(_run_watchdog(), name="run-watchdog")

    logger.info("Entelechy API server started")
    yield
    watchdog = _api_state.pop("run_watchdog", None)
    if watchdog is not None:
        watchdog.cancel()
        try:
            await watchdog
        except (asyncio.CancelledError, Exception):  # noqa: BLE001
            pass
    # Cleanup all agents
    for agent in _api_state.get("agents", {}).values():
        try:
            await agent.close()
        except Exception:
            pass
    try:
        await engine.stop()
    except Exception:
        pass
    try:
        bg_manager = _api_state.get("background_tasks")
        if bg_manager is not None:
            await bg_manager.shutdown()
    except Exception:
        logger.exception("background task manager shutdown failed")
    try:
        gw = _api_state.get("gateway")
        if gw:
            await gw.stop_ilink_polling()
            gw.stop_all_bots()
    except Exception:
        pass
    logger.info("Entelechy API server stopped")


async def _automation_agent_factory(prompt: str):
    """Build a fresh native agent adapter to execute a scheduled automation.

    P0-1 legacy cutover: automations run through the native kernel (no legacy
    ReActAgent); each job still gets an isolated session.
    """
    from entelechy.core.session_runtime import NativeAgentAdapter

    config = _api_state["config"]
    return NativeAgentAdapter(config, scope="automation")


async def _background_agent_factory():
    """Legacy factory for background tasks (observation period, see W16).

    Background tasks stream events via ``agent.run_stream`` and persist
    checkpoints against legacy agent internals; migrating them to the native
    runner's event stream is scheduled after the desktop/chat/task cutover.
    """
    return ReActAgent(_api_state["config"], memory=MemoryManager())


async def _automation_on_run(auto: "Automation", record):
    """Optionally notify when an automation produces a result.

    Prefers the message gateway (WeChat / Feishu / WeCom / DingTalk) when any
    channel is bound; falls back to the legacy desktop notification otherwise.
    """
    if not auto.notify or record.status != "success":
        return
    try:
        summary = (record.output or "").strip().replace("\n", " ")[:200]
        title = f"⏰ 自动化 · {auto.name}"
        body = f"{auto.prompt[:120]}\n\n结果摘要：{summary or '（无输出）'}"
        from entelechy.gateway.manager import get_gateway

        gw = get_gateway()
        if gw.bound_count() > 0:
            if auto.notify_channel:
                await gw.send(auto.notify_channel, title, body)
            else:
                await gw.send_default(title, body)
            return
        from entelechy.tools.notification import send_notification

        await send_notification(
            message=f"[自动化 · {auto.name}]\n{record.output[:1500]}",
            title="Entelechy 自动化结果",
        )
    except Exception:
        logger.exception("automation notify failed")


def _session_history_messages(
    session_id: str,
    *,
    limit: int = 20,
    exclude_run_id: str | None = None,
) -> list:
    """Load recent plain user/assistant turns for a session (oldest → newest).

    Merges legacy ``session_messages`` with canonical ``run_messages`` via
    SessionManager; excludes ``exclude_run_id`` so a runner never sees the
    current run twice, and skips empty/system/tool rows.
    """
    from entelechy.models.llm_adapter import Message

    sm = _api_state.get("session_mgr")
    if sm is None:
        return []
    try:
        if exclude_run_id:
            try:
                msgs = sm.get_messages(session_id, limit=limit, exclude_run_id=exclude_run_id)
            except TypeError:
                msgs = sm.get_messages(session_id, limit=limit)
        else:
            msgs = sm.get_messages(session_id, limit=limit)
    except Exception as exc:  # noqa: BLE001
        logger.warning("Failed to load session history for %s: %s", session_id, exc)
        return []
    return [
        Message(role=m.role, content=m.content)
        for m in msgs
        if m.role in ("user", "assistant") and str(m.content or "").strip()
    ]


def _sync_agent_history(agent: ReActAgent, session_id: str, *, mode: str = "chat", limit: int = 20) -> list:
    """Rebuild an agent's in-memory conversation history from persisted turns.

    The DB (legacy + canonical) is the single source of truth, so switching
    between /chat and /task/stream (or resuming after a run finished) never
    leaves the agent with a stale or half-written transcript.
    """
    history = _session_history_messages(session_id, limit=limit)
    agent._conversation_history = history
    agent._last_history_mode = mode
    return history


def _get_agent_for_session(session_id: str, folder: str = "") -> ReActAgent:
    """Get or create a dedicated Agent for the given session."""
    config: AgentConfig = _api_state["config"]
    agents: dict = _api_state["agents"]
    if session_id not in agents:
        agent = ReActAgent(config, memory=MemoryManager())
        agent.session_id = session_id
        from entelechy.core.permissions import PermissionMode
        try:
            agent.permissions.set_mode(PermissionMode(_api_state.get("permission_mode", "suggest")))
        except ValueError:
            pass
        # IDE source-folder parity: jail this session's file tools to the
        # caller-provided folder (Codex ``--folder`` semantics). Stored on the
        # agent instance so shared config.workspace is never mutated.
        if folder:
            resolved_folder = str(Path(folder).expanduser().resolve())
            agent.session_workspace = resolved_folder
            # Keep the permission manager's write jail aligned with the
            # session folder instead of the sidecar's process cwd.
            permissions = getattr(agent, "permissions", None)
            if permissions is not None:
                permissions.workspace = resolved_folder
        # CRITICAL: restore persisted conversation history when creating the agent.
        # The agent's in-memory `_conversation_history` starts empty. Without this,
        # any session whose agent was not resident in this process (e.g. after the
        # sidecar restarted, or a new process picked up an existing session) would
        # lose ALL prior multi-turn context -- making the agent "forget" earlier
        # turns even though they are stored in the DB. Loading them here keeps
        # continuity across restarts and cache evictions.
        try:
            history = _session_history_messages(session_id, limit=20)
            if history:
                agent._conversation_history = history
                agent._last_history_mode = "react"
                logger.info("Restored %d history messages for session %s", len(history), session_id)
        except Exception as exc:
            logger.warning("Failed to restore history for session %s: %s", session_id, exc)
        agents[session_id] = agent
        logger.info("Created new Agent instance for session %s", session_id)
    return agents[session_id]


def _get_native_runtime(session_id: str, folder: str = ""):
    """P0-1: native session runtime (no legacy ReActAgent) for default paths."""
    from entelechy.core.session_runtime import build_native_runtime

    runtimes = _api_state.setdefault("native_runtimes", {})
    key = f"{session_id}::{folder or ''}"
    runtime = runtimes.get(key)
    if runtime is None:
        config: AgentConfig = _api_state["config"]
        runtime = build_native_runtime(
            config,
            session_id=session_id,
            folder=folder,
            permission_mode=_api_state.get("permission_mode", "suggest"),
        )
        runtimes[key] = runtime
        logger.info("Created native runtime for session %s (folder=%s)", session_id, folder or "-")
    return runtime


def _enable_auto_confirm(agent: ReActAgent) -> None:
    """Enable per-agent FULL_AUTO for a single already-approved desktop/IDE task.

    This must never mutate shared ``ToolSpec.requires_confirm`` flags: those
    are process-wide registry state and clearing them would globally disable
    confirmation for every session.  Instead we attach a confirmation callback
    to this agent's executor; route handlers additionally enforce loopback-only
    access before calling this helper.
    """
    from entelechy.core.permissions import PermissionMode

    try:
        agent.permissions.set_mode(PermissionMode.FULL_AUTO)
    except ValueError:
        pass

    async def _approve(tool_name: str, arguments: dict) -> bool:
        logger.info(
            "auto_confirm approved tool '%s' for session %s",
            tool_name,
            getattr(agent, "session_id", "?"),
        )
        return True

    executor = getattr(agent, "executor", None)
    if executor is not None and hasattr(executor, "set_confirm_callback"):
        executor.set_confirm_callback(_approve)
    logger.info("auto_confirm enabled for session %s", getattr(agent, "session_id", "?"))


def _get_or_create_run_store():
    from entelechy.core.run_store import RunStore

    store = _api_state.get("run_store")
    if store is None:
        cfg = _api_state.get("config")
        if cfg is None:
            raise RuntimeError("RunStore not initialized")
        store = RunStore(cfg.memory.db_path)
        _api_state["run_store"] = store
    return store


def _get_goal_store():
    """C7: GoalStore bound to the same database file as the RunStore."""
    from entelechy.core.goal_store import GoalStore

    store = _get_or_create_run_store()
    goal_store = _api_state.get("goal_store")
    if goal_store is None or Path(goal_store.db_path) != Path(store.db_path):
        goal_store = GoalStore(store.db_path)
        _api_state["goal_store"] = goal_store
    return goal_store, store


def build_goal_resume_prompt(goal: dict[str, Any]) -> str:
    """C7: 由持久化 goal 生成「继续上次未完成任务」的续跑任务文本。"""
    task = str(goal.get("task") or goal.get("goal") or "").strip()
    lines = [f"继续完成上次未完成的任务：{task}"]
    milestones = goal.get("milestones") or []
    if isinstance(milestones, list) and milestones:
        lines.append("上次执行计划与进度：")
        marks = {"done": "已完成", "skipped": "已跳过", "blocked": "受阻", "pending": "未完成"}
        for m in milestones[:10]:
            if not isinstance(m, dict):
                continue
            mark = marks.get(str(m.get("status") or ""), str(m.get("status") or "未完成"))
            evidence = f"（证据：{m.get('evidence')}）" if m.get("evidence") else ""
            lines.append(f"- [{mark}] {m.get('id')} {m.get('title')}{evidence}")
    progress = goal.get("progress") if isinstance(goal.get("progress"), dict) else {}
    gaps = progress.get("gaps") or []
    if gaps:
        lines.append("上次未满足的验收项：")
        lines.extend(f"- {g}" for g in gaps[:8])
    deliverables = progress.get("deliverables") or []
    if deliverables:
        lines.append("已产出交付物（可直接复用/校对，不要重复生成）：")
        for d in deliverables[:8]:
            if isinstance(d, dict) and (d.get("path") or d.get("name")):
                lines.append(f"- {d.get('name')}: {d.get('path')}")
    lines.append("请从中断处继续推进剩余里程碑并完成交付；已完成的部分不必重做。")
    return "\n".join(lines)


def _get_artifact_store():
    """Return the ArtifactStore bound to the current config DB (W11)."""
    from entelechy.artifacts.store import ArtifactStore

    target = get_data_paths().db_path
    store = _api_state.get("artifact_store")
    if store is None or Path(getattr(store, "db_path", "")) != Path(target):
        store = ArtifactStore(target)
        _api_state["artifact_store"] = store
    return store


def _get_explicit_memory_store():
    """Return the ExplicitMemoryStore bound to the current config DB (W14)."""
    from entelechy.memory.explicit_memory import ExplicitMemoryStore

    target = get_data_paths().db_path
    store = _api_state.get("explicit_memory_store")
    if store is None or Path(getattr(store, "db_path", "")) != Path(target):
        store = ExplicitMemoryStore(target)
        _api_state["explicit_memory_store"] = store
    return store


def _attachment_context_for(file_ids, query: str, cfg=None):
    """Build the bounded, untrusted attachment context for file_ids (W10)."""
    if not file_ids:
        return None
    from entelechy.core.attachments import build_attachment_context

    cfg = cfg or _api_state.get("config")
    llm = getattr(cfg, "llm", None) if cfg is not None else None
    try:
        budget = int(getattr(cfg, "attachment_budget_chars", 12000) or 12000) if cfg is not None else 12000
    except (TypeError, ValueError):
        budget = 12000
    return build_attachment_context(
        list(file_ids),
        query or "",
        uploads_dir=get_data_paths().uploads_dir,
        budget_chars=budget,
        model=getattr(llm, "model", None),
        provider=getattr(llm, "provider", None),
    )


def _select_runner_gateway(agent: Any, task: str) -> tuple[Any, str]:
    """C7/C6: route the runner to a task-specialised model + fallback chain.

    Mapping: coding intent -> ``code``; web/research/analysis wording ->
    ``reasoning``; everything else stays on the default chat model.  The
    returned gateway is a ``FallbackModelGateway`` when the router has other
    healthy profiles (primary failure auto-degrades with trace annotation)
    or an explicit ``routing.light_profile`` is configured for light tasks
    (planning / summarization).  Returns ``(gateway, profile_name)``; any
    failure falls back to ``agent.llm``.
    """
    cfg = getattr(agent, "config", None)
    routing = getattr(cfg, "routing", None)
    router = getattr(agent, "model_router", None)
    if router is None:
        return agent.llm, "default"
    primary: Any = agent.llm
    profile_name = "default"
    fallback_names: list[str] = []
    fallback_adapters: list[Any] = []
    routing_enabled = routing is not None and bool(getattr(routing, "enabled", False))
    try:
        from entelechy.models.llm_adapter import Message
        from entelechy.models.model_router import TaskType
        from entelechy.tools.profiles import select_tool_profile

        if routing_enabled:
            text = str(task or "")
            profile = select_tool_profile(text)
            if profile == "coding":
                task_type = TaskType.CODE
            elif profile == "web" or any(
                k in text for k in ("研究", "论文", "综述", "分析", "推理", "调研", "research")
            ):
                task_type = TaskType.REASONING
            else:
                task_type = TaskType.CHAT
            decision = router.route([Message(role="user", content=text)], task_type=task_type)
            chosen = getattr(decision, "profile", None) if decision is not None else None
            adapter = getattr(chosen, "adapter", None) if chosen is not None else None
            name = str(getattr(chosen, "name", "") or "")
            if adapter is not None and name and name != "default":
                primary = adapter
                profile_name = name
            fallback_names = [
                str(n) for n in (getattr(decision, "fallback_chain", None) or [])
                if n and str(n) != profile_name and str(n) != "default"
            ]

        # C6: fallback chain from the router's other healthy profiles.
        auto_fallback = bool(getattr(routing, "auto_fallback", True)) if routing is not None else False
        profiles = getattr(router, "_profiles", {}) or {}
        if auto_fallback and isinstance(profiles, dict):
            ordered = list(fallback_names) + [n for n in profiles if n not in fallback_names]
            added: set[str] = set()
            resolved_names: list[str] = []
            for fb_name in ordered:
                if fb_name in {"default", profile_name} or fb_name in added:
                    continue
                prof = profiles.get(fb_name)
                adapter = getattr(prof, "adapter", None)
                if adapter is not None and adapter is not primary:
                    added.add(fb_name)
                    resolved_names.append(fb_name)
                    fallback_adapters.append(adapter)
            fallback_names = resolved_names

        # C6: light tasks (planning / summarization) → explicit cheap profile.
        light_adapter = None
        light_name = str(getattr(routing, "light_profile", "") or "") if routing is not None else ""
        if light_name and isinstance(profiles, dict):
            prof = profiles.get(light_name)
            light_adapter = getattr(prof, "adapter", None) if prof is not None else None
            if light_adapter is primary:
                light_adapter = None

        if fallback_adapters or light_adapter is not None:
            from entelechy.core.model_gateway import FallbackModelGateway

            gateway = FallbackModelGateway(
                primary,
                fallback_adapters,
                light=light_adapter,
                primary_name=profile_name,
                fallback_names=fallback_names,
            )
            return gateway, profile_name
    except Exception as exc:  # noqa: BLE001
        logger.debug("task model routing skipped: %s", exc)
    return primary, profile_name


def _build_runner_for_run(run_id: str, session_id: str, folder: str = ""):
    """Build the canonical runner for a desktop run from the native kernel."""
    from entelechy.core.kernel import build_kernel_services, create_runner
    from entelechy.core.runner import AgentRuntimePolicy
    from entelechy.core.workspace_trust import WorkspaceTrustStore

    cfg = _api_state.get("config")
    # P0-1 legacy cutover: the main desktop path no longer constructs a legacy
    # ReActAgent; it builds a lightweight native session runtime instead (a
    # cached legacy agent from /chat or tests is still honored if present).
    agent = _api_state.get("agents", {}).get(session_id)
    if agent is None:
        agent = _get_native_runtime(session_id, folder=folder)
    agent_cfg = getattr(agent, "config", None) or cfg
    policy = AgentRuntimePolicy.from_config(agent_cfg)
    # Honor the per-run profile/budget chosen when the Run was created (e.g.
    # coding intent auto-upgrades core -> coding and raises the step budget).
    store = _get_or_create_run_store()
    run_row = store.get_run(run_id) or {}
    stored_policy = run_row.get("policy") if isinstance(run_row.get("policy"), dict) else {}
    run_spec = run_row.get("spec") if isinstance(run_row.get("spec"), dict) else {}
    selected_profile = str(run_spec.get("tool_profile") or stored_policy.get("tool_profile") or policy.tool_profile or "core")
    if selected_profile in {"core", "office", "coding", "web", "admin", "all"}:
        from dataclasses import fields, replace
        from entelechy.core.runner import AgentRuntimePolicy as _ARP

        allowed = {f.name for f in fields(_ARP)}
        overrides = {k: v for k, v in stored_policy.items() if k in allowed}
        overrides["tool_profile"] = selected_profile
        try:
            policy = replace(policy, **overrides)
        except Exception:
            policy.tool_profile = selected_profile
    workspace = (
        folder
        or getattr(agent, "session_workspace", None)
        or getattr(agent_cfg, "workspace", None)
        or os.getcwd()
    )
    task_text = str(run_spec.get("task") or "")
    try:
        gateway, routed_profile = _select_runner_gateway(agent, task_text)
    except Exception:  # noqa: BLE001
        gateway, routed_profile = agent.llm, "default"
    trusted = WorkspaceTrustStore().is_trusted(workspace)
    tools_cfg = getattr(agent_cfg, "tools", None)
    context: dict[str, Any] = {
        "workspace": str(workspace),
        "workspace_trusted": trusted,
        "session_id": session_id,
    }
    attachment_ctx = _attachment_context_for(
        run_spec.get("file_ids") or [],
        str(run_spec.get("task") or ""),
        agent_cfg,
    )
    if attachment_ctx is not None and attachment_ctx.text:
        context["attachment_context_text"] = attachment_ctx.text
        if attachment_ctx.vision_blocks:
            context["attachment_vision_blocks"] = list(attachment_ctx.vision_blocks)
    # Prior conversational turns (earlier runs + legacy chat/task messages) so
    # a new /task/stream run continues the session instead of forgetting it.
    # Current run's transcript is excluded to avoid duplicating this prompt.
    context["prior_messages"] = [
        {"role": m.role, "content": m.content}
        for m in _session_history_messages(session_id, limit=20, exclude_run_id=run_id)
    ]
    # C2: 跨 run 交付物摘要 — 注入本会话最近成功 run 的真实交付物路径，
    # 让后续任务直接复用先前产物而不是重新生成。
    try:
        prior_lines: list[str] = []
        for prior_run in store.list_runs(session_id=session_id, status="succeeded", limit=6):
            if prior_run.get("run_id") == run_id:
                continue
            prior_result = prior_run.get("result")
            deliverables = prior_result.get("deliverables") if isinstance(prior_result, dict) else None
            if not isinstance(deliverables, list):
                continue
            for item in deliverables[:8]:
                if not isinstance(item, dict):
                    continue
                name = str(item.get("name") or item.get("title") or "").strip()
                path = str(item.get("path") or "").strip()
                kind = str(item.get("kind") or "").strip()
                if path:
                    prior_lines.append(f"- {name or path}（{kind or 'file'}）: {path}")
            if len(prior_lines) >= 12:
                break
        if prior_lines:
            context["prior_deliverables_text"] = (
                "【本会话最近任务的交付物（真实路径，可直接读取/复用，勿重复生成）】\n"
                + "\n".join(prior_lines[:12])
            )
    except Exception:  # noqa: BLE001
        logger.debug("prior deliverables digest skipped for run %s", run_id, exc_info=True)
    # W14: default canonical desktop path reads only explicit memories /
    # accepted corrections scoped to the session workspace (not five-layer memory).
    try:
        from entelechy.memory.explicit_memory import ExplicitMemoryStore

        mem_store = _api_state.get("explicit_memory_store")
        if mem_store is None:
            mem_store = ExplicitMemoryStore()
            _api_state["explicit_memory_store"] = mem_store
        mem_ctx = {"text": ""}
        for project_key in dict.fromkeys([str(Path(str(workspace)).expanduser().resolve()), str(workspace)]):
            mem_ctx = mem_store.context_for(str(run_spec.get("task") or ""), project_key)
            if mem_ctx.get("text"):
                break
        if mem_ctx.get("text"):
            context["explicit_memory_text"] = mem_ctx["text"]
        # P1-6: memory/skill dirs for self-evolution loop + MEMORY.md/USER.md.
        try:
            evolution_cfg = getattr(agent_cfg, "evolution", None)
            skill_dir = getattr(evolution_cfg, "skill_dir", None) if evolution_cfg is not None else None
            if skill_dir:
                context["skill_dir"] = str(skill_dir)
        except Exception:  # noqa: BLE001
            pass
        context["memory_dir"] = str(get_data_paths().config_dir / "memory")
    except Exception as exc:  # noqa: BLE001
        logger.warning("Explicit memory injection failed for run %s: %s", run_id, exc)
    # C1: auto-load matching skills / MCP tools into the run context.
    if task_text:
        try:
            from entelechy.core.capability_bootstrap import build_capability_context

            cap = build_capability_context(
                task_text,
                workspace=str(workspace),
                registry=getattr(getattr(agent, "executor", None), "registry", None),
            )
            if cap.get("text"):
                context["capability_context_text"] = cap["text"]
            skill_names = [str(s.get("name")) for s in cap.get("skills") or []]
            mcp_names = [str(t.get("name")) for t in cap.get("mcp_tools") or []]
            if skill_names or mcp_names:
                context["auto_capabilities"] = skill_names + mcp_names
                try:
                    store.append_event(run_id, "run.capabilities", {
                        "skills": skill_names, "mcp_tools": mcp_names,
                    })
                except Exception:  # noqa: BLE001
                    pass
        except Exception as exc:  # noqa: BLE001
            logger.debug("capability bootstrap skipped for run %s: %s", run_id, exc)
    context["model_profile"] = routed_profile
    if routed_profile and routed_profile != "default":
        try:
            store.append_event(run_id, "run.model_routed", {
                "profile": routed_profile, "task": task_text[:160],
            })
        except Exception:  # noqa: BLE001
            pass
    from entelechy.core.runner_prompt import build_runner_system_prompt

    resolved_profile = policy.tool_profile or getattr(tools_cfg, "default_profile", "core") or "core"
    runner_kwargs: dict[str, Any] = {
        "store": store,
        "gateway": gateway,
        "executor": agent.executor,
        "policy": policy,
        "worker_id": f"api-worker-{run_id[-6:]}-{os.getpid()}",
        "system_prompt": build_runner_system_prompt(
            workspace=str(workspace), tool_profile=str(resolved_profile)
        ),
        "tool_profile": resolved_profile,
        "context": context,
    }
    try:
        services = build_kernel_services(
            store=store,
            gateway=gateway,
            executor=agent.executor,
            approval=getattr(agent, "approvals", None),
            sandbox=getattr(agent, "sandbox", None) or getattr(getattr(agent, "executor", None), "sandbox", None),
        )
        return create_runner(
            services,
            policy=policy,
            worker_id=runner_kwargs["worker_id"],
            system_prompt=runner_kwargs["system_prompt"],
            tool_profile=resolved_profile,
            context=context,
        )
    except TypeError as exc:
        # Legacy/test doubles may expose partial stubs (e.g. SimpleNamespace
        # executor); fall back to direct runner construction for compatibility.
        logger.debug("kernel services validation failed (%s); using direct runner", exc)
        from entelechy.core.runner import NativeAgentRunner

        return NativeAgentRunner(**runner_kwargs)


async def _ensure_run_task(
    run_id: str,
    session_id: str,
    *,
    folder: str = "",
    auto_confirm: bool = False,
):
    """Start (or return) the background execution task for a run.

    The HTTP response is only a subscriber; SSE disconnect never cancels this.
    """
    tasks = _api_state.setdefault("run_tasks", {})
    existing = tasks.get(run_id)
    if existing is not None and not existing.done():
        return existing
    store = _get_or_create_run_store()
    run = store.get_run(run_id)
    if run is None or run.get("status") not in {"queued", "running"}:
        return None
    if run.get("kind") != "native_agent":
        return None
    factory = _api_state.get("runner_factory")
    if factory is not None:
        runner = factory(
            run_id=run_id, session_id=session_id, folder=folder, auto_confirm=auto_confirm
        )
    else:
        if "agents_lock" not in _api_state or _api_state.get("config") is None:
            return None
        async with _api_state["agents_lock"]:
            runner = _build_runner_for_run(run_id, session_id, folder=folder)

    async def _run() -> None:
        from entelechy.core.approval_service import ApprovalService
        from entelechy.core.run_store import TERMINAL_RUN_STATES

        nonlocal runner
        try:
            result = await runner.run("", session_id=session_id, run_id=run_id)
            if auto_confirm:
                service = ApprovalService(store)
                for _ in range(100):
                    if result.status != "waiting_approval":
                        break
                    pending = service.pending(run_id)
                    if not pending:
                        break
                    for approval in pending:
                        try:
                            service.approve(
                                approval["request_id"],
                                authorizer="auto-confirm",
                                client_kind="cli",
                            )
                        except Exception:
                            pass
                    result = await runner.resume(run_id)
            # C2: persist a finished run as an episodic memory for later recall.
            try:
                from entelechy.core.memory_bootstrap import record_episode

                current_run = store.get_run(run_id) or {}
                spec_task = str((current_run.get("spec") or {}).get("task") or "")
                answer_text = str(getattr(result, "answer", "") or "").strip()
                if result.status == "succeeded" and answer_text:
                    await record_episode(
                        spec_task or "task",
                        answer_text,
                        success=True,
                        trace=[
                            {"tool": t.get("tool"), "status": t.get("status")}
                            for t in (getattr(result, "tool_calls", None) or [])[:30]
                        ],
                        project=folder or "default",
                    )
            except Exception:  # noqa: BLE001
                logger.debug("episode recording skipped for run %s", run_id)
            logger.info("Run %s finished: %s", run_id, result.status)
        except Exception as exc:  # noqa: BLE001
            logger.exception("Run %s task failed", run_id)
            try:
                current = store.get_run(run_id)
                if current is not None and current["status"] not in TERMINAL_RUN_STATES:
                    store.transition_run(
                        run_id,
                        "failed",
                        fields={"error": f"runner error: {type(exc).__name__}: {exc}"},
                    )
            except Exception:
                logger.debug("Failed to mark run %s failed", run_id, exc_info=True)
        finally:
            # Keep the cached per-session agent aligned with the canonical
            # transcript so an immediate /chat (or mixed-entry) turn sees the
            # run's answer instead of a half-written history.
            try:
                agent_for_sync = (_api_state.get("agents") or {}).get(session_id)
                if agent_for_sync is not None:
                    _sync_agent_history(agent_for_sync, session_id, mode="react")
            except Exception:
                logger.debug("Failed to sync agent history for session %s after run %s", session_id, run_id, exc_info=True)

    task = asyncio.create_task(_run(), name=f"run-{run_id}")
    tasks[run_id] = task

    def _cleanup(done_task):
        if tasks.get(run_id) is done_task:
            tasks.pop(run_id, None)

    task.add_done_callback(_cleanup)
    return task


# ---------------------------------------------------------------------------
# Build the FastAPI app
# ---------------------------------------------------------------------------

def create_app():
    """Create and configure the FastAPI application."""
    try:
        from fastapi import FastAPI, HTTPException
        from fastapi.responses import StreamingResponse
    except ImportError as exc:
        raise RuntimeError(
            "FastAPI not installed. Run: pip install -r requirements-api.txt"
        ) from exc

    app = FastAPI(
        title="Entelechy API",
        description="Self-Evolving AI Agent — REST API",
        version=ENTELECHY_VERSION,
        lifespan=lifespan,
    )

    # 首次预览的 2~3 秒主要花在 lxml/openpyxl 的冷导入上，后台先热身。
    threading.Thread(
        target=warm_preview_imports,
        name="preview-warmup",
        daemon=True,
    ).start()

    def _warm_matplotlib_cache() -> None:
        """Build matplotlib's shared font cache in the background once."""
        try:
            import matplotlib

            matplotlib.use("Agg")
            from matplotlib import font_manager

            _ = font_manager.fontManager.ttflist
        except Exception:
            pass

    threading.Thread(
        target=_warm_matplotlib_cache,
        name="mpl-warmup",
        daemon=True,
    ).start()

    @app.exception_handler(Exception)
    async def _unhandled_exception_handler(request: Request, exc: Exception):
        """Last-resort guard so low-level traceback text never reaches the client.

        Streaming endpoints sanitise their own errors, but any handler that
        raises outside those boundaries would otherwise return a bare 500 — or,
        for provider/proxy compression mismatches, a raw zlib message. Note
        this cannot rewrite a StreamingResponse whose body is already flowing;
        it covers every non-streaming route.
        """
        logger.exception("Unhandled error on %s %s", request.method, request.url.path)
        detail = friendly_gateway_error(exc)
        if detail == str(exc):
            # Genuine internal failure: name the type, not the internals.
            detail = f"服务器内部错误：{type(exc).__name__}"
        return JSONResponse(status_code=500, content={"detail": detail})

    bind_host = os.environ.get("ENTELECHY_BIND_HOST", "127.0.0.1").strip().lower()
    external_bind = bind_host not in {"127.0.0.1", "localhost", "::1"}
    workspace_roots = _initial_workspace_roots()

    def resolve_workspace_path(path: str, *, default_root: bool = False) -> Path:
        if not path and default_root:
            return sorted(workspace_roots, key=str)[0]
        if not path:
            raise HTTPException(status_code=400, detail="path required")
        try:
            target = Path(path).expanduser().resolve()
        except (OSError, RuntimeError, ValueError) as exc:
            raise HTTPException(status_code=400, detail=f"invalid path: {exc}") from exc
        if _is_sensitive_local_path(target):
            raise HTTPException(status_code=403, detail="sensitive path is not accessible")
        if not any(target == root or root in target.parents for root in workspace_roots):
            raise HTTPException(status_code=403, detail="path is outside authorized workspaces")
        return target

    # CORS: allow local dev origins (Vite, Tauri dev server, Tauri bundled
    # scheme) so the desktop/web client can call this API from the browser.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=[
            "http://localhost:1420",
            "http://localhost:5173",
            "tauri://localhost",
            "http://tauri.localhost",
        ],
        allow_credentials=False,
        allow_methods=["*"],
        allow_headers=["*"],
    )

    @app.middleware("http")
    async def require_remote_device_token(request, call_next):
        """Protect the full Agent API whenever it listens beyond loopback."""
        # Binding 0.0.0.0 must not lock the native desktop client out: requests
        # originating on the same machine remain local-trust, while LAN peers
        # must authenticate with the paired-device token.
        if not external_bind or request.method == "OPTIONS" or _is_loopback_client(request):
            return await call_next(request)
        path = request.url.path
        # Hashed frontend assets contain no user data and must be fetchable
        # before JavaScript can attach the paired-device header.
        if path in {
            "/", "/index.html", "/health", "/version", "/favicon.ico", "/logo.png",
            "/logo-orig.png", "/logo-splash.png", "/logo-splash-orig.png",
        } or path.startswith("/assets/"):
            return await call_next(request)
        from fastapi.responses import JSONResponse

        token = request.headers.get("X-Device-Token")
        # RemoteGateway owns pairing state; the message gateway has a different
        # responsibility and must not be used as the auth authority.
        from entelechy.remote.gateway import get_remote_gateway

        if not get_remote_gateway().authenticate(token):
            return JSONResponse(
                status_code=401,
                content={"detail": "valid X-Device-Token required for remote access"},
            )
        return await call_next(request)

    @app.middleware("http")
    async def local_request_guard(request, call_next):
        """Cross-site Origin allowlist + local-only enforcement for mutations.

        - A local browser request (desktop webview, dev server or a malicious
          page open on the same machine) may only mutate state when its Origin
          is a trusted local origin; otherwise 403.
        - Non-local peers may not call high-risk local mutations (filesystem
          writes, terminal, config/agent permissions), even with a device token.
        """
        denial = _local_request_denial(
            request.method,
            request.url.path,
            request.headers.get("origin"),
            request.client.host if request.client else "",
        )
        if denial:
            return JSONResponse(status_code=403, content={"detail": denial})
        return await call_next(request)

    @app.get("/health")
    async def health():
        """Lightweight health probe used by the client connection indicator."""
        config = _api_state.get("config")
        session_mgr = _api_state.get("session_mgr")
        components = {}
        # LLM configuration
        if config and getattr(config, "llm", None) and config.llm.api_key:
            components["llm"] = {"status": "ready", "provider": config.llm.provider}
        else:
            components["llm"] = {"status": "not_configured"}
        # Session store
        try:
            if session_mgr is not None:
                session_mgr.list_sessions(limit=1)
                components["database"] = {"status": "healthy"}
            else:
                components["database"] = {"status": "not_initialized"}
        except Exception as exc:  # pragma: no cover - defensive
            components["database"] = {"status": "unhealthy", "error": str(exc)}
        overall = "healthy" if all(
            c["status"] in ("ready", "healthy") for c in components.values()
        ) else "degraded"
        # Connectivity probe semantics: the client uses this endpoint purely to
        # decide "is the backend reachable?". A 503 here would make the UI report
        # "disconnected" even when the server is up (e.g. when the LLM key is
        # injected via env at runtime but absent from config.json). So we always
        # return 200 when the process can answer, and surface the real
        # health/degradation detail inside the JSON body instead.
        #
        # `needs_setup` drives the first-run onboarding sheet in the desktop
        # client: reachable backend, but no usable credential yet.
        return JSONResponse(
            content={
                "status": overall,
                "connected": True,
                "needs_setup": components["llm"]["status"] != "ready",
                "components": components,
            },
            status_code=200,
        )

    @app.get("/generated/{name:path}")
    async def serve_generated(name: str):
        """Serve agent-generated artifacts (e.g. images from image_generate)."""
        gdir = get_generated_dir().resolve()
        target = (gdir / name).resolve()
        # Prevent path traversal outside the generated directory.
        if target != gdir and gdir not in target.parents:
            raise HTTPException(status_code=400, detail="invalid path")
        if not target.is_file():
            raise HTTPException(status_code=404, detail="not found")

        headers: dict[str, str] = {}
        if target.suffix.lower() in {".html", ".htm"}:
            # 生成的 HTML 可能在 iframe 中交互，但绝不能拿到本地 API / 文件系统。
            # sandbox 使其处于不透明源；CSP 再切断 fetch/XHR 与外部脚本。
            headers["Content-Security-Policy"] = (
                "sandbox allow-scripts; default-src 'none'; "
                "img-src * data: blob:; style-src 'unsafe-inline' *; "
                "font-src * data:; script-src 'unsafe-inline' 'unsafe-eval'; "
                "connect-src 'none'; frame-src 'none';"
            )
            headers["X-Content-Type-Options"] = "nosniff"
        return FileResponse(target, headers=headers or None)

    @app.get("/artifacts/preview")
    async def artifact_preview(name: str):
        """Return a renderable preview manifest for a generated artifact."""
        try:
            return await asyncio.to_thread(build_artifact_preview, name)
        except ArtifactPreviewError as exc:
            return JSONResponse(
                status_code=exc.status,
                content={"error": exc.message, "code": exc.code},
            )
        except Exception as exc:  # pragma: no cover - 防御性兜底
            logger.warning("artifact preview failed for %s: %s", name, exc)
            return JSONResponse(
                status_code=500,
                content={"error": "预览生成失败，请下载查看", "code": "preview_error"},
            )

    def _artifact_error(exc):
        return JSONResponse(
            status_code=getattr(exc, "status", 400),
            content={"error": getattr(exc, "message", str(exc)), "code": getattr(exc, "code", "artifact_error")},
        )

    async def _read_json_body(request: Request, *, required: bool = False) -> dict[str, Any]:
        try:
            data = await request.json()
        except Exception:
            if required:
                raise HTTPException(status_code=400, detail="JSON body is required")
            return {}
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        return data

    @app.get("/artifacts/templates")
    async def artifact_templates(kind: str | None = None):
        """List built-in DOCX / PPTX templates (W11)."""
        from entelechy.artifacts.templates import list_templates

        templates = list_templates(kind)
        return {"templates": templates, "count": len(templates)}

    @app.get("/artifacts/environment")
    async def artifact_environment():
        """Report LibreOffice / QuickLook availability for office preview (W12)."""
        from entelechy.artifacts.preview import get_preview_environment

        return get_preview_environment()

    @app.get("/artifacts")
    async def artifact_list(limit: int = 50, source_run_id: str | None = None):
        """List artifact deliverables ordered by most recently updated."""
        from entelechy.artifacts.model import ArtifactError

        try:
            store = _get_artifact_store()
            items = store.list_artifacts(limit=max(1, min(200, int(limit or 50))), source_run_id=source_run_id)
        except ArtifactError as exc:
            return _artifact_error(exc)
        return {"artifacts": items, "count": len(items)}

    @app.post("/artifacts/generate")
    async def artifact_generate(request: Request):
        """Generate a versioned DOCX/PPTX artifact from structured spec + template."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact generation requires a local client")
        from entelechy.artifacts.generate import generate_artifact
        from entelechy.artifacts.model import ArtifactError

        data = await _read_json_body(request, required=True)
        kind = str(data.get("kind") or "").strip().lower()
        nested = data.get("spec")
        meta_keys = {"kind", "template", "source_run_id", "source_files", "filename", "spec"}
        spec = nested if isinstance(nested, dict) else {k: v for k, v in data.items() if k not in meta_keys}
        try:
            artifact = await asyncio.to_thread(
                generate_artifact,
                kind,
                spec,
                template=data.get("template"),
                store=_get_artifact_store(),
                source_run_id=data.get("source_run_id"),
                source_files=list(data.get("source_files") or []),
                filename=data.get("filename"),
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return artifact

    @app.post("/artifacts/adopt")
    async def artifact_adopt(request: Request):
        """Register an existing generated file as a versioned artifact (idempotent)."""
        from entelechy.artifacts.model import ArtifactError

        data = await _read_json_body(request, required=True)
        name = str(data.get("name") or "").strip()
        try:
            artifact = await asyncio.to_thread(
                _get_artifact_store().adopt_generated_file,
                name,
                source_run_id=data.get("source_run_id"),
                title=data.get("title"),
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return artifact

    @app.get("/artifacts/{artifact_id}")
    async def artifact_detail(artifact_id: str):
        """Return one artifact with its current version and lineage chain."""
        from entelechy.artifacts.model import ArtifactError

        try:
            return await asyncio.to_thread(_get_artifact_store().get_artifact, artifact_id)
        except ArtifactError as exc:
            return _artifact_error(exc)

    @app.post("/artifacts/{artifact_id}/edit")
    async def artifact_edit(artifact_id: str, request: Request):
        """Apply a partial paragraph/slide edit; always creates a new version."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact edits require a local client")
        from entelechy.artifacts.edit import edit_artifact
        from entelechy.artifacts.model import ArtifactError

        payload = await _read_json_body(request, required=True)
        try:
            updated = await asyncio.to_thread(
                edit_artifact, artifact_id, payload, store=_get_artifact_store()
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return updated

    @app.post("/artifacts/{artifact_id}/rewrite")
    async def artifact_rewrite_slide(artifact_id: str, request: Request):
        """AI rewrite one PPTX slide (title + bullets) into a new immutable version."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact edits require a local client")
        import json as _json
        from entelechy.artifacts.edit import extract_pptx_slide, upgrade_pptx_slide
        from entelechy.artifacts.model import ArtifactError
        from entelechy.config import AgentConfig
        from entelechy.models.llm_adapter import Message, create_adapter

        payload = await _read_json_body(request, required=True)
        try:
            slide_index = int(payload.get("slide_index") or 1)
            instruction = str(
                payload.get("instruction") or "精简表达、突出结论与关键数据，保持中文专业汇报风格"
            ).strip()[:500]
            store = _get_artifact_store()
            info = await asyncio.to_thread(extract_pptx_slide, artifact_id, slide_index, store=store)
        except ArtifactError as exc:
            return _artifact_error(exc)
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="slide_index must be an integer")

        prompt = (
            "你是专业的演示文稿编辑。请按用户要求重写下面这一页 PowerPoint 的文字。\n"
            f"改写要求：{instruction}\n"
            f"原始标题：{info.get('title') or '（无）'}\n"
            "原始正文：\n" + "\n".join(f"- {ln}" for ln in (info.get("lines") or [])) + "\n\n"
            "输出严格 JSON（不要 Markdown 代码块/解释）："
            '{"title":"新的标题（不超过28个字）","bullets":["要点1","要点2","要点3"]}\n'
            "要求：bullets 3-6 条，每条不超过 45 个字，事实/数字不得编造，保留原意。"
        )
        cfg = AgentConfig.load_default()
        llm = create_adapter(cfg)
        try:
            kwargs: dict[str, Any] = {"temperature": 0.4, "max_tokens": 1500, "reasoning_effort": "low"}
            try:
                try:
                    resp = await llm.chat([Message(role="user", content=prompt)], **kwargs)
                except TypeError:
                    kwargs.pop("reasoning_effort", None)
                    resp = await llm.chat([Message(role="user", content=prompt)], **kwargs)
            except Exception as exc:
                logger.warning("artifact slide rewrite LLM failed: %s", exc)
                raise HTTPException(status_code=502, detail=f"AI 改写失败: {exc}") from exc
        finally:
            try:
                await llm.close()
            except Exception:
                pass

        raw = (getattr(resp, "content", "") or "").strip()
        raw = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw, flags=re.S).strip()
        m = re.search(r"\{[\s\S]*\}", raw)
        parsed: dict[str, Any] = {}
        if m:
            try:
                parsed = _json.loads(m.group(0))
            except Exception:
                parsed = {}
        title = str(parsed.get("title") or "").strip()[:60]
        raw_bullets = parsed.get("bullets")
        bullets = (
            [str(b).strip() for b in raw_bullets if str(b).strip()][:6]
            if isinstance(raw_bullets, list) else []
        )
        if not title and not bullets:
            raise HTTPException(status_code=502, detail="AI 改写结果格式无效，请重试")
        try:
            return await asyncio.to_thread(
                upgrade_pptx_slide,
                artifact_id,
                slide_index,
                title=title or str(info.get("title") or ""),
                bullets=bullets or list(info.get("lines") or [])[:6],
                instruction=instruction,
                store=store,
            )
        except ArtifactError as exc:
            return _artifact_error(exc)

    @app.post("/artifacts/{artifact_id}/export")
    async def artifact_export(artifact_id: str, request: Request):
        """Export the current artifact version to a local file."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact export requires a local client")
        from entelechy.artifacts.edit import export_artifact
        from entelechy.artifacts.model import ArtifactError

        payload = await _read_json_body(request, required=False)
        try:
            result = await asyncio.to_thread(
                export_artifact,
                artifact_id,
                target_dir=payload.get("target_dir"),
                filename=payload.get("filename"),
                overwrite=bool(payload.get("overwrite", False)),
                format=payload.get("format"),
                store=_get_artifact_store(),
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return result

    @app.post("/artifacts/{artifact_id}/handoff")
    async def artifact_handoff(artifact_id: str, request: Request):
        """Hand complex edits to the OS external editor (dry_run skips launching)."""
        from entelechy.artifacts.edit import handoff_artifact
        from entelechy.artifacts.model import ArtifactError

        payload = await _read_json_body(request, required=False)
        dry_run = bool(payload.get("dry_run", False))
        if not dry_run and not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="external editor handoff requires a local client")
        try:
            result = await asyncio.to_thread(
                handoff_artifact, artifact_id, dry_run=dry_run, store=_get_artifact_store()
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return result

    @app.post("/artifacts/{artifact_id}/verify")
    async def artifact_verify(artifact_id: str, request: Request):
        """Run the independent verifier and persist verified_success separately (W12)."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact verification requires a local client")
        from entelechy.artifacts.model import ArtifactError
        from entelechy.artifacts.verifier import verify_artifact_file

        payload = await _read_json_body(request, required=False)
        try:
            store = _get_artifact_store()
            artifact = await asyncio.to_thread(store.get_artifact, artifact_id)
            lineage = artifact.get("lineage") or {}
            expected_citations = payload.get("expected_citations")
            if expected_citations is None:
                expected_citations = lineage.get("citations") or None
            constraints = payload.get("constraints") if isinstance(payload.get("constraints"), dict) else {}
            result = await asyncio.to_thread(
                verify_artifact_file,
                artifact["name"],
                constraints=constraints,
                expected_citations=expected_citations,
                expected_numbers=payload.get("expected_numbers"),
                source_text=payload.get("source_text"),
                strict_numbers=bool(payload.get("strict_numbers", False)),
                exported_path=payload.get("exported_path"),
            )
            recorded = await asyncio.to_thread(
                store.record_verification, artifact_id, result, version=artifact["latest_version"]
            )
            detail = await asyncio.to_thread(store.get_artifact, artifact_id)
            return {
                "ok": True,
                "artifact_id": artifact_id,
                "version": artifact["latest_version"],
                "verified_success": bool(result["verified_success"]),
                "verification": recorded,
                "artifact": detail,
            }
        except ArtifactError as exc:
            return _artifact_error(exc)

    @app.post("/artifacts/{artifact_id}/accept")
    async def artifact_accept(artifact_id: str, request: Request):
        """Record explicit user acceptance; never changes verified_success (W12)."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="artifact acceptance requires a local client")
        from entelechy.artifacts.model import ArtifactError

        payload = await _read_json_body(request, required=False)
        accepted = bool(payload.get("accepted", True))
        version = payload.get("version")
        if version is not None:
            try:
                version = int(version)
            except (TypeError, ValueError):
                raise HTTPException(status_code=400, detail="version must be an integer")
        try:
            record = await asyncio.to_thread(
                _get_artifact_store().record_user_acceptance,
                artifact_id,
                accepted=accepted,
                accepted_by=str(payload.get("accepted_by") or "local-user"),
                note=payload.get("note"),
                version=version,
            )
        except ArtifactError as exc:
            return _artifact_error(exc)
        return {
            "ok": True,
            "artifact_id": artifact_id,
            "version": record["version"],
            "user_accepted": accepted,
            "acceptance": record,
        }

    @app.get("/office/eval/tasks")
    async def office_eval_tasks():
        """Return the fixed office task catalog (10-20 tasks, W12)."""
        from entelechy.eval.office_tasks import GOLDEN_DISCLAIMER, get_office_eval_tasks

        tasks = get_office_eval_tasks()
        return {"count": len(tasks), "tasks": tasks, "disclaimer": GOLDEN_DISCLAIMER}

    @app.post("/office/eval/golden")
    async def office_eval_golden(request: Request):
        """Run deterministic G04/G05/G06 golden evaluation against this backend."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="office evaluation requires a local client")
        from entelechy.eval.office_tasks import run_golden_evaluation

        report = await asyncio.to_thread(run_golden_evaluation, store=_get_artifact_store())
        return report

    @app.get("/metrics")
    async def metrics_endpoint():
        """Prometheus metrics endpoint."""
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse(
            content=get_metrics(),
            media_type="text/plain; version=0.0.4; charset=utf-8",
        )

    @app.get("/readiness")
    async def readiness():
        """Readiness probe — checks if the service is ready to accept traffic.

        Unlike /health (which checks component health), /readiness confirms
        that a valid LLM provider is configured and the agent is bound.
        """
        checks: dict[str, str] = {}
        ready = True

        # Check LLM config
        config = _api_state.get("config")
        if config and hasattr(config, "llm") and config.llm.api_key:
            checks["llm"] = "ready"
        else:
            checks["llm"] = "not_configured"
            ready = False

        # Check agent binding (the pool is populated lazily on first session)
        pool = _agent_pool()
        if pool:
            checks["agent"] = "bound"
            checks["sessions"] = str(len(pool))
        else:
            checks["agent"] = "not_bound"
            # Agent not bound is not necessarily fatal for readiness

        status_code = 200 if ready else 503
        return Response(
            content=json.dumps({"status": "ready" if ready else "not_ready", "checks": checks}),
            status_code=status_code,
            media_type="application/json",
        )

    @app.get("/cost")
    async def cost_summary(
        session_id: str | None = None,
        hours: float | None = None,
    ):
        """Cost tracking summary endpoint.

        Query params:
            session_id: Filter to a specific session.
            hours: Look back N hours (default: all time).
        """
        try:
            from entelechy.core.cost_tracker import get_cost_tracker
            tracker = get_cost_tracker()
            since = None
            if hours is not None:
                import time as _time
                since = _time.time() - hours * 3600
            summary = tracker.summary(since=since, session_id=session_id)
            return {
                "total_calls": summary.total_calls,
                "total_prompt_tokens": summary.total_prompt_tokens,
                "total_completion_tokens": summary.total_completion_tokens,
                "total_tokens": summary.total_tokens,
                "total_cost_usd": summary.total_cost_usd,
                "by_model": summary.by_model,
                "by_session": summary.by_session,
            }
        except Exception as exc:
            return {"error": str(exc), "total_calls": 0, "total_cost_usd": 0.0}

    # ---------------------------------------------------------------------------
    # File upload endpoints
    # ---------------------------------------------------------------------------

    @app.post("/upload")
    async def upload_file(file: UploadFile = File(...)):
        """Upload a file for processing.

        Returns the file_id which can be used in chat/task requests. Uploads
        live under the unified config directory instead of a cwd-relative
        ``uploads/`` folder (which is unstable for Finder-launched sidecars).
        """
        try:
            uploads_dir = get_data_paths().uploads_dir
            uploads_dir.mkdir(parents=True, exist_ok=True)

            file_id = os.urandom(8).hex()
            safe_name = Path(file.filename or "upload.bin").name
            if not safe_name or safe_name in {".", ".."}:
                safe_name = "upload.bin"
            file_path = uploads_dir / f"{file_id}_{safe_name}"

            content = await file.read(_MAX_UPLOAD_BYTES + 1)
            if len(content) > _MAX_UPLOAD_BYTES:
                raise HTTPException(status_code=413, detail="upload exceeds 25 MiB limit")
            with open(file_path, "wb") as f:
                f.write(content)

            from entelechy.core.attachments import mime_type_for

            logger.info("Uploaded file: %s", file_path)
            return JSONResponse({
                "file_id": file_id,
                "file_name": safe_name,
                "file_path": str(file_path),
                "file_size": len(content),
                "mime_type": mime_type_for(file_path),
                "sha256": hashlib.sha256(content).hexdigest(),
            })
        except HTTPException:
            raise
        except Exception as e:
            logger.exception("File upload failed")
            raise HTTPException(status_code=500, detail=str(e))

    @app.get("/attachments/{file_id}")
    async def get_attachment_manifest(file_id: str):
        """Return the parsed AttachmentManifest for an uploaded file (W10)."""
        from entelechy.core.attachments import ingest_file_id

        manifest = ingest_file_id(file_id)
        if manifest is None:
            raise HTTPException(status_code=404, detail=f"Attachment not found: {file_id}")
        return manifest.public_dict()

    @app.get("/attachments/{file_id}/chunks")
    async def get_attachment_chunks(file_id: str, query: str = "", limit: int = 5):
        """On-demand chunk retrieval for large attachments (W10)."""
        from entelechy.core.attachments import ingest_file_id, retrieve_chunks

        manifest = ingest_file_id(file_id)
        if manifest is None:
            raise HTTPException(status_code=404, detail=f"Attachment not found: {file_id}")
        chunks = retrieve_chunks([manifest], query, limit=max(1, min(50, int(limit or 5))))
        return {
            "file_id": file_id,
            "query": query,
            "count": len(chunks),
            "manifest": manifest.public_dict(),
            "chunks": [chunk.to_dict() for chunk in chunks],
        }

    @app.post("/chat", response_model=ChatResponse)
    async def chat(req: ChatRequest):
        """Simple conversational chat (no tools)."""
        session_mgr: SessionManager = _api_state["session_mgr"]

        session_id = req.session_id or session_mgr.create_session(title=req.message[:30], project=req.project, folder=req.folder)

        # W10: attachment data is transient model context, never session memory.
        attachment_ctx = _attachment_context_for(req.file_ids, req.message)
        attachment_context = attachment_ctx.text if attachment_ctx is not None else None
        attachment_blocks = (
            attachment_ctx.vision_blocks
            if attachment_ctx is not None and attachment_ctx.vision_blocks
            else None
        )

        # Per-session agent — no cross-session data races. Rebuild history from
        # the persisted transcript BEFORE recording the current user message so
        # the restored history never duplicates the prompt being sent now.
        # P0-1 legacy cutover: cached/injected legacy agents still serve this
        # endpoint, otherwise the native runtime answers without ReActAgent.
        native_runtime = None
        native_history: list[dict[str, Any]] = []
        async with _api_state["agents_lock"]:
            agent = _api_state.get("agents", {}).get(session_id)
            if agent is not None:
                _sync_agent_history(agent, session_id, mode="chat")
            else:
                native_runtime = _get_native_runtime(session_id, folder=req.folder or "")
                native_history = [
                    {"role": m.role, "content": m.content}
                    for m in _session_history_messages(session_id, limit=20)
                ]
        session_mgr.add_message(session_id, "user", req.message)

        if native_runtime is not None:
            from entelechy.core.session_runtime import native_chat_reply

            try:
                reply = await native_chat_reply(
                    native_runtime, req.message,
                    history=native_history,
                    attachment_context=attachment_context,
                )
            except Exception as exc:  # noqa: BLE001
                reply = friendly_gateway_error(exc)
            session_mgr.add_message(session_id, "assistant", reply)
            if req.stream:
                async def _native_stream():
                    yield f"data: {json.dumps({'type': 'answer', 'content': reply}, ensure_ascii=False)}\n\n"
                    yield f"data: {json.dumps({'done': True, 'session_id': session_id}, ensure_ascii=False)}\n\n"

                return StreamingResponse(_native_stream(), media_type="text/event-stream")
            return ChatResponse(answer=reply, session_id=session_id, mode="chat")

        if req.stream:
            async def _stream():
                buffer = ""
                try:
                    async for chunk in agent.chat_stream(
                        req.message,
                        attachment_context=attachment_context,
                        attachment_blocks=attachment_blocks,
                    ):
                        buffer += chunk
                        yield f"data: {json.dumps({'type': 'answer', 'content': buffer}, ensure_ascii=False)}\n\n"
                except Exception as exc:
                    yield f"data: {json.dumps({'type': 'error', 'content': friendly_gateway_error(exc)}, ensure_ascii=False)}\n\n"
                session_mgr.add_message(session_id, "assistant", buffer)
                # SessionEnd hook (claude-mem style): background summary.
                asyncio.create_task(_schedule_session_summary(session_id, agent))
                yield f"data: {json.dumps({'done': True, 'session_id': session_id}, ensure_ascii=False)}\n\n"

            return StreamingResponse(_stream(), media_type="text/event-stream")

        # Non-streaming path: guarded as well. Left unguarded this escaped to
        # FastAPI and surfaced as a bare 500 with no user-actionable detail.
        try:
            buffer = ""
            async for chunk in agent.chat_stream(
                req.message,
                attachment_context=attachment_context,
                attachment_blocks=attachment_blocks,
            ):
                buffer += chunk
        except Exception as exc:
            buffer = friendly_gateway_error(exc)
        session_mgr.add_message(session_id, "assistant", buffer)
        # SessionEnd hook (claude-mem style): background summary.
        asyncio.create_task(_schedule_session_summary(session_id, agent))

        return ChatResponse(answer=buffer, session_id=session_id, mode="chat")

    @app.post("/task", response_model=TaskResponse)
    async def task(req: TaskRequest, request: Request):
        """ReAct task execution with tools."""
        if req.auto_confirm and not _is_loopback_client(request):
            raise HTTPException(
                status_code=403,
                detail="auto_confirm is only allowed for loopback clients",
            )
        session_mgr: SessionManager = _api_state["session_mgr"]

        session_id = req.session_id or session_mgr.create_session(title=req.task[:30], project=req.project, folder=req.folder)

        # W10: attachment data is transient model context, never session memory.
        attachment_ctx = _attachment_context_for(req.file_ids, req.task)
        attachment_context = attachment_ctx.text if attachment_ctx is not None else None
        attachment_blocks = (
            attachment_ctx.vision_blocks
            if attachment_ctx is not None and attachment_ctx.vision_blocks
            else None
        )

        # Per-session agent — sync persisted history before recording the new
        # user turn so the prompt is never double-injected into context.
        # P0-1 legacy cutover: default path uses the native kernel; cached or
        # injected legacy agents (e.g. tests / explicit legacy sessions) still work.
        native_runtime = None
        async with _api_state["agents_lock"]:
            agent = _api_state.get("agents", {}).get(session_id)
            if agent is not None:
                _sync_agent_history(agent, session_id, mode="react")
                if req.auto_confirm:
                    _enable_auto_confirm(agent)
            else:
                native_runtime = _get_native_runtime(session_id, folder=req.folder or "")
        session_mgr.add_message(session_id, "user", req.task)

        if native_runtime is not None:
            from entelechy.core.kernel import build_kernel_services, create_runner
            from entelechy.core.runner import AgentRuntimePolicy
            from entelechy.core.permissions import PermissionMode

            if req.auto_confirm:
                try:
                    if native_runtime.permissions is not None:
                        native_runtime.permissions.set_mode(PermissionMode.FULL_AUTO)
                except Exception:  # noqa: BLE001
                    pass

                async def _approve_native(tool_name: str, arguments: dict) -> bool:
                    return True

                if hasattr(native_runtime.executor, "set_confirm_callback"):
                    native_runtime.executor.set_confirm_callback(_approve_native)
            gateway, _profile = _select_runner_gateway(native_runtime, req.task)
            services = build_kernel_services(
                store=_get_or_create_run_store(),
                gateway=gateway,
                executor=native_runtime.executor,
                sandbox=native_runtime.sandbox,
            )
            run_context: dict[str, Any] = {
                "workspace": native_runtime.session_workspace or "",
                "session_id": session_id,
            }
            if attachment_context:
                run_context["attachment_context_text"] = attachment_context
            runner = create_runner(
                services,
                policy=AgentRuntimePolicy.from_config(native_runtime.config),
                context=run_context,
            )
            run_result = await runner.run(req.task, session_id=session_id)
            answer = run_result.answer or (
                f"（任务未完成：{run_result.status}）" if run_result.status != "succeeded" else ""
            )
            session_mgr.add_message(session_id, "assistant", answer)
            return TaskResponse(
                answer=answer,
                iterations=run_result.iterations,
                tool_calls=list(run_result.tool_calls or []),
                session_id=session_id,
            )

        result = (
            await agent.run_with_tools(
                req.task,
                attachment_context=attachment_context,
                attachment_blocks=attachment_blocks,
            )
            if agent.use_native_tools
            else await agent.run(
                req.task,
                attachment_context=attachment_context,
                attachment_blocks=attachment_blocks,
            )
        )
        session_mgr.add_message(session_id, "assistant", result.answer)
        _record_trace(session_id, agent)
        # SessionEnd hook: summarize in the background (never blocks the reply).
        asyncio.create_task(_schedule_session_summary(session_id, agent))

        return TaskResponse(
            answer=result.answer,
            iterations=result.iterations,
            tool_calls=result.tool_calls,
            session_id=session_id,
        )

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
                        f"SELECT id, query, response, success, created_at, project, tags FROM episodes {where} ORDER BY id DESC LIMIT ?",
                        (*params, max(1, min(int(limit), 100))),
                    ).fetchall()
                from types import SimpleNamespace
                rows = [
                    SimpleNamespace(
                        id=r["id"], query=r["query"], response=r["response"], project=r["project"], tags=r["tags"].split(",") if r["tags"] else [],
                        success=bool(r["success"]), timestamp=r["created_at"], score=0.0,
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
    async def delete_explicit_memory(memory_id: str, request: Request):
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="memory write requires a local client")
        store = _get_explicit_memory_store()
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

    @app.get("/suggestions")
    async def get_suggestions(limit: int = 6):
        """Return proactive next-best-action suggestions derived from memory."""
        engine: SuggestionEngine = _api_state.get("suggestion_engine")
        if engine is None:
            return {"suggestions": []}
        sugs = await engine.gather(limit=limit)
        return {"suggestions": [s.to_dict() for s in sugs]}

    @app.get("/history", response_model=list[SessionItem])
    async def list_sessions(limit: int = 200):
        session_mgr: SessionManager = _api_state["session_mgr"]
        sessions = session_mgr.list_sessions(limit=limit)
        return [
            SessionItem(
                id=s.id,
                title=s.title,
                message_count=s.message_count,
                created_at=s.created_at,
                updated_at=s.updated_at,
                project=s.project,
                folder=s.folder,
            )
            for s in sessions
        ]

    @app.get("/projects")
    async def list_projects():
        session_mgr: SessionManager = _api_state["session_mgr"]
        return {"projects": session_mgr.list_projects()}

    @app.get("/sessions/{session_id}/runs")
    async def get_session_runs(session_id: str, limit: int = 50):
        """Canonical run projection for replaying tools/approvals/phases."""
        from entelechy.core.session_replay import project_session_runs

        store = _get_or_create_run_store()
        return project_session_runs(store, session_id, limit=limit)

    @app.get("/sessions/{session_id}", response_model=list[MessageItem])
    async def get_session_messages(session_id: str, limit: int = 100):
        session_mgr: SessionManager = _api_state["session_mgr"]
        msgs = session_mgr.get_messages(session_id, limit=limit)
        if not msgs:
            raise HTTPException(status_code=404, detail="Session not found or empty")
        items = [MessageItem(role=m.role, content=m.content, timestamp=m.timestamp) for m in msgs]
        # C5: attach persisted deliverable cards to the matching final answer.
        try:
            store = _get_or_create_run_store()
            runs = store.list_runs(session_id=session_id, status="succeeded", limit=50)
            by_answer: dict[str, list[dict[str, Any]]] = {}
            for run in runs:
                res = run.get("result")
                if isinstance(res, str):
                    try:
                        res = json.loads(res)
                    except Exception:  # noqa: BLE001
                        res = {}
                if not isinstance(res, dict):
                    continue
                dels = res.get("deliverables")
                if not isinstance(dels, list) or not dels:
                    continue
                key = str(res.get("answer") or "").strip()[:120]
                if key:
                    by_answer[key] = dels
            if by_answer:
                for item in reversed(items):
                    if item.role != "assistant":
                        continue
                    key = item.content.strip()[:120]
                    if key in by_answer:
                        item.deliverables = by_answer[key]
                        break
        except Exception:  # noqa: BLE001
            logger.debug("session deliverables lookup skipped", exc_info=True)
        return items

    @app.delete("/sessions/{session_id}")
    async def delete_session(session_id: str):
        session_mgr: SessionManager = _api_state["session_mgr"]
        deleted = bool(session_mgr.delete_session(session_id))
        # Also clean up any legacy SessionPersistence artifact for this id.
        try:
            from entelechy.core.session_persistence import SessionPersistence

            if SessionPersistence().delete_session(session_id):
                deleted = True
        except Exception:
            pass
        return {"deleted": deleted, "session_id": session_id}

    @app.get("/config", response_model=ConfigResponse)
    async def get_config():
        cfg: AgentConfig = _api_state["config"]
        return ConfigResponse(
            llm={
                "provider": cfg.llm.provider,
                "model": cfg.llm.model,
                "base_url": cfg.llm.base_url,
                "temperature": cfg.llm.temperature,
                "max_tokens": cfg.llm.max_tokens,
            },
            memory={
                "db_path": cfg.memory.db_path,
                "working_window": cfg.memory.working_window,
                "recall_top_k": cfg.memory.recall_top_k,
            },
            evolution={
                "skill_dir": cfg.evolution.skill_dir,
                "complexity_threshold": cfg.evolution.complexity_threshold,
            },
            tools={
                "default_timeout": cfg.tools.default_timeout,
                "code_execute_timeout": cfg.tools.code_execute_timeout,
            },
        )

    @app.get("/config/models")
    async def list_models():
        """Return available providers and their models for the client dropdown."""
        from entelechy import secrets_store

        out = []
        for provider, preset in PROVIDER_PRESETS.items():
            out.append(
                {
                    "provider": provider,
                    "label": preset.get("name") or preset.get("label") or provider,
                    "emoji": preset.get("emoji", ""),
                    "models": preset.get("models", []),
                    "default_model": preset.get("default_model"),
                    "base_url": preset.get("base_url"),
                    "env_key": preset.get("env_key"),
                    "has_key": bool(
                        secrets_store.get_secret(provider)
                        or (preset.get("env_key") and os.getenv(preset["env_key"]))
                    ),
                }
            )
        return {"providers": out}

    @app.get("/cost/estimate")
    async def cost_estimate_endpoint(task: str = "", task_type: str = ""):
        """C12: deterministic token/cost estimate for a task before running it."""
        from entelechy.core.cost_estimate import estimate_run

        cfg: AgentConfig = _api_state["config"]
        llm = cfg.llm
        return estimate_run(
            task,
            task_type=task_type or None,
            max_iterations=cfg.max_react_iterations,
            max_tool_calls=cfg.max_tool_calls,
            cost_per_1k_input=float(getattr(llm, "cost_per_1k_input", 0.0) or 0.0),
            cost_per_1k_output=float(getattr(llm, "cost_per_1k_output", 0.0) or 0.0),
        )

    @app.get("/config/router")
    async def router_status():
        """Return multi-model routing status (enabled, profiles, task routing).

        Usage data is per-session (lives on the agent), so this endpoint only
        reports configuration-level state; per-model cost/health is available
        through the agent trace logs.
        """
        cfg: AgentConfig = _api_state["config"]
        routing = cfg.routing
        return {
            "enabled": routing.enabled,
            "profiles": [
                {
                    "name": p.name,
                    "provider": p.provider,
                    "model": p.model,
                    "priority": p.priority,
                    "task_types": p.task_types,
                    "reasoning_model": p.reasoning_model,
                    "supports_vision": p.supports_vision,
                }
                for p in routing.profiles
            ],
            "routing": routing.routing,
            "prefer_cheap_for": routing.prefer_cheap_for,
            "primary": {
                "provider": cfg.llm.provider,
                "model": cfg.llm.model,
            },
        }

    def _persist_config(cfg: AgentConfig) -> None:
        """Write the runtime config back to disk, never including the API key.

        Keys live in the OS keychain (see ``entelechy.secrets_store``); writing
        them into a JSON file would undo that protection and would also make
        the file useless to sync or inspect.
        """
        data = cfg.model_dump(mode="json")
        if isinstance(data.get("llm"), dict):
            data["llm"]["api_key"] = None
        path = get_config_dir() / "config.json"
        path.parent.mkdir(parents=True, exist_ok=True)
        tmp = path.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False), encoding="utf-8")
        os.chmod(tmp, 0o600)
        tmp.replace(path)
        os.chmod(path, 0o600)

    async def _reset_agent_pool() -> None:
        """Drop cached agents so the next request picks up the new credentials."""
        async with _api_state["agents_lock"]:
            pool = _api_state.get("agents", {})
            for agent in list(pool.values()):
                try:
                    await agent.close()
                except Exception:  # pragma: no cover - defensive
                    pass
            pool.clear()

    def _key_source(cfg: AgentConfig) -> str:
        """Where the currently-effective key came from, for the settings UI."""
        from entelechy import secrets_store

        preset = PROVIDER_PRESETS.get(cfg.llm.provider, {})
        env_key = preset.get("env_key")
        if env_key and os.getenv(env_key):
            return "env"
        if os.getenv("ENTELECHY_API_KEY"):
            return "env"
        if secrets_store.get_secret(cfg.llm.provider):
            return "keychain"
        return "none"

    # ---- 托管试用（无需用户自备 API Key） -------------------------------
    #
    # 客户端只保存代理签发的短期设备令牌；上游 Key、配额与限流都在代理侧。
    # 这样"安装即用"不再依赖用户先去某个平台注册并充值。

    def _device_id() -> str:
        """稳定的本机匿名标识，用于配额归属；不含任何硬件指纹。"""
        path = get_config_dir() / "device_id"
        try:
            value = path.read_text(encoding="utf-8").strip()
            if value:
                return value
        except OSError:
            pass

        value = uuid.uuid4().hex
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(value + "\n", encoding="utf-8")
            os.chmod(path, 0o600)
        except OSError as exc:
            logger.warning("could not persist device_id: %s", exc)
        return value

    def _proxy_base_url() -> str:
        return (
            os.getenv("ENTELECHY_PROXY_URL")
            or PROVIDER_PRESETS["entelechy"]["base_url"]
        ).rstrip("/")

    @app.post("/llm/proxy/activate")
    async def activate_proxy():
        """登记设备 → 领取试用额度 → 切到托管 Provider。"""
        from entelechy import secrets_store

        base = _proxy_base_url()
        if not base:
            return JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "active": False,
                    "error": "托管服务未配置，请使用自带 API Key，或部署 entelechy.proxy 并设置 ENTELECHY_PROXY_URL",
                    "code": "proxy_not_configured",
                },
            )
        device = _device_id()
        payload = {
            "device_id": device,
            "app_version": ENTELECHY_VERSION,
            "platform": f"{platform.system()}-{platform.machine()}",
        }

        try:
            async with httpx.AsyncClient(timeout=15.0) as client:
                response = await client.post(f"{base}/devices/register", json=payload)
        except httpx.HTTPError as exc:
            logger.warning("proxy activation failed: %s", exc)
            return JSONResponse(
                status_code=503,
                content={
                    "ok": False,
                    "active": False,
                    "error": "托管服务暂不可用，请改用自带 Key",
                    "code": "proxy_unavailable",
                },
            )

        try:
            data = response.json()
        except ValueError:
            data = {}

        if response.status_code >= 400 or not data.get("token"):
            message = "托管服务暂不可用，请改用自带 Key"
            error = data.get("error") if isinstance(data, dict) else None
            if isinstance(error, dict) and error.get("message"):
                message = str(error["message"])
            return JSONResponse(
                status_code=response.status_code if response.status_code >= 400 else 502,
                content={
                    "ok": False,
                    "active": False,
                    "error": message,
                    "code": (error or {}).get("code", "proxy_error") if isinstance(error, dict) else "proxy_error",
                    "quota": data.get("quota"),
                },
            )

        token = str(data["token"])
        cfg: AgentConfig = _api_state["config"]
        cfg.llm.provider = "entelechy"
        cfg.llm.model = "entelechy-auto"
        cfg.llm.base_url = base
        secrets_store.set_secret("entelechy", token)
        cfg.llm.api_key = token

        try:
            _persist_config(cfg)
            persisted = True
        except OSError as exc:
            logger.warning("could not persist config.json: %s", exc)
            persisted = False

        await _reset_agent_pool()

        return {
            "ok": True,
            "active": True,
            "provider": cfg.llm.provider,
            "model": cfg.llm.model,
            "base_url": cfg.llm.base_url,
            "expires_at": data.get("expires_at"),
            "quota": data.get("quota"),
            "persisted": persisted,
        }

    @app.get("/llm/proxy/quota")
    async def proxy_quota():
        """查询托管试用剩余额度；未启用时返回 active=false。"""
        from entelechy import secrets_store

        cfg: AgentConfig = _api_state["config"]
        if not _proxy_base_url():
            return {"active": False, "quota": None, "error": "托管服务未配置"}
        token = (
            cfg.llm.api_key
            if cfg.llm.provider == "entelechy"
            else secrets_store.get_secret("entelechy")
        )
        if not token:
            return {"active": False, "quota": None}

        base = _proxy_base_url()
        try:
            async with httpx.AsyncClient(timeout=10.0) as client:
                response = await client.get(
                    f"{base}/quota",
                    headers={"Authorization": f"Bearer {token}"},
                )
        except httpx.HTTPError:
            return {
                "active": cfg.llm.provider == "entelechy",
                "quota": None,
                "error": "托管服务暂不可用",
            }

        if response.status_code == 401:
            return {
                "active": False,
                "quota": None,
                "error": "设备令牌已失效，请重新启用试用",
            }
        if response.status_code >= 400:
            return {
                "active": cfg.llm.provider == "entelechy",
                "quota": None,
                "error": f"查询额度失败（HTTP {response.status_code}）",
            }

        try:
            data = response.json()
        except ValueError:
            return {"active": True, "quota": None, "error": "额度响应无法解析"}

        return {
            "active": cfg.llm.provider == "entelechy",
            "quota": data.get("quota"),
        }

    @app.post("/llm/proxy/deactivate")
    async def deactivate_proxy():
        """停用托管试用，回到 OpenAI Provider 让用户自填 Key。"""
        from entelechy import secrets_store

        cfg: AgentConfig = _api_state["config"]
        removed = secrets_store.delete_secret("entelechy")

        if cfg.llm.provider == "entelechy":
            preset = PROVIDER_PRESETS["openai"]
            cfg.llm.provider = "openai"
            cfg.llm.model = preset["default_model"]
            cfg.llm.base_url = preset["base_url"]
            cfg.llm.api_key = None
            try:
                _persist_config(cfg)
            except OSError as exc:
                logger.warning("could not persist config.json: %s", exc)
            await _reset_agent_pool()

        return {"ok": True, "active": False, "removed": removed}

    @app.get("/config/llm")
    async def get_llm_config():
        """Current LLM settings. The key itself is never returned — only a mask."""
        from entelechy import secrets_store

        cfg: AgentConfig = _api_state["config"]
        return {
            "provider": cfg.llm.provider,
            "model": cfg.llm.model,
            "base_url": cfg.llm.base_url,
            "temperature": cfg.llm.temperature,
            "max_tokens": cfg.llm.max_tokens,
            "timeout": cfg.llm.timeout,
            "has_api_key": bool(cfg.llm.api_key),
            "masked_key": secrets_store.mask(cfg.llm.api_key),
            "key_source": _key_source(cfg),
            "keychain_backend": secrets_store.backend_name(),
        }

    @app.post("/config/llm")
    async def set_llm(payload: dict):
        """Update provider/model/params and (optionally) store an API key.

        The key goes to the OS keychain, everything else to ``config.json``.
        Cached agents are dropped so the change takes effect immediately.
        """
        from entelechy import secrets_store

        cfg: AgentConfig = _api_state["config"]
        provider = payload.get("provider") or cfg.llm.provider
        preset = PROVIDER_PRESETS.get(provider, {})

        switching_provider = provider != cfg.llm.provider
        cfg.llm.provider = provider

        if model := payload.get("model"):
            cfg.llm.model = model
        elif switching_provider and preset.get("default_model"):
            cfg.llm.model = preset["default_model"]

        # base_url: explicit value wins, otherwise re-derive from the preset
        # whenever the provider actually changed.
        if "base_url" in payload and payload["base_url"]:
            cfg.llm.base_url = payload["base_url"]
        elif switching_provider and preset.get("base_url"):
            cfg.llm.base_url = preset["base_url"]

        for field in ("temperature", "max_tokens", "timeout"):
            if payload.get(field) is not None:
                try:
                    setattr(cfg.llm, field, type(getattr(cfg.llm, field))(payload[field]))
                except (TypeError, ValueError):
                    pass

        stored_with = None
        api_key = (payload.get("api_key") or "").strip()
        if api_key:
            stored_with = secrets_store.set_secret(provider, api_key)
            cfg.llm.api_key = api_key
        else:
            # Provider switch: re-resolve the credential for the new provider.
            secrets_store.invalidate_cache(provider)
            env_key = preset.get("env_key")
            cfg.llm.api_key = (
                (env_key and os.getenv(env_key))
                or os.getenv("ENTELECHY_API_KEY")
                or secrets_store.get_secret(provider)
            )

        try:
            _persist_config(cfg)
            persisted = True
        except OSError as exc:
            logger.warning("could not persist config.json: %s", exc)
            persisted = False

        await _reset_agent_pool()

        return {
            "provider": cfg.llm.provider,
            "model": cfg.llm.model,
            "base_url": cfg.llm.base_url,
            "temperature": cfg.llm.temperature,
            "max_tokens": cfg.llm.max_tokens,
            "has_api_key": bool(cfg.llm.api_key),
            "masked_key": secrets_store.mask(cfg.llm.api_key),
            "key_source": _key_source(cfg),
            "stored_with": stored_with,
            "persisted": persisted,
        }

    @app.delete("/config/llm/key")
    async def delete_llm_key(provider: str | None = None):
        """Forget a stored API key."""
        from entelechy import secrets_store

        cfg: AgentConfig = _api_state["config"]
        target = provider or cfg.llm.provider
        removed = secrets_store.delete_secret(target)
        if target == cfg.llm.provider:
            preset = PROVIDER_PRESETS.get(target, {})
            env_key = preset.get("env_key")
            cfg.llm.api_key = (env_key and os.getenv(env_key)) or os.getenv(
                "ENTELECHY_API_KEY"
            ) or None
            await _reset_agent_pool()
        return {"removed": removed, "provider": target, "has_api_key": bool(cfg.llm.api_key)}

    @app.post("/config/llm/test")
    async def test_llm(payload: dict | None = None):
        """Send a 1-token probe to verify credentials actually work.

        Validating on save is what separates a usable settings page from one
        that silently accepts a typo and fails later inside a chat stream.
        """
        from entelechy import secrets_store
        from entelechy.models.llm_adapter import Message, create_adapter

        cfg: AgentConfig = _api_state["config"]
        payload = payload or {}

        probe = cfg.model_copy(deep=True)
        provider = payload.get("provider") or cfg.llm.provider
        preset = PROVIDER_PRESETS.get(provider, {})
        probe.llm.provider = provider
        probe.llm.model = payload.get("model") or (
            cfg.llm.model if provider == cfg.llm.provider else preset.get("default_model", cfg.llm.model)
        )
        probe.llm.base_url = payload.get("base_url") or (
            cfg.llm.base_url if provider == cfg.llm.provider else preset.get("base_url")
        )
        probe.llm.api_key = (payload.get("api_key") or "").strip() or (
            secrets_store.get_secret(provider)
            or (preset.get("env_key") and os.getenv(preset["env_key"]))
            or os.getenv("ENTELECHY_API_KEY")
        )
        probe.llm.timeout = min(float(cfg.llm.timeout or 30.0), 30.0)

        if not probe.llm.api_key and provider != "local":
            return {"ok": False, "error": "缺少 API Key", "provider": provider}

        started = datetime.now()
        adapter = None
        try:
            adapter = create_adapter(probe)
            reply = await adapter.chat(
                [Message(role="user", content="ping")],
                max_tokens=16,
                temperature=0.0,
            )
            text = getattr(reply, "content", "") or ""
            return {
                "ok": True,
                "provider": provider,
                "model": probe.llm.model,
                "latency_ms": int((datetime.now() - started).total_seconds() * 1000),
                "sample": text.strip()[:120],
            }
        except Exception as exc:
            return {
                "ok": False,
                "provider": provider,
                "model": probe.llm.model,
                "error": f"{type(exc).__name__}: {exc}"[:400],
            }
        finally:
            if adapter is not None:
                close = getattr(adapter, "close", None)
                if close:
                    try:
                        result = close()
                        if hasattr(result, "__await__"):
                            await result
                    except Exception:  # pragma: no cover - defensive
                        pass

    @app.get("/version")
    async def get_version():
        """Return the running app/API version for the client's update checker."""
        return {"app": "entelechy", "version": ENTELECHY_VERSION, "api": ENTELECHY_VERSION}

    # ---- P0-3: background daemon + durable queue ----
    @app.get("/daemon/status")
    async def get_daemon_status():
        return await asyncio.to_thread(daemon_status)

    @app.post("/daemon/install")
    async def enable_daemon():
        return await asyncio.to_thread(install_daemon)

    @app.post("/daemon/uninstall")
    async def disable_daemon():
        # Defer the launchctl bootout so this response can reach the UI first.
        return await asyncio.to_thread(uninstall_daemon, defer=True)

    @app.get("/tasks/queue/stats")
    async def task_queue_stats():
        manager = _api_state.get("background_tasks")
        if manager is None:
            return {"total": 0, "running": 0, "queued": 0, "failed": 0, "active": 0}
        return await asyncio.to_thread(manager.queue_stats)

    @app.get("/fs/tree")
    async def fs_tree(path: str = "", depth: int = 3):
        """List a directory tree for the project/file browser (desktop client).

        Paths are jailed to workspaces explicitly authorized by the local
        desktop. Symlinks are not traversed. Blocking filesystem calls run in a
        worker thread with a timeout so a macOS TCC prompt cannot freeze the API.
        """
        depth = max(1, min(depth, 6))

        def collect():
            root = resolve_workspace_path(path, default_root=True)
            if not root.exists() or not root.is_dir():
                raise HTTPException(status_code=400, detail="workspace is not a directory")

            def walk(d: Path, cur: int):
                if cur <= 0:
                    return []
                try:
                    names = sorted(
                        os.listdir(d),
                        key=lambda n: (not os.path.isdir(os.path.join(d, n)), n.lower()),
                    )
                except (PermissionError, OSError):
                    return []
                items = []
                for name in names:
                    if name in _IGNORE_DIRS:
                        continue
                    p = d / name
                    try:
                        if p.is_symlink() or _is_sensitive_local_path(p.resolve()):
                            continue
                        is_dir = p.is_dir()
                    except OSError:
                        continue
                    item = {
                        "name": name,
                        "path": str(p),
                        "type": "dir" if is_dir else "file",
                        "size": None if is_dir else (p.stat().st_size if os.path.exists(p) else None),
                    }
                    if is_dir:
                        item["children"] = walk(p, cur - 1) if cur > 1 else []
                    items.append(item)
                    if len(items) >= 300:
                        break
                return items

            tree = [
                {
                    "name": root.name or str(root),
                    "path": str(root),
                    "type": "dir",
                    "children": walk(root, depth),
                }
            ]
            return {"root": str(root), "tree": tree}

        return await _run_fs_blocking(collect)

    @app.get("/fs/read")
    async def fs_read(path: str, limit: int = 200000):
        """Read a text file for the diff/editor view."""
        limit = max(1, min(limit, 1_000_000))

        def read_file():
            p = resolve_workspace_path(path)
            if not p.is_file():
                raise HTTPException(status_code=400, detail="not a regular file")
            try:
                data = p.read_text(encoding="utf-8", errors="replace")
            except (UnicodeDecodeError, OSError) as exc:
                raise HTTPException(status_code=400, detail=f"cannot read file: {exc}")
            return {
                "path": str(p),
                "content": data[:limit],
                "truncated": len(data) > limit,
                "size": p.stat().st_size,
                "language": _guess_lang(p.name),
            }

        return await _run_fs_blocking(read_file)

    @app.post("/fs/write")
    async def fs_write(payload: dict):
        """Write text content to a file (create parent dirs as needed)."""
        path = payload.get("path")
        content = payload.get("content", "")
        if not path:
            raise HTTPException(status_code=400, detail="path required")
        if len(content.encode("utf-8")) > _MAX_FS_WRITE_BYTES:
            raise HTTPException(status_code=413, detail="write exceeds 5 MiB limit")

        def write_file():
            p = resolve_workspace_path(path)
            try:
                p.parent.mkdir(parents=True, exist_ok=True)
                p.write_text(content, encoding="utf-8")
            except (PermissionError, OSError) as exc:
                raise HTTPException(status_code=400, detail=f"cannot write file: {exc}")
            return {"path": str(p), "bytes": p.stat().st_size}

        return await _run_fs_blocking(write_file)

    @app.post("/fs/mkdir")
    async def fs_mkdir(payload: dict):
        """Create a directory (recursively)."""
        path = payload.get("path")
        if not path:
            raise HTTPException(status_code=400, detail="path required")

        def make_dir():
            p = resolve_workspace_path(path)
            try:
                p.mkdir(parents=True, exist_ok=True)
            except (PermissionError, OSError) as exc:
                raise HTTPException(status_code=400, detail=f"cannot create dir: {exc}")
            return {"path": str(p), "created": p.is_dir()}

        return await _run_fs_blocking(make_dir)

    @app.post("/fs/rename")
    async def fs_rename(payload: dict):
        """Rename / move a file or directory."""
        src = payload.get("src")
        dst = payload.get("dst")
        if not src or not dst:
            raise HTTPException(status_code=400, detail="src and dst required")

        def rename_path():
            src_path = resolve_workspace_path(src)
            dst_path = resolve_workspace_path(dst)
            if src_path in workspace_roots:
                raise HTTPException(status_code=403, detail="cannot rename a workspace root")
            try:
                src_path.rename(dst_path)
            except (PermissionError, OSError) as exc:
                raise HTTPException(status_code=400, detail=f"cannot rename: {exc}")
            return {"ok": True, "src": src, "dst": dst}

        return await _run_fs_blocking(rename_path)

    @app.delete("/fs/delete")
    async def fs_delete(path: str):
        """Delete a file (or an empty directory)."""
        if not path:
            raise HTTPException(status_code=400, detail="path required")

        def delete_path():
            p = resolve_workspace_path(path)
            if p in workspace_roots:
                raise HTTPException(status_code=403, detail="cannot delete a workspace root")
            try:
                if p.is_dir():
                    p.rmdir()  # only empty dirs
                else:
                    p.unlink()
            except (PermissionError, OSError) as exc:
                raise HTTPException(status_code=400, detail=f"cannot delete: {exc}")
            return {"ok": True, "path": str(p)}

        return await _run_fs_blocking(delete_path)

    @app.get("/fs/roots")
    async def fs_roots():
        """List authorized project roots without exposing unrelated paths."""
        return {"roots": sorted(str(root) for root in workspace_roots)}

    @app.post("/fs/roots/authorize")
    async def fs_authorize_root(payload: dict, request: Request):
        """Authorize a project folder; only the local desktop may do this."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="workspace authorization is local-only")
        raw_path = payload.get("path")
        if not raw_path:
            raise HTTPException(status_code=400, detail="path required")

        def authorize():
            try:
                root = Path(raw_path).expanduser().resolve()
            except (OSError, RuntimeError, ValueError) as exc:
                raise HTTPException(status_code=400, detail=f"invalid path: {exc}") from exc
            if not root.is_dir():
                raise HTTPException(status_code=400, detail="workspace is not a directory")
            if _is_sensitive_local_path(root):
                raise HTTPException(status_code=403, detail="sensitive path cannot be authorized")
            workspace_roots.add(root)
            return {"ok": True, "root": str(root)}

        return await _run_fs_blocking(authorize)

    terminal_processes: dict[str, asyncio.subprocess.Process] = {}
    terminal_cancelled: set[str] = set()

    @app.post("/terminal/exec")
    async def terminal_exec(payload: dict, request: Request):
        """Run one bounded, non-interactive shell command inside an authorized workspace.

        Deliberately not a PTY: no stdin, output is capped, secrets are stripped
        from the environment, commands are checked against the hard-harness
        dangerous-command policy, every attempt is audited, and the whole
        process group can be killed on timeout or explicit cancel.
        """
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="terminal is local-only")
        command = str(payload.get("command") or "").strip()
        if not command:
            raise HTTPException(status_code=400, detail="command required")
        if len(command) > _MAX_TERMINAL_COMMAND_CHARS:
            raise HTTPException(status_code=413, detail="command too long")
        cwd_path = resolve_workspace_path(str(payload.get("cwd") or ""), default_root=True)
        if not cwd_path.is_dir():
            raise HTTPException(status_code=400, detail="cwd is not a directory")
        client_host = request.client.host if request.client else ""
        exec_id = str(payload.get("exec_id") or uuid.uuid4()).strip()[:64]
        if not exec_id or exec_id in terminal_processes:
            exec_id = str(uuid.uuid4())
        policy_reason = _terminal_policy_reason(command)
        if policy_reason:
            _append_terminal_audit({
                "type": "denied", "exec_id": exec_id, "command": command,
                "cwd": str(cwd_path), "reason": policy_reason, "client": client_host,
            })
            raise HTTPException(status_code=403, detail=policy_reason)
        if len(terminal_processes) >= _MAX_TERMINAL_CONCURRENT:
            _append_terminal_audit({
                "type": "denied", "exec_id": exec_id, "command": command,
                "cwd": str(cwd_path), "reason": "too many concurrent commands", "client": client_host,
            })
            raise HTTPException(status_code=429, detail="too many concurrent terminal commands")
        try:
            timeout = int(payload.get("timeout") or _TERMINAL_DEFAULT_TIMEOUT)
        except (TypeError, ValueError):
            timeout = _TERMINAL_DEFAULT_TIMEOUT
        timeout = max(1, min(timeout, _TERMINAL_MAX_TIMEOUT))

        started = time.monotonic()
        try:
            proc = await asyncio.create_subprocess_shell(
                command,
                cwd=str(cwd_path),
                env=_terminal_env(),
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.PIPE,
                start_new_session=True,
            )
        except OSError as exc:
            raise HTTPException(status_code=500, detail=f"cannot start command: {exc}") from exc

        terminal_processes[exec_id] = proc
        terminal_cancelled.discard(exec_id)
        timed_out = False
        cancelled = False
        try:
            try:
                stdout_b, stderr_b = await asyncio.wait_for(proc.communicate(), timeout=timeout)
            except asyncio.TimeoutError:
                timed_out = True
                _kill_process_group(proc)
                stdout_b, stderr_b = await _communicate_after_kill(proc)
            cancelled = exec_id in terminal_cancelled
        except asyncio.CancelledError:
            terminal_cancelled.add(exec_id)
            _kill_process_group(proc)
            raise
        finally:
            terminal_processes.pop(exec_id, None)
            terminal_cancelled.discard(exec_id)

        stdout = stdout_b.decode("utf-8", errors="replace")
        stderr = stderr_b.decode("utf-8", errors="replace")
        truncated = False
        if len(stdout) > _MAX_TERMINAL_OUTPUT_BYTES:
            stdout = stdout[:_MAX_TERMINAL_OUTPUT_BYTES]
            truncated = True
        if len(stderr) > _MAX_TERMINAL_OUTPUT_BYTES:
            stderr = stderr[:_MAX_TERMINAL_OUTPUT_BYTES]
            truncated = True
        exit_code = -1 if timed_out else proc.returncode
        duration_ms = int((time.monotonic() - started) * 1000)
        ok = not timed_out and not cancelled and exit_code == 0
        _append_terminal_audit({
            "type": "exec", "exec_id": exec_id, "command": command, "cwd": str(cwd_path),
            "exit_code": exit_code, "ok": ok, "timed_out": timed_out, "cancelled": cancelled,
            "truncated": truncated, "duration_ms": duration_ms, "client": client_host,
        })
        return {
            "ok": ok,
            "exec_id": exec_id,
            "command": command,
            "cwd": str(cwd_path),
            "exit_code": exit_code,
            "stdout": stdout,
            "stderr": stderr,
            "duration_ms": duration_ms,
            "timed_out": timed_out,
            "cancelled": cancelled,
            "truncated": truncated,
        }

    @app.post("/terminal/cancel/{exec_id}")
    async def terminal_cancel(exec_id: str, request: Request):
        """Cancel a running terminal command (kills its process group)."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="terminal is local-only")
        proc = terminal_processes.get(exec_id)
        if proc is None:
            return {"ok": False, "cancelled": False, "detail": "no running command"}
        terminal_cancelled.add(exec_id)
        _kill_process_group(proc)
        return {"ok": True, "cancelled": True, "exec_id": exec_id}

    @app.get("/terminal/audit")
    async def terminal_audit(request: Request, limit: int = 50):
        """Return the most recent terminal audit records (local-only)."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="terminal is local-only")
        path = _terminal_audit_path()
        if not path.is_file():
            return {"count": 0, "entries": []}
        lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        limit = max(1, min(int(limit), 500))
        entries = []
        for line in lines[-limit:]:
            try:
                entries.append(json.loads(line))
            except json.JSONDecodeError:
                continue
        return {"count": len(entries), "entries": entries}

    pty_sessions: dict[str, dict] = {}

    async def _pump_pty(session_id: str) -> None:
        """Drain the PTY master fd into a bounded buffer until the shell exits."""
        sess = pty_sessions.get(session_id)
        if not sess:
            return
        fd = sess["fd"]
        proc = sess["proc"]
        buf: bytearray = sess["buffer"]
        try:
            while True:
                try:
                    chunk = os.read(fd, 8192)
                except BlockingIOError:
                    chunk = b""
                except OSError:
                    break
                if chunk:
                    buf.extend(chunk)
                    sess["total"] += len(chunk)
                    overflow = len(buf) - _MAX_PTY_BUFFER_BYTES
                    if overflow > 0:
                        del buf[:overflow]
                        sess["dropped"] += overflow
                    continue
                if proc.returncode is not None:
                    break
                await asyncio.sleep(0.03)
            sess["exited"] = True
            sess["exit_code"] = proc.returncode
            _append_terminal_audit({
                "type": "pty_close",
                "session_id": session_id,
                "cwd": sess["cwd"],
                "shell": sess["shell"],
                "exit_code": proc.returncode,
                "duration_ms": int((time.monotonic() - sess["started"]) * 1000),
                "bytes_in": sess["bytes_in"],
                "client": sess["client"],
            })
        finally:
            try:
                os.close(fd)
            except OSError:
                pass

    @app.post("/terminal/session")
    async def terminal_session_create(payload: dict, request: Request):
        """Open an interactive PTY shell inside an authorized workspace (local-only)."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="terminal is local-only")
        try:
            import pty
        except ImportError as exc:
            raise HTTPException(status_code=501, detail="PTY is not supported on this platform") from exc
        alive = sum(1 for session in pty_sessions.values() if not session["exited"])
        if alive >= _MAX_PTY_SESSIONS:
            raise HTTPException(status_code=429, detail="too many active terminal sessions")
        cwd_path = resolve_workspace_path(str((payload or {}).get("cwd") or ""), default_root=True)
        if not cwd_path.is_dir():
            raise HTTPException(status_code=400, detail="cwd is not a directory")
        default_shell = os.environ.get("SHELL") or "/bin/zsh"
        shell = default_shell if Path(default_shell).is_file() else "/bin/sh"
        master_fd, slave_fd = pty.openpty()
        try:
            proc = await asyncio.create_subprocess_exec(
                shell,
                "-i",
                cwd=str(cwd_path),
                env={**_terminal_env(), "TERM": "xterm-256color"},
                stdin=slave_fd,
                stdout=slave_fd,
                stderr=slave_fd,
                start_new_session=True,
            )
        except OSError as exc:
            os.close(master_fd)
            os.close(slave_fd)
            raise HTTPException(status_code=500, detail=f"cannot start shell: {exc}") from exc
        os.close(slave_fd)
        os.set_blocking(master_fd, False)
        client_host = request.client.host if request.client else ""
        session_id = str(uuid.uuid4())
        pty_sessions[session_id] = {
            "proc": proc,
            "fd": master_fd,
            "cwd": str(cwd_path),
            "shell": shell,
            "buffer": bytearray(),
            "total": 0,
            "dropped": 0,
            "exited": False,
            "exit_code": None,
            "started": time.monotonic(),
            "bytes_in": 0,
            "client": client_host,
        }
        _append_terminal_audit({
            "type": "pty_open",
            "session_id": session_id,
            "cwd": str(cwd_path),
            "shell": shell,
            "client": client_host,
        })
        exited = [sid for sid, s in pty_sessions.items() if s["exited"]]
        for stale in exited[:-4]:
            pty_sessions.pop(stale, None)
        asyncio.create_task(_pump_pty(session_id))
        return {
            "session_id": session_id,
            "cwd": str(cwd_path),
            "shell": shell,
            "exited": False,
            "exit_code": None,
        }

    @app.get("/terminal/session/{session_id}")
    async def terminal_session_poll(session_id: str, request: Request, after: int = 0):
        """Return output produced after byte offset ``after`` (local-only)."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="terminal is local-only")
        sess = pty_sessions.get(session_id)
        if not sess:
            raise HTTPException(status_code=404, detail="terminal session not found")
        start = max(0, int(after) - sess["dropped"])
        chunk = bytes(sess["buffer"][start:]).decode("utf-8", errors="replace")
        return {
            "session_id": session_id,
            "alive": not sess["exited"],
            "exited": sess["exited"],
            "exit_code": sess["exit_code"],
            "offset": sess["total"],
            "chunk": chunk,
        }

    @app.post("/terminal/session/{session_id}/input")
    async def terminal_session_input(session_id: str, payload: dict, request: Request):
        """Write raw keystrokes/commands into the interactive PTY (local-only)."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="terminal is local-only")
        sess = pty_sessions.get(session_id)
        if not sess or sess["exited"]:
            raise HTTPException(status_code=404, detail="terminal session not active")
        data = str((payload or {}).get("data") or "")
        if not data:
            return {"ok": True}
        if len(data) > 4096:
            raise HTTPException(status_code=413, detail="input too large")
        try:
            os.write(sess["fd"], data.encode("utf-8"))
        except OSError as exc:
            raise HTTPException(status_code=409, detail=f"terminal session closed: {exc}") from exc
        sess["bytes_in"] += len(data)
        return {"ok": True}

    @app.delete("/terminal/session/{session_id}")
    async def terminal_session_close(session_id: str, request: Request):
        """Close an interactive PTY session and kill its process group (local-only)."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="terminal is local-only")
        sess = pty_sessions.get(session_id)
        if not sess:
            return {"ok": False, "detail": "terminal session not found"}
        proc = sess["proc"]
        if proc.returncode is None:
            _kill_process_group(proc)
            try:
                await asyncio.wait_for(proc.wait(), timeout=2)
            except asyncio.TimeoutError:
                pass
        sess["exited"] = True
        sess["exit_code"] = proc.returncode
        return {"ok": True, "session_id": session_id}

    @app.post("/config/save")
    async def config_save():
        """Persist the in-memory runtime config back to disk (config.json)."""
        cfg: AgentConfig = _api_state["config"]
        try:
            config_path = get_config_dir() / "config.json"
            config_path.parent.mkdir(parents=True, exist_ok=True)
            config_path.write_text(
                json.dumps(cfg.model_dump(mode="json"), ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
        except (PermissionError, OSError) as exc:
            raise HTTPException(status_code=500, detail=f"cannot save config: {exc}")
        return {"saved": True, "path": str(config_path)}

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
            items.append({
                **approval,
                "arguments": inv.get("arguments") or {},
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

    @app.get("/runs/{run_id}/inspector")
    async def run_inspector_endpoint(
        run_id: str,
        include_messages: bool = True,
        max_result_chars: int = 400,
        include_schema: bool = False,
    ):
        """P1-7: trace inspector — per-turn prompt / tools / duration / schema view."""
        from entelechy.core.trace_inspector import build_run_inspector

        store = _require_run_store()
        if store.get_run(run_id) is None:
            raise HTTPException(status_code=404, detail=f"Run not found: {run_id}")
        tools_schema = None
        if include_schema:
            cached = _api_state.get("_schema_snapshot")
            if cached is None:
                try:
                    from entelechy.tools import register_builtin_tools
                    from entelechy.tools.registry import ToolRegistry

                    cfg = _api_state.get("config") or AgentConfig.load_default()
                    registry = ToolRegistry(cfg.tools)
                    register_builtin_tools(registry)
                    cached = registry.to_openai_functions()
                except Exception:  # noqa: BLE001
                    cached = []
                _api_state["_schema_snapshot"] = cached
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
        cfg = _api_state.get("config") or AgentConfig.load_default()
        skill_dir = str(body.get("skill_dir") or cfg.evolution.skill_dir)
        return curate_skills(
            skill_dir,
            archive_unused_days=int(body.get("archive_unused_days") or 30),
            min_success_rate=body.get("min_success_rate"),
            dry_run=bool(body.get("dry_run", False)),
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

    @app.get("/checkpoint")
    async def list_checkpoints():
        """List all available agent state checkpoints."""
        from entelechy.core.checkpoint import CheckpointManager
        import tempfile
        checkpoint_dir = tempfile.gettempdir() + "/entelechy_checkpoints"
        mgr = CheckpointManager(checkpoint_dir=checkpoint_dir)
        return [cp.to_dict() for cp in mgr.list()]

    @app.post("/checkpoint/save")
    async def save_checkpoint(session_id: str = "", label: str | None = None):
        """Save current agent state as a checkpoint."""
        from entelechy.core.checkpoint import CheckpointManager
        import tempfile
        checkpoint_dir = tempfile.gettempdir() + "/entelechy_checkpoints"

        async with _api_state["agents_lock"]:
            agent = _get_agent_for_session(session_id) if session_id else None

        if agent is None:
            agents: dict = _api_state["agents"]
            if not agents:
                return {"error": "No active agent sessions to checkpoint"}
            session_id = next(iter(agents))
            agent = agents[session_id]

        mgr = CheckpointManager(checkpoint_dir=checkpoint_dir)
        checkpoint_id = await mgr.save(agent, session_id=session_id, label=label)
        return {"checkpoint_id": checkpoint_id, "session_id": session_id}

    @app.post("/checkpoint/restore")
    async def restore_checkpoint(req: CheckpointRestoreRequest):
        """Restore a persisted agent checkpoint into its interactive session."""
        from entelechy.core.checkpoint import CheckpointManager
        import tempfile

        if Path(req.checkpoint_id).name != req.checkpoint_id:
            raise HTTPException(status_code=400, detail="Invalid checkpoint id")
        mgr = CheckpointManager(checkpoint_dir=tempfile.gettempdir() + "/entelechy_checkpoints")
        info = mgr.get_info(req.checkpoint_id)
        if info is None:
            raise HTTPException(status_code=404, detail="Checkpoint not found")
        session_id = req.session_id or str(info.get("session_id") or "")
        if not session_id:
            raise HTTPException(status_code=400, detail="Checkpoint has no session")

        async with _api_state["agents_lock"]:
            agent = _get_agent_for_session(session_id)
        if not await mgr.restore(agent, req.checkpoint_id):
            raise HTTPException(status_code=400, detail="Checkpoint restore failed")
        return {"ok": True, "checkpoint_id": req.checkpoint_id, "session_id": session_id}

    @app.get("/trace")
    async def get_last_trace():
        """Get the trace from the most recent agent execution."""
        agents: dict = _api_state["agents"]
        if not agents:
            return {"error": "No active sessions"}
        # Get trace from the most recently used agent
        agent = next(reversed(agents.values()))
        return agent.tracer.to_dict()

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
        return {"mode": mode, "status": "updated", "updated_sessions": len(pool)}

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
        targets = [pool[req.session_id]] if req.session_id and req.session_id in pool else list(pool.values())
        for agent in targets:
            agent.permissions.add_rule(PermissionRule(
                ActionType.TOOL_CALL, req.tool, allowed=True,
                requires_confirmation=False, description=f"用户批准（{req.scope}）", one_shot=req.scope == "once",
            ))
        return {"ok": True, "tool": req.tool, "scope": req.scope, "updated_sessions": len(targets)}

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
        res = await mp.install(slug, source=source)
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
    # P1-4: Browser automation (Playwright-backed, optional)
    # ------------------------------------------------------------------
    @app.get("/browser/status")
    async def browser_status():
        eng = get_browser_engine()
        st = eng.status()
        return {
            "available": st.available,
            "browser_installed": st.browser_installed,
            "running": st.running,
            "message": st.message,
        }

    @app.get("/browser/policy")
    async def browser_policy_get():
        from entelechy.security.browser_policy import get_browser_policy

        return get_browser_policy(include_meta=True)

    @app.post("/browser/policy")
    async def browser_policy_save(payload: dict):
        from entelechy.security.browser_policy import save_browser_policy

        return save_browser_policy(payload)

    @app.post("/browser/open")
    async def browser_open(payload: dict):
        from entelechy.security.browser_policy import check_browser_url

        eng = get_browser_engine()
        if not eng.is_available():
            raise HTTPException(status_code=503, detail=eng.status().message)
        url = (payload or {}).get("url")
        if not url:
            raise HTTPException(status_code=400, detail="missing 'url'")
        denial = check_browser_url(str(url))
        if denial:
            raise HTTPException(status_code=403, detail=denial)
        try:
            snap = await eng.open(url)
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"浏览器操作失败：{type(exc).__name__}: {exc}"
            ) from exc
        return {
            "ok": snap.ok,
            "title": snap.title,
            "url": snap.url,
            "text": snap.text,
            "links": snap.links,
            "screenshot": snap.screenshot,
            "error": snap.error,
        }

    @app.post("/browser/act")
    async def browser_act(payload: dict):
        from entelechy.security.browser_policy import browser_permission_blocked

        eng = get_browser_engine()
        if not eng.status().running:
            raise HTTPException(status_code=400, detail="浏览器尚未打开，请先用 /browser/open 打开网页。")
        action = (payload or {}).get("action", "")
        denial = browser_permission_blocked(str(action))
        if denial:
            raise HTTPException(status_code=403, detail=denial)
        target = (payload or {}).get("target", "")
        value = (payload or {}).get("value", "")
        try:
            snap = await eng.act(action, target=target, value=value)
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"浏览器操作失败：{type(exc).__name__}: {exc}"
            ) from exc
        return {
            "ok": snap.ok,
            "title": snap.title,
            "url": snap.url,
            "text": snap.text,
            "links": snap.links,
            "screenshot": snap.screenshot,
            "error": snap.error,
        }

    @app.get("/browser/tabs")
    async def browser_tabs():
        eng = get_browser_engine()
        return {"ok": True, "tabs": await eng.tabs()}

    @app.post("/browser/tab")
    async def browser_tab(payload: dict):
        eng = get_browser_engine()
        action = (payload or {}).get("action", "")
        tab_id = (payload or {}).get("tab_id", "")
        url = (payload or {}).get("url", "")
        if action == "new":
            if url and url != "about:blank":
                from entelechy.security.browser_policy import check_browser_url

                denial = check_browser_url(str(url))
                if denial:
                    raise HTTPException(status_code=403, detail=denial)
            return {"ok": True, **await eng.new_tab(url or "about:blank")}
        if action == "close":
            return await eng.close_tab(tab_id)
        if action == "switch":
            return await eng.switch_tab(tab_id)
        raise HTTPException(status_code=400, detail=f"unknown tab action: {action}")

    @app.get("/browser/proxy")
    async def browser_proxy(url: str = ""):
        """Proxy a page for iframe embedding: strips X-Frame-Options / CSP and
        injects a <base> tag so relative resources resolve to the origin. This
        lets the sidebar render real pages that normally refuse framing
        (e.g. baidu.com) — the same approach a real embedded browser uses."""
        if not url:
            raise HTTPException(status_code=400, detail="missing 'url'")
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        from entelechy.security.browser_policy import check_browser_url

        denial = check_browser_url(url)
        if denial:
            raise HTTPException(status_code=403, detail=denial)
        import httpx

        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=25.0) as c:
                r = await c.get(
                    url,
                    headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/124.0 Safari/537.36"
                        )
                    },
                )
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"代理抓取失败：{e}")

        html = r.text
        base_tag = f'<base href="{url}">'
        if re.search(r"<head[^>]*>", html, re.I):
            html = re.sub(r"(<head[^>]*>)", r"\1" + base_tag, html, count=1, flags=re.I)
        else:
            html = base_tag + html
        ctype = r.headers.get("content-type", "text/html; charset=utf-8")
        return HTMLResponse(html, headers={"Content-Type": ctype})

    @app.post("/browser/close")
    async def browser_close():
        eng = get_browser_engine()
        await eng.close()
        return {"ok": True, "message": "浏览器已关闭。"}

    @app.post("/browser/install")
    async def browser_install():
        # NOTE: do NOT gate on is_available() here. The entire purpose of
        # install_browser() is to bootstrap Playwright + Chromium from scratch
        # when neither is present. Gating on availability would make the
        # one-click install a dead end (503 before it can ever run).
        eng = get_browser_engine()
        res = await eng.install_browser()
        return res

    # ------------------------------------------------------------------
    # Managed Python environment (data-science stack for code_execute / terminal)
    # ------------------------------------------------------------------
    @app.get("/python/status")
    async def python_status():
        from entelechy.core.python_env import science_status

        return await asyncio.to_thread(science_status)

    @app.post("/python/install-science")
    async def python_install_science(request: Request):
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="python environment install is local-only")
        from entelechy.core.python_env import install_science_env

        return await install_science_env()

    # ------------------------------------------------------------------
    # Voice input — speech-to-text (P2-3)
    # ------------------------------------------------------------------
    @app.get("/voice/status")
    async def voice_status():
        st = get_stt().status()
        return {
            "available": st.available,
            "backend": st.backend,
            "message": st.message,
        }

    @app.post("/voice/transcribe")
    async def voice_transcribe_endpoint(
        file: UploadFile = File(...),
        language: str = "",
    ):
        stt = get_stt()
        if not stt.status().available:
            raise HTTPException(status_code=503, detail=stt.status().message)
        data = await file.read()
        if not data:
            raise HTTPException(status_code=400, detail="空音频数据。")
        fmt = (file.filename or "").rsplit(".", 1)[-1].lower() or "wav"
        t = await stt.transcribe(data, fmt=fmt, language=language or None)
        if not t.ok:
            raise HTTPException(status_code=422, detail=t.error or "转写失败。")
        return {
            "text": t.text,
            "language": t.language,
            "backend": t.backend,
            "duration": t.duration,
        }

    @app.post("/voice/install")
    async def voice_install():
        stt = get_stt()
        if stt.status().available:
            return {"ok": True, "message": "语音引擎已可用，无需安装。"}
        return await stt.install()

    # ------------------------------------------------------------------
    # Media generation — text-to-video + text-to-3D (P2-4)
    # ------------------------------------------------------------------
    @app.get("/media/status")
    async def media_status():
        return get_media_gen().status()

    @app.post("/media/video")
    async def media_video(req: dict):
        prompt = (req.get("prompt") or "").strip()
        if not prompt:
            return JSONResponse({"ok": False, "message": "prompt 不能为空"}, status_code=400)
        res = await get_media_gen().generate_video(
            prompt=prompt,
            images=req.get("images") or None,
            duration=float(req.get("duration", 5.0)),
            fps=int(req.get("fps", 24)),
            style=req.get("style", "kenburns"),
            provider=req.get("provider", "auto"),
        )
        if not res["ok"]:
            return JSONResponse(res, status_code=503)
        return res

    @app.post("/media/3d")
    async def media_3d(req: dict):
        prompt = (req.get("prompt") or "").strip()
        if not prompt:
            return JSONResponse({"ok": False, "message": "prompt 不能为空"}, status_code=400)
        res = await get_media_gen().generate_3d(
            prompt=prompt, fmt=req.get("format", "glb")
        )
        if not res["ok"]:
            return JSONResponse(res, status_code=503)
        return res

    # ------------------------------------------------------------------
    # Remote access bridge — pair / LAN QR / cloud relay / push inbox (P2-2)
    # ------------------------------------------------------------------
    def _remote() -> RemoteGateway:
        return get_remote_gateway()

    @app.get("/remote/status")
    async def remote_status():
        return _remote().status()

    @app.post("/remote/pair")
    async def remote_pair():
        return _remote().pair()

    @app.post("/remote/set_mode")
    async def remote_set_mode(payload: dict):
        mode = payload.get("mode", "off")
        relay_url = payload.get("relay_url")
        token = payload.get("token")
        res = _remote().set_mode(mode, relay_url, token)
        if not res.get("ok"):
            return JSONResponse(res, status_code=res.get("status", 400))
        return res

    @app.get("/remote/qr")
    async def remote_qr():
        return _remote().qr()

    @app.post("/remote/push")
    async def remote_push(payload: dict):
        task = payload.get("task", "")
        token = payload.get("token")
        from_device = payload.get("from_device", "phone")
        res = _remote().push(task, token, from_device)
        if not res.get("ok"):
            return JSONResponse(res, status_code=res.get("status", 400))
        return res

    @app.get("/remote/pull")
    async def remote_pull(token: str = "", clear: bool = False):
        res = _remote().pull(token or None, bool(clear))
        if not res.get("ok"):
            return JSONResponse(res, status_code=res.get("status", 401))
        return res

    @app.post("/remote/execute")
    async def remote_execute(payload: dict, request: Request):
        """Claim and execute one authenticated remote task, returning its result."""
        token = request.headers.get("X-Device-Token") or (payload or {}).get("token")
        item_id = (payload or {}).get("id") or (payload or {}).get("task_id")
        if not _remote().authenticate(token):
            return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
        if not item_id:
            raise HTTPException(status_code=400, detail="missing 'id'")
        claimed = _remote().claim(str(item_id), token)
        if not claimed.get("ok"):
            return JSONResponse(claimed, status_code=claimed.get("status", 409))
        item = claimed["item"]
        session_id = str((payload or {}).get("session_id") or f"remote-{item['id']}")
        try:
            async with _api_state["agents_lock"]:
                agent = _get_agent_for_session(session_id)
            result = await agent.run(item["task"])
            answer = str(getattr(result, "answer", result))
            _record_trace(session_id, agent)
            completed = _remote().complete(str(item_id), token, result=answer)
            return {"ok": True, "task_id": item_id, "session_id": session_id, "answer": answer, "item": completed.get("item")}
        except Exception as exc:  # noqa: BLE001
            _remote().complete(str(item_id), token, error=str(exc))
            return JSONResponse({"ok": False, "task_id": item_id, "error": str(exc)}, status_code=500)

    # ------------------------------------------------------------------
    # Message gateway — WeChat / Feishu / WeCom / DingTalk push (替代远程访问)
    # ------------------------------------------------------------------
    def _gateway():
        from entelechy.gateway.manager import get_gateway

        return get_gateway()

    @app.get("/gateway/status")
    async def gateway_status():
        return _gateway().status()

    @app.post("/gateway/configure")
    async def gateway_configure(payload: dict):
        cid = payload.get("channel", "")
        fields = payload.get("fields", {}) or {}
        set_default = bool(payload.get("set_default", False))
        res = await _gateway().configure(cid, fields, set_default)
        if not res.get("ok"):
            return JSONResponse(res, status_code=400)
        return res

    @app.post("/gateway/test")
    async def gateway_test(payload: dict):
        cid = payload.get("channel", "")
        if cid not in CHANNEL_DEFS:
            return JSONResponse({"ok": False, "error": "unknown channel"}, status_code=400)
        return await _gateway().test(cid)

    @app.post("/gateway/send")
    async def gateway_send(payload: dict):
        title = payload.get("title", "Entelechy 通知")
        message = payload.get("message", "")
        cid = payload.get("channel") or ""
        if not message.strip():
            return JSONResponse({"ok": False, "error": "message required"}, status_code=400)
        if cid:
            return await _gateway().send(cid, title, message)
        return await _gateway().send_default(title, message)

    @app.post("/gateway/remove")
    async def gateway_remove(payload: dict):
        cid = payload.get("channel", "")
        return await _gateway().remove(cid)

    @app.post("/gateway/set_default")
    async def gateway_set_default(payload: dict):
        cid = payload.get("channel", "")
        return await _gateway().set_default(cid)

    # ---- iLink (微信官方) 扫码绑定 + 收件箱 ----
    @app.post("/gateway/ilink/qr")
    async def gateway_ilink_qr():
        return await _gateway().start_ilink_qr()

    @app.post("/gateway/ilink/status")
    async def gateway_ilink_status(payload: dict):
        qrcode = payload.get("qrcode", "")
        if not qrcode:
            return JSONResponse({"ok": False, "error": "qrcode required"}, status_code=400)
        return await _gateway().poll_ilink_qr(qrcode)

    @app.get("/gateway/inbox")
    async def gateway_inbox():
        st = _gateway().status()
        return {"ok": True, "items": await _gateway().inbox_list(), "count": st["inbox_count"]}

    @app.post("/gateway/inbox/reply")
    async def gateway_inbox_reply(payload: dict):
        inbox_id = payload.get("id", "")
        text = payload.get("text", "")
        gw = _gateway()
        # 找到该条消息的通道，分发到对应 bot 回复
        item = next((it for it in gw._inbox if it["id"] == inbox_id), None)
        channel = (item or {}).get("channel", "ilink")
        if channel == "ilink":
            res = await gw.send_ilink_reply(inbox_id, text)
        elif channel in ("wecom", "feishu"):
            res = await gw.send_bot_reply(inbox_id, text)
        else:
            return JSONResponse({"ok": False, "error": f"未知通道 {channel}"}, status_code=400)
        if not res.get("ok"):
            return JSONResponse(res, status_code=401 if res.get("session_expired") else 400)
        return res

    @app.post("/gateway/inbox/clear")
    async def gateway_inbox_clear():
        return await _gateway().inbox_clear()

    # ---- 企业微信扫码一键创建机器人（官方 ai/qc 接口）----
    @app.post("/gateway/wecom/scan")
    async def gateway_wecom_scan():
        return await _gateway().start_wecom_scan()

    @app.post("/gateway/wecom/scan_status")
    async def gateway_wecom_scan_status(payload: dict):
        scode = payload.get("scode", "")
        if not scode:
            return JSONResponse({"ok": False, "error": "scode required"}, status_code=400)
        return await _gateway().poll_wecom_scan(scode)

    # ------------------------------------------------------------------
    # Code Agent — isolated worktrees + test-gated implementation + PR/CI (P2-1)
    # ------------------------------------------------------------------
    def _code_agent() -> CodeAgent:
        return _api_state.get("code_agent") or get_code_agent()

    @app.get("/code/sessions")
    async def list_code_sessions():
        """List all code sessions."""
        agent: CodeAgent = _code_agent()
        items = [s.to_dict() for s in agent.list_sessions()]
        return {"count": len(items), "sessions": items}

    @app.post("/code/session")
    async def create_code_session(payload: dict):
        """Create an isolated git worktree for a coding task."""
        repo_path = (payload or {}).get("repo_path")
        task = (payload or {}).get("task")
        if not repo_path or not task:
            raise HTTPException(status_code=400, detail="missing 'repo_path' or 'task'")
        try:
            s = await _code_agent().create_session(
                repo_path=repo_path,
                task=task,
                base_branch=(payload or {}).get("base_branch", "main"),
                name=(payload or {}).get("name"),
                test_command=(payload or {}).get("test_command"),
            )
        except Exception as exc:  # noqa: BLE001
            raise HTTPException(status_code=400, detail=str(exc))
        return s.to_dict()

    @app.get("/code/{session_id}")
    async def get_code_session(session_id: str):
        s = _code_agent().get(session_id)
        if s is None:
            raise HTTPException(status_code=404, detail="session not found")
        return s.to_dict()

    @app.post("/code/{session_id}/run")
    async def run_code_session(session_id: str, payload: dict | None = None):
        try:
            data = payload or {}
            timeout = max(30, min(int(data.get("timeout", 600)), 1800))
            max_fix_attempts = max(0, min(int(data.get("max_fix_attempts", 2)), 5))
            s = await _code_agent().run(
                session_id,
                timeout=timeout,
                max_fix_attempts=max_fix_attempts,
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")
        except (TypeError, ValueError):
            raise HTTPException(status_code=400, detail="timeout/max_fix_attempts must be numeric")
        return s.to_dict()

    @app.post("/code/{session_id}/verify")
    async def verify_code_session(session_id: str):
        try:
            res = await _code_agent().verify(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")
        return res

    @app.post("/code/{session_id}/baseline")
    async def baseline_code_session(session_id: str):
        """Run baseline tests on the base branch in a clean temporary worktree."""
        try:
            return await _code_agent().verify_baseline(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/commit")
    async def commit_code_session(session_id: str, payload: dict | None = None):
        """Optional local-only commit on the session branch (never pushes/opens PR)."""
        try:
            return await _code_agent().commit_local(
                session_id, message=(payload or {}).get("message")
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/accept")
    async def accept_code_session(session_id: str, payload: dict | None = None):
        """Record explicit user acceptance separately from automated verification."""
        try:
            return await _code_agent().accept_session(
                session_id, accepted=bool((payload or {}).get("accepted", True))
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/pr")
    async def pr_code_session(session_id: str, payload: dict | None = None):
        try:
            return await _code_agent().open_pr(
                session_id,
                title=(payload or {}).get("title"),
                body=(payload or {}).get("body"),
            )
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/ci")
    async def ci_code_session(session_id: str):
        try:
            return await _code_agent().ci_status(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.get("/code/{session_id}/diff")
    async def code_session_diff(session_id: str):
        """Full git diff of the session's worktree vs base (for the workbench)."""
        try:
            return _code_agent().get_diff(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/diff/decision")
    async def code_diff_decision(session_id: str, req: DiffDecisionRequest):
        """Apply a file-level diff decision in the isolated worktree."""
        try:
            return await _code_agent().decide_diff_file(session_id, req.file, req.decision)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")
        except ValueError as exc:
            raise HTTPException(status_code=400, detail=str(exc))

    @app.post("/code/{session_id}/cleanup")
    async def cleanup_code_session(session_id: str):
        try:
            return await _code_agent().cleanup(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.post("/code/{session_id}/reset")
    async def reset_code_session(session_id: str):
        """Discard changes in a code session worktree but keep the session."""
        try:
            return await _code_agent().reset(session_id)
        except KeyError:
            raise HTTPException(status_code=404, detail="session not found")

    @app.get("/code/eval/tasks")
    async def code_eval_tasks():
        """Return the fixed G07/G08 coding-loop task catalog (W13b)."""
        from entelechy.eval.code_tasks import CODE_TASKS

        return {"count": len(CODE_TASKS), "tasks": [dict(t) for t in CODE_TASKS]}

    @app.post("/code/eval/golden")
    async def code_eval_golden(request: Request):
        """Run deterministic G07/G08 golden evaluation."""
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="code evaluation requires a local client")
        from entelechy.eval.code_tasks import run_code_golden_evaluation

        return await run_code_golden_evaluation()

    @app.get("/trace/otel")
    async def export_trace_otel(endpoint: str | None = None):
        """Export trace in OpenTelemetry format."""
        pool = _agent_pool()
        if not pool:
            return {"error": "No active sessions"}
        agent = next(iter(pool.values()))
        return agent.tracer.export_otel(endpoint)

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
        manager = _api_state["background_tasks"]
        try:
            task = manager.spawn(session_id=session_id, prompt=prompt, title=title, depth=depth,
                                 priority=priority, max_retries=max_retries, depends_on=depends_on)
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

    # ------------------------------------------------------------------
    # Session Persistence API
    # ------------------------------------------------------------------

    @app.get("/sessions")
    async def list_sessions():
        """List all saved sessions."""
        from entelechy.core.session_persistence import SessionPersistence
        persist = SessionPersistence()
        sessions = persist.list_sessions()
        return {
            "sessions": [
                {
                    "id": s.session_id,
                    "updated_at": s.updated_at,
                    "message_count": s.message_count,
                    "model": s.model,
                    "provider": s.provider,
                    "tags": s.tags,
                }
                for s in sessions
            ]
        }

    @app.post("/sessions/{session_id}/save")
    async def save_session(session_id: str):
        """Save current agent state to a session."""
        from entelechy.core.session_persistence import SessionPersistence
        pool = _agent_pool()
        if not pool:
            return {"error": "No active agent"}
        agent = next(iter(pool.values()))
        persist = SessionPersistence()
        messages = SessionPersistence.serialize_messages(agent._conversation_history)
        config_snap = {
            "model": agent.llm.cfg.model,
            "provider": agent.llm.cfg.provider,
        }
        path = persist.save_session(session_id, messages, config_snapshot=config_snap)
        return {"saved": True, "session_id": session_id, "path": path}

    # ------------------------------------------------------------------
    # Embedding Index API
    # ------------------------------------------------------------------

    @app.post("/memory/embeddings/rebuild")
    async def rebuild_embedding_index():
        """Rebuild the embedding index from all episodes."""
        pool = _agent_pool()
        if not pool:
            return {"error": "No active agent"}
        agent = next(iter(pool.values()))
        if agent.memory is None:
            return {"error": "No memory system configured"}
        from entelechy.memory.embedding import create_embedding_provider
        provider = create_embedding_provider(provider="sparse")
        from entelechy.memory.embedding import EmbeddingIndex
        index = EmbeddingIndex(agent.memory.episodic.db_path, provider)
        # Fetch all episodes
        try:
            import sqlite3
            with sqlite3.connect(agent.memory.episodic.db_path) as conn:
                rows = conn.execute("SELECT id, query || '\n' || response FROM episodes").fetchall()
            count = await index.rebuild_index([(r[0], r[1]) for r in rows])
            return {"indexed": count, "dimension": provider.dimension}
        except Exception as exc:
            return {"error": str(exc)}

    # Serve the same production React build to paired LAN browsers.  This mount
    # is deliberately last so every API route above retains precedence.
    web_dist = _find_web_dist()
    if web_dist is not None:
        from fastapi.staticfiles import StaticFiles

        app.mount("/", StaticFiles(directory=str(web_dist), html=True), name="web-client")
    else:
        logger.info("React web build not found; API-only mode")

    return app


def serve(host: str = "127.0.0.1", port: int = 8000) -> None:
    """Launch the FastAPI server with uvicorn."""
    try:
        is_loopback = host == "localhost" or ipaddress.ip_address(host).is_loopback
    except ValueError:
        is_loopback = False
    if not is_loopback and not get_remote_gateway().is_paired():
        raise RuntimeError(
            "Refusing non-loopback bind without a paired device token. "
            "Pair locally first or mount ENTELECHY_DEVICE_TOKEN_FILE."
        )
    try:
        import uvicorn
    except ImportError as exc:
        raise RuntimeError(
            "Uvicorn not installed. Run: pip install -r requirements-api.txt"
        ) from exc

    os.environ["ENTELECHY_BIND_HOST"] = host
    app = create_app()
    uvicorn.run(app, host=host, port=port, log_level="info")
