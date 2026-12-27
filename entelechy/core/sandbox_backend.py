"""P0-3: 统一 OS 级沙箱后端解析（macOS Seatbelt / Linux bubblewrap / 受限子进程）。

所有执行类工具共享同一套后端判定与隔离完整性报告：
- ``seatbelt`` / ``bwrap`` / ``docker`` → integrity = ``full``；
- ``restricted_subprocess`` → integrity = ``partial``（受限环境变量 + 独立进程组，
  非 OS 级文件/网络隔离）；
- ``none`` → integrity = ``none``（仅显式要求时出现）。

网络默认拒绝；``WHITELIST`` 在无法做域名级过滤的后端上按 fail-closed 处理为拒绝。
"""
from __future__ import annotations

import os
import platform
import shutil
from pathlib import Path
from typing import Any


def _bwrap_available(force_unavailable: bool = False) -> bool:
    if force_unavailable or os.environ.get("ENTELECHY_FORCE_SANDBOX_UNAVAILABLE") == "1":
        return False
    if platform.system() != "Linux":
        return False
    return bool(shutil.which("bwrap"))


def resolve_sandbox_backend(
    *,
    workspace: str | Path = ".",
    allow_network: bool = False,
    force_unavailable: bool = False,
) -> dict[str, Any]:
    """Pick the best available OS sandbox backend and report its integrity."""
    from entelechy.core.seatbelt import get_seatbelt_status

    ws = str(Path(workspace).expanduser().resolve())
    network = "allow" if allow_network else "deny"
    status = get_seatbelt_status(force_unavailable=force_unavailable)
    if status.available:
        return {
            "backend": "seatbelt",
            "integrity": "full",
            "degraded": False,
            "available": True,
            "network": network,
            "workspace": ws,
            "writable_roots": [ws, "/tmp", "/private/tmp"],
            "reason": "",
        }
    if _bwrap_available(force_unavailable=force_unavailable):
        return {
            "backend": "bwrap",
            "integrity": "full",
            "degraded": False,
            "available": True,
            "network": network,
            "workspace": ws,
            "writable_roots": [ws, "/tmp"],
            "reason": "",
        }
    return {
        "backend": "restricted_subprocess",
        "integrity": "partial",
        "degraded": True,
        "available": False,
        "network": network,
        "workspace": ws,
        "writable_roots": [ws, "/tmp"],
        "reason": status.reason or "no OS-level sandbox backend available",
    }


def build_bwrap_argv(
    command: str,
    workspace: str | Path = ".",
    *,
    allow_network: bool = False,
    extra_read_paths: list[str] | tuple[str, ...] = (),
) -> list[str]:
    ws = str(Path(workspace).expanduser().resolve())
    argv = [
        "bwrap",
        "--die-with-parent",
        "--ro-bind", "/", "/",
        "--dev", "/dev",
        "--proc", "/proc",
        "--tmpfs", "/tmp",
        "--bind", ws, ws,
        "--chdir", ws,
    ]
    # /tmp is replaced by a tmpfs above, so callers that need read-only access
    # to files under /tmp (e.g. installed plugins in pytest or temp dirs) must
    # have those paths re-bound after the tmpfs mount.
    seen: set[str] = {ws}
    for raw_path in extra_read_paths or ():
        resolved = str(Path(raw_path).expanduser().resolve())
        if resolved in seen:
            continue
        seen.add(resolved)
        argv += ["--ro-bind", resolved, resolved]
    if not allow_network:
        argv.append("--unshare-net")
    argv += ["--", "/bin/sh", "-c", command]
    return argv


def wrap_command(
    command: str,
    workspace: str | Path = ".",
    *,
    allow_network: bool = False,
    force_unavailable: bool = False,
    extra_read_paths: list[str] | tuple[str, ...] = (),
) -> tuple[list[str] | None, dict[str, Any]]:
    """Return ``(argv, isolation_info)``.

    ``argv`` is None when no OS-level backend is available (caller decides
    whether to fail closed for high-risk commands or run a restricted shell).
    """
    info = resolve_sandbox_backend(
        workspace=workspace, allow_network=allow_network, force_unavailable=force_unavailable,
    )
    backend = info["backend"]
    if backend == "seatbelt":
        from entelechy.core.seatbelt import get_seatbelt_status, wrap_with_seatbelt

        argv = wrap_with_seatbelt(
            command, workspace, allow_network=allow_network,
            status=get_seatbelt_status(force_unavailable=force_unavailable),
            extra_read_paths=extra_read_paths,
        )
        return argv, info
    if backend == "bwrap":
        return build_bwrap_argv(
            command, workspace, allow_network=allow_network, extra_read_paths=extra_read_paths,
        ), info
    return None, info
