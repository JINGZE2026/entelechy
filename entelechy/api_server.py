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
from entelechy.artifacts import warm_preview_imports
from entelechy.config import AgentConfig, PROVIDER_PRESETS, get_config_dir, get_data_paths
from entelechy.daemon import daemon_status, install as install_daemon, uninstall as uninstall_daemon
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


def _record_trace(session_id: str, agent: Any) -> dict[str, Any]:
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


async def _schedule_session_summary(session_id: str, agent: Any) -> None:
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
    "/config/save", "/config/budget",
    "/capabilities/config",
    "/capabilities/market",
    "/workspace/trust",
    "/permissions/approve", "/approvals/batch", "/approvals/",
    "/permissions/mode",
    "/daemon/install",
    "/daemon/uninstall",
    "/browser/install",
    "/browser/policy",
    "/python/install-science",
    "/voice/install",
    "/skills/market/install",
    "/skills/market/uninstall",
    "/llm/proxy/activate", "/llm/proxy/deactivate", "/telemetry/",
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
    """P2-8: background tasks now run on the native kernel.

    ``NativeBackgroundAgent`` translates native runner events into the legacy
    JSON-line stream consumed by ``BackgroundTaskManager`` while keeping
    RunStore event sourcing and checkpoint-compatible state.
    """
    from entelechy.core.session_runtime import NativeBackgroundAgent

    return NativeBackgroundAgent(_api_state["config"])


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


def _sync_agent_history(agent: Any, session_id: str, *, mode: str = "chat", limit: int = 20) -> list:
    """Rebuild an agent's in-memory conversation history from persisted turns.

    The DB (legacy + canonical) is the single source of truth, so switching
    between /chat and /task/stream (or resuming after a run finished) never
    leaves the agent with a stale or half-written transcript.
    """
    history = _session_history_messages(session_id, limit=limit)
    agent._conversation_history = history
    agent._last_history_mode = mode
    return history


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


def _enable_auto_confirm(agent: Any) -> None:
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


def _apply_run_tool_profile(policy: Any, selected_profile: str, stored_policy: dict[str, Any]) -> Any:
    """Apply the per-run tool profile + stored budget overrides to a runtime policy.

    Uses VALID_PROFILES (not a hardcoded subset) so newer profiles such as
    ``computer`` and ``experimental`` are honored when a run is created.
    """
    from dataclasses import fields, replace

    from entelechy.core.runner import AgentRuntimePolicy as _ARP
    from entelechy.tools.profiles import VALID_PROFILES

    if selected_profile not in VALID_PROFILES:
        return policy
    allowed = {f.name for f in fields(_ARP)}
    overrides = {k: v for k, v in (stored_policy or {}).items() if k in allowed}
    overrides["tool_profile"] = selected_profile
    try:
        return replace(policy, **overrides)
    except Exception:
        policy.tool_profile = selected_profile
        return policy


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
    policy = _apply_run_tool_profile(policy, selected_profile, stored_policy)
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
    from entelechy.tools.task_packs import apply_runner_v2

    resolved_profile = policy.tool_profile or getattr(tools_cfg, "default_profile", "core") or "core"
    runtime_facts: dict[str, Any] = {"workspace_trusted": bool(trusted)}
    try:
        permission_mode = getattr(getattr(agent, "permissions", None), "mode", None)
        if permission_mode is not None:
            runtime_facts["permission_mode"] = getattr(permission_mode, "value", str(permission_mode))
        from entelechy.core.sandbox_backend import resolve_sandbox_backend

        runtime_facts["sandbox"] = resolve_sandbox_backend(
            workspace=workspace, allow_network=False
        )
    except Exception:  # noqa: BLE001
        logger.debug("runner runtime facts unavailable", exc_info=True)
    context, system_prompt = apply_runner_v2(
        task_text, context, build_runner_system_prompt(workspace=str(workspace), tool_profile=str(resolved_profile), task_text=task_text, runtime_facts=runtime_facts)
    )
    runner_kwargs: dict[str, Any] = {
        "store": store,
        "gateway": gateway,
        "executor": agent.executor,
        "policy": policy,
        "worker_id": f"api-worker-{run_id[-6:]}-{os.getpid()}",
        "system_prompt": system_prompt,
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
        from entelechy.api_telemetry_routes import record_api_crash
        record_api_crash(request.method, request.url.path, exc)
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

    from entelechy.api_artifacts import register_artifact_routes
    from entelechy.api_mcp_oauth_routes import register_mcp_oauth_routes
    from entelechy.api_memory_product_routes import register_memory_product_routes
    from entelechy.api_security import register_security_routes

    register_security_routes(app)
    register_mcp_oauth_routes(app, is_loopback_client=lambda request: _is_loopback_client(request))
    from entelechy.api_telemetry_routes import register_telemetry_routes
    register_telemetry_routes(app, is_loopback_client=lambda request: _is_loopback_client(request))
    register_memory_product_routes(
        app,
        api_state=_api_state,
        is_loopback_client=lambda request: _is_loopback_client(request),
        get_explicit_memory_store=lambda: _get_explicit_memory_store(),
    )
    register_artifact_routes(
        app,
        get_artifact_store=lambda: _get_artifact_store(),
        is_loopback_client=lambda request: _is_loopback_client(request),
    )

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
                "total_cost_usd": summary.total_cost_usd, "cache_hit_tokens": summary.cache_hit_tokens, "cache_miss_tokens": summary.cache_miss_tokens, "cache_hit_rate": summary.cache_hit_rate,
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

    from entelechy.api_memory_evolution_routes import register_memory_evolution_routes

    register_memory_evolution_routes(
        app,
        AgentConfig=AgentConfig,
        Any=Any,
        HTTPException=HTTPException,
        Path=Path,
        SkillMemory=SkillMemory,
        _api_state=_api_state,
        _get_explicit_memory_store=_get_explicit_memory_store,
        _read_candidate=_read_candidate,
        asyncio=asyncio,
        logger=logger,
        os=os,
    )

    @app.get("/suggestions")
    async def get_suggestions(limit: int = 6):
        """Return proactive next-best-action suggestions derived from memory."""
        engine: SuggestionEngine = _api_state.get("suggestion_engine")
        if engine is None:
            return {"suggestions": []}
        sugs = await engine.gather(limit=limit)
        return {"suggestions": [s.to_dict() for s in sugs]}

    from entelechy.api_sessions_history_routes import register_sessions_history_routes

    register_sessions_history_routes(
        app,
        Any=Any,
        HTTPException=HTTPException,
        SessionManager=SessionManager,
        _api_state=_api_state,
        _get_or_create_run_store=_get_or_create_run_store,
        json=json,
        logger=logger,
    )

    from entelechy.api_config_llm_routes import register_config_llm_routes

    register_config_llm_routes(
        app,
        ENTELECHY_VERSION=ENTELECHY_VERSION,
        JSONResponse=JSONResponse,
        PROVIDER_PRESETS=PROVIDER_PRESETS,
        _api_state=_api_state,
        asyncio=asyncio,
        daemon_status=daemon_status,
        datetime=datetime,
        get_config_dir=get_config_dir,
        httpx=httpx,
        install_daemon=install_daemon,
        logger=logger,
        os=os,
        platform=platform,
        uninstall_daemon=uninstall_daemon,
        uuid=uuid,
    )

    from entelechy.api_fs_terminal_routes import register_fs_terminal_routes

    register_fs_terminal_routes(
        app,
        resolve_workspace_path=resolve_workspace_path,
        workspace_roots=workspace_roots,
        AgentConfig=AgentConfig,
        HTTPException=HTTPException,
        Path=Path,
        _IGNORE_DIRS=_IGNORE_DIRS,
        _MAX_FS_WRITE_BYTES=_MAX_FS_WRITE_BYTES,
        _MAX_PTY_BUFFER_BYTES=_MAX_PTY_BUFFER_BYTES,
        _MAX_PTY_SESSIONS=_MAX_PTY_SESSIONS,
        _MAX_TERMINAL_COMMAND_CHARS=_MAX_TERMINAL_COMMAND_CHARS,
        _MAX_TERMINAL_CONCURRENT=_MAX_TERMINAL_CONCURRENT,
        _MAX_TERMINAL_OUTPUT_BYTES=_MAX_TERMINAL_OUTPUT_BYTES,
        _TERMINAL_DEFAULT_TIMEOUT=_TERMINAL_DEFAULT_TIMEOUT,
        _TERMINAL_MAX_TIMEOUT=_TERMINAL_MAX_TIMEOUT,
        _api_state=_api_state,
        _append_terminal_audit=_append_terminal_audit,
        _communicate_after_kill=_communicate_after_kill,
        _guess_lang=_guess_lang,
        _is_sensitive_local_path=_is_sensitive_local_path,
        _kill_process_group=_kill_process_group,
        _run_fs_blocking=_run_fs_blocking,
        _terminal_audit_path=_terminal_audit_path,
        _terminal_env=_terminal_env,
        _terminal_policy_reason=_terminal_policy_reason,
        asyncio=asyncio,
        get_config_dir=get_config_dir,
        json=json,
        os=os,
        time=time,
        uuid=uuid,
    )

    from entelechy.api_capabilities_routes import register_capabilities_routes

    register_capabilities_routes(
        app,
        AgentConfig=AgentConfig,
        HTTPException=HTTPException,
        JSONResponse=JSONResponse,
        PlainTextResponse=PlainTextResponse,
        SessionManager=SessionManager,
        _api_state=_api_state,
        datetime=datetime,
        get_marketplace=get_marketplace,
    )

    from entelechy.api_runs_goals_routes import register_runs_goals_routes

    register_runs_goals_routes(
        app,
        AgentConfig=AgentConfig,
        Any=Any,
        HTTPException=HTTPException,
        _api_state=_api_state,
        _ensure_run_task=_ensure_run_task,
        _get_goal_store=_get_goal_store,
        _get_or_create_run_store=_get_or_create_run_store,
        build_goal_resume_prompt=build_goal_resume_prompt,
        logger=logger,
        os=os,
    )

    from entelechy.api_task_permissions_index_routes import register_task_permissions_index_routes

    register_task_permissions_index_routes(
        app,
        StreamingResponse=StreamingResponse,
        AgentConfig=AgentConfig,
        Any=Any,
        HTTPException=HTTPException,
        Path=Path,
        SkillMarketplace=SkillMarketplace,
        SkillMemory=SkillMemory,
        _agent_pool=_agent_pool,
        _api_state=_api_state,
        _attachment_context_for=_attachment_context_for,
        _ensure_run_task=_ensure_run_task,
        _get_or_create_run_store=_get_or_create_run_store,
        asyncio=asyncio,
        get_marketplace=get_marketplace,
        logger=logger,
        os=os,
    )

    from entelechy.api_browser_media_routes import register_browser_media_routes

    register_browser_media_routes(
        app,
        File=File,
        HTMLResponse=HTMLResponse,
        HTTPException=HTTPException,
        JSONResponse=JSONResponse,
        _api_state=_api_state,
        asyncio=asyncio,
        get_browser_engine=get_browser_engine,
        get_media_gen=get_media_gen,
        get_remote_gateway=get_remote_gateway,
        get_stt=get_stt,
        re=re,
    )


    from entelechy.api_gateway_routes import register_gateway_routes

    register_gateway_routes(
        app,
        CHANNEL_DEFS=CHANNEL_DEFS,
        JSONResponse=JSONResponse,
    )


    from entelechy.api_code_agent_routes import register_code_agent_routes

    register_code_agent_routes(
        app,
        HTTPException=HTTPException,
        _agent_pool=_agent_pool,
        _api_state=_api_state,
        get_code_agent=get_code_agent,
    )


    from entelechy.api_automations_research_routes import register_automations_research_routes

    register_automations_research_routes(
        app,
        StreamingResponse=StreamingResponse,
        AutomationEngine=AutomationEngine,
        HTTPException=HTTPException,
        Path=Path,
        _api_state=_api_state,
        _get_native_runtime=_get_native_runtime,
        _get_or_create_run_store=_get_or_create_run_store,
        _schedule_session_summary=_schedule_session_summary,
        _serialize_automation=_serialize_automation,
        asyncio=asyncio,
        json=json,
        logger=logger,
        os=os,
    )


    from entelechy.api_session_persistence_routes import register_session_persistence_routes

    register_session_persistence_routes(
        app,
        _agent_pool=_agent_pool,
    )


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
