"""Entelechy desktop backend sidecar entry point.

This module is the PyInstaller entry point for the self-contained backend that
ships inside the Entelechy desktop application. The Tauri shell spawns it as a
sidecar process:

    entelechy-backend --port 18755

It must therefore:
  * never require an activated virtualenv or a system Python installation,
  * bind to loopback only (the desktop UI is the only consumer),
  * exit quietly when the parent process goes away.
"""
from __future__ import annotations

import argparse
import multiprocessing
import os
import signal
import sys
import threading
import time


def _resource_root() -> str:
    """Return the directory that holds bundled read-only resources."""
    # PyInstaller one-file extracts to sys._MEIPASS at runtime.
    return getattr(sys, "_MEIPASS", os.path.dirname(os.path.abspath(__file__)))


def _resolve_supervisor_pid(explicit: int | None) -> int | None:
    """Figure out which PID owns this sidecar.

    The desktop shell passes ``--supervisor-pid`` explicitly. When it is absent
    (dev runs, manual smoke tests) fall back to the parent process. Inside a
    PyInstaller one-file bundle the immediate parent is the bootloader, which
    shares our executable path, so the real supervisor is one level further up.
    """
    if explicit and explicit > 1:
        return explicit
    try:
        import psutil  # bundled

        parent = psutil.Process().parent()
        if parent is None:
            return None
        if getattr(sys, "frozen", False):
            try:
                if parent.exe() == sys.executable:
                    grand = parent.parent()
                    return grand.pid if grand else parent.pid
            except Exception:
                pass
        return parent.pid
    except Exception:
        return None


def _start_orphan_watchdog(supervisor_pid: int | None, interval: float = 3.0) -> None:
    """Exit when the supervising process disappears.

    Belt-and-braces companion to the Rust-side cleanup: if the desktop shell is
    SIGKILLed (or crashes hard), it never gets to reap us, and the user would be
    left with a stray backend holding port 18755. This watchdog closes that gap.
    """
    if not supervisor_pid or supervisor_pid <= 1:
        return
    if os.environ.get("ENTELECHY_NO_ORPHAN_WATCHDOG"):
        return

    try:
        import psutil
    except Exception:
        psutil = None  # type: ignore[assignment]

    def _pid_exists(pid: int) -> bool:
        if psutil is not None:
            return psutil.pid_exists(pid)
        if os.name == "nt":
            return True  # no cheap probe; Windows Service owns lifecycle
        try:
            os.kill(pid, 0)
        except ProcessLookupError:
            return False
        except PermissionError:
            return True
        except OSError:
            return False
        return True

    def _loop() -> None:
        while True:
            time.sleep(interval)
            try:
                if not _pid_exists(supervisor_pid):
                    os._exit(0)
            except Exception:
                return

    threading.Thread(target=_loop, name="orphan-watchdog", daemon=True).start()


def _install_signal_handlers() -> None:
    def _bye(_signum, _frame):  # pragma: no cover - process level
        sys.exit(0)

    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            signal.signal(sig, _bye)
        except (ValueError, OSError):
            pass


def main() -> int:
    parser = argparse.ArgumentParser(prog="entelechy-backend")
    parser.add_argument("--port", type=int, default=18755, help="TCP port to bind")
    parser.add_argument("--host", default="127.0.0.1", help="Bind address")
    parser.add_argument(
        "--log-level",
        default=os.environ.get("ENTELECHY_LOG_LEVEL", "info"),
        help="uvicorn log level",
    )
    parser.add_argument(
        "--supervisor-pid",
        type=int,
        default=None,
        help="PID of the owning desktop shell; exit when it disappears",
    )
    parser.add_argument(
        "--daemon",
        action="store_true",
        help="Run as a login-item daemon; ignore the desktop supervisor lifecycle",
    )
    args = parser.parse_args()
    os.environ["ENTELECHY_BIND_HOST"] = args.host
    os.environ["ENTELECHY_PORT"] = str(args.port)
    if args.daemon:
        os.environ["ENTELECHY_DAEMON"] = "1"

    # Bundled resources (builtin SKILL.md files, etc.) live next to the binary.
    os.environ.setdefault("ENTELECHY_RESOURCE_ROOT", _resource_root())
    # Desktop mode: the UI owns the lifecycle, disable interactive prompts.
    os.environ.setdefault("ENTELECHY_HEADLESS", "1")

    # One backend per port. The lock is released automatically on process exit,
    # and a second launchd instance exits instead of fighting for the port.
    from entelechy.daemon import acquire_instance_lock, release_instance_lock

    if acquire_instance_lock(args.port) is None:
        print(f"entelechy-backend: port {args.port} already owned by another instance")
        return 0

    _install_signal_handlers()
    if not args.daemon:
        _start_orphan_watchdog(_resolve_supervisor_pid(args.supervisor_pid))

    import uvicorn

    from entelechy.api_server import create_app

    try:
        uvicorn.run(
            create_app(),
            host=args.host,
            port=args.port,
            log_level=args.log_level,
            access_log=False,
            # one-file bundles cannot re-exec themselves reliably
            reload=False,
            workers=1,
        )
    finally:
        release_instance_lock(args.port)
    return 0


if __name__ == "__main__":
    multiprocessing.freeze_support()
    raise SystemExit(main())
