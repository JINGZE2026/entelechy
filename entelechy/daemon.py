"""Background daemon management for the local Entelechy backend.

On macOS the backend is installed as a per-user LaunchAgent so tasks keep
running after the desktop window closes. The plist points at the frozen
``entelechy-backend`` executable inside the app bundle; if the app is updated in
place, the same path starts the new binary on the next boot/restart.

Only macOS is implemented for now. Windows Service support can reuse the same
status/install contract later.
"""

from __future__ import annotations

import json
import os
import platform
import plistlib
import socket
import subprocess
import sys
import urllib.request
from pathlib import Path
from typing import Any, Optional

LABEL = "ai.entelechy.backend"
DEFAULT_PORT = 18755
PROJECT_ROOT = Path(__file__).resolve().parent.parent


def plist_path() -> Path:
    return Path.home() / "Library" / "LaunchAgents" / f"{LABEL}.plist"


def log_dir() -> Path:
    return Path.home() / "Library" / "Logs" / "Entelechy"


def is_daemon_process() -> bool:
    return os.environ.get("ENTELECHY_DAEMON") == "1"


def _port() -> int:
    try:
        return int(os.environ.get("ENTELECHY_PORT", DEFAULT_PORT))
    except ValueError:
        return DEFAULT_PORT


def _program_arguments(port: int) -> list[str]:
    if getattr(sys, "frozen", False):
        return [
            str(Path(sys.executable).resolve()),
            "--port", str(port),
            "--host", "127.0.0.1",
            "--daemon",
        ]
    # Source installs must use the project venv: macOS venv pythons are symlinks,
    # and resolving them to the base interpreter loses site-packages.
    venv_python = PROJECT_ROOT / ".venv" / "bin" / "python"
    python = str(venv_python) if venv_python.exists() else sys.executable
    entry = PROJECT_ROOT / "client" / "packaging" / "backend_entry.py"
    return [
        python,
        str(entry),
        "--port", str(port),
        "--host", "127.0.0.1",
        "--daemon",
    ]


def build_plist(port: int | None = None) -> dict[str, Any]:
    port = port or _port()
    log_dir().mkdir(parents=True, exist_ok=True)
    plist: dict[str, Any] = {
        "Label": LABEL,
        "ProgramArguments": _program_arguments(port),
        "RunAtLoad": True,
        "KeepAlive": True,
        "ProcessType": "Background",
        "ThrottleInterval": 10,
        "LimitLoadToSessionType": "Aqua",
        "StandardOutPath": str(log_dir() / "backend.out.log"),
        "StandardErrorPath": str(log_dir() / "backend.err.log"),
        "EnvironmentVariables": {
            "ENTELECHY_DAEMON": "1",
            "ENTELECHY_HEADLESS": "1",
            "ENTELECHY_PORT": str(port),
        },
    }
    if not getattr(sys, "frozen", False):
        plist["WorkingDirectory"] = str(PROJECT_ROOT)
        plist["EnvironmentVariables"]["PYTHONPATH"] = str(PROJECT_ROOT)
    return plist


def _uid() -> int:
    return os.getuid() if hasattr(os, "getuid") else 0


def _run_launchctl(*args: str, timeout: float = 10) -> subprocess.CompletedProcess:
    return subprocess.run(
        ["launchctl", *args],
        capture_output=True,
        text=True,
        timeout=timeout,
        check=False,
    )


def install(port: int | None = None) -> dict[str, Any]:
    if platform.system() != "Darwin":
        return {"ok": False, "error": "当前仅支持 macOS 后台常驻"}
    port = port or _port()
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    data = plistlib.dumps(build_plist(port), fmt=plistlib.FMT_XML)
    tmp = path.with_suffix(".tmp")
    tmp.write_bytes(data)
    tmp.replace(path)
    path.chmod(0o644)

    uid = _uid()
    # Replace any old job definition so ProgramArguments take effect.
    _run_launchctl("bootout", f"gui/{uid}/{LABEL}")
    proc = _run_launchctl("bootstrap", f"gui/{uid}", str(path))
    if proc.returncode != 0:
        # Older macOS versions still use load -w.
        proc = _run_launchctl("load", "-w", str(path))
    _run_launchctl("enable", f"gui/{uid}/{LABEL}")
    status = daemon_status()
    return {
        "ok": proc.returncode == 0 or status.get("loaded", False),
        "installed": True,
        "loaded": status.get("loaded", False),
        "running": status.get("running", False),
        "active": status.get("active", False),
        "plist": str(path),
        "log_dir": str(log_dir()),
        "note": "若当前窗口正在运行后端，常驻服务将在窗口退出后接管端口",
    }


def uninstall(*, defer: bool = False) -> dict[str, Any]:
    if platform.system() != "Darwin":
        return {"ok": False, "error": "当前仅支持 macOS 后台常驻"}
    path = plist_path()
    if path.exists():
        path.unlink()
    uid = _uid()
    bootout = f"launchctl bootout gui/{uid}/{LABEL}"
    if defer:
        # The HTTP response must reach the UI before the daemon is stopped.
        subprocess.Popen(
            ["/bin/sh", "-c", f"sleep 2; {bootout}"],
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
            start_new_session=True,
        )
    else:
        _run_launchctl("bootout", f"gui/{uid}/{LABEL}")
    return {"ok": True, "installed": False, "restart_required": True}


def _http_version(port: int) -> Optional[str]:
    try:
        with urllib.request.urlopen(
            f"http://127.0.0.1:{port}/version", timeout=1.5
        ) as response:
            if response.status != 200:
                return None
            payload = json.loads(response.read().decode("utf-8"))
            return str(payload.get("version") or "")
    except Exception:
        return None


def _port_alive(port: int) -> bool:
    try:
        with socket.create_connection(("127.0.0.1", port), timeout=0.4):
            return True
    except OSError:
        return False


def daemon_status(port: int | None = None) -> dict[str, Any]:
    port = port or _port()
    path = plist_path()
    installed = path.is_file()
    loaded = False
    if platform.system() == "Darwin" and installed:
        proc = _run_launchctl("print", f"gui/{_uid()}/{LABEL}")
        loaded = proc.returncode == 0
    running = _port_alive(port)
    version = _http_version(port) if running else None
    return {
        "supported": platform.system() == "Darwin",
        "installed": installed,
        "loaded": loaded,
        "running": running,
        "active": is_daemon_process(),
        "version": version,
        "port": port,
        "plist": str(path),
        "log_dir": str(log_dir()),
    }


# ---------------------------------------------------------------------------
# Single-instance lock
# ---------------------------------------------------------------------------
_LOCK_HANDLES: dict[int, Any] = {}


def lock_path(port: int) -> Path:
    from entelechy.config import get_config_dir

    return get_config_dir() / f"backend-{port}.lock"


def acquire_instance_lock(port: int) -> Optional[Any]:
    """Return a held file handle, or None when another backend owns the port."""
    path = lock_path(port)
    path.parent.mkdir(parents=True, exist_ok=True)
    handle = path.open("a+")
    try:
        if os.name == "nt":
            import msvcrt

            msvcrt.locking(handle.fileno(), msvcrt.LK_NBLCK, 1)
        else:
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except (BlockingIOError, OSError):
        handle.close()
        return None

    try:
        handle.seek(0)
        handle.truncate()
        handle.write(f"{os.getpid()}\n")
        handle.flush()
    except OSError:
        pass
    _LOCK_HANDLES[port] = handle
    return handle


def release_instance_lock(port: int) -> None:
    handle = _LOCK_HANDLES.pop(port, None)
    if handle is None:
        return
    try:
        if os.name != "nt":
            import fcntl

            fcntl.flock(handle.fileno(), fcntl.LOCK_UN)
    except OSError:
        pass
    try:
        handle.close()
    except OSError:
        pass


def main(argv: list[str] | None = None) -> int:
    import argparse

    parser = argparse.ArgumentParser(prog="entelechy-daemon")
    parser.add_argument("action", choices=["install", "uninstall", "status"])
    args = parser.parse_args(argv)
    if args.action == "install":
        result = install()
    elif args.action == "uninstall":
        result = uninstall()
    else:
        result = daemon_status()
    print(json.dumps(result, ensure_ascii=False, indent=2))
    return 0 if result.get("ok", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
