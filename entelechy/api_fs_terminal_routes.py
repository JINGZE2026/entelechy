"""Filesystem, terminal and config-save routes.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

import entelechy.api_server as _api_server

def _is_loopback_client(*args, **kwargs):
    return _api_server._is_loopback_client(*args, **kwargs)

from fastapi import Request

def register_fs_terminal_routes(app: FastAPI, *, resolve_workspace_path, workspace_roots, AgentConfig, HTTPException, Path, _IGNORE_DIRS, _MAX_FS_WRITE_BYTES, _MAX_PTY_BUFFER_BYTES, _MAX_PTY_SESSIONS, _MAX_TERMINAL_COMMAND_CHARS, _MAX_TERMINAL_CONCURRENT, _MAX_TERMINAL_OUTPUT_BYTES, _TERMINAL_DEFAULT_TIMEOUT, _TERMINAL_MAX_TIMEOUT, _api_state, _append_terminal_audit, _communicate_after_kill, _guess_lang, _is_sensitive_local_path, _kill_process_group, _run_fs_blocking, _terminal_audit_path, _terminal_env, _terminal_policy_reason, asyncio, get_config_dir, json, os, time, uuid) -> None:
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
