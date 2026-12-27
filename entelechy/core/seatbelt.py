"""macOS Seatbelt (sandbox-exec) restricted execution helpers (W07).

The profile denies by default, allows process execution, read-only system
paths and workspace/tmp reads, restricts writes to workspace/tmp, and denies
outbound network unless explicitly allowed.  When Seatbelt is unavailable the
caller must either run a safe restricted subprocess (with a visible degraded
status) or fail closed for high-risk commands.
"""
from __future__ import annotations

import os
import platform
import shutil
import tempfile
from dataclasses import asdict, dataclass
from functools import lru_cache
from pathlib import Path

_HIGH_RISK_BASE = {
    "python", "python3", "node", "bash", "sh", "zsh", "curl", "wget", "ssh", "scp",
    "docker", "rm", "mv", "cp", "chmod", "chown", "npm", "npx", "pip", "pip3",
    "make", "cmake", "tar", "zip", "unzip", "git",
}


@dataclass(frozen=True)
class SeatbeltStatus:
    available: bool
    backend: str
    degraded: bool
    reason: str
    network_default: str = "deny"

    def to_dict(self) -> dict[str, object]:
        return asdict(self)


@lru_cache(maxsize=8)
def _probe_seatbelt_cached(binary: str) -> tuple[bool, str]:
    return _probe_seatbelt_binary(binary)


def _probe_seatbelt_binary(binary: str) -> tuple[bool, str]:
    """Apply the real profile and verify an out-of-workspace write is denied."""
    import subprocess

    probe_root = Path(tempfile.mkdtemp(prefix="entelechy-seatbelt-probe-"))
    workspace = probe_root / "ws"
    workspace.mkdir(parents=True, exist_ok=True)
    outside = Path(tempfile.gettempdir()).resolve().parent / f".entelechy-probe-{os.getpid()}-{id(probe_root)}"
    try:
        profile = build_seatbelt_profile(workspace)
        script = (
            'printf ok > "$1/inside.txt" && '
            'if printf bad > "$2" 2>/dev/null; then exit 9; fi; exit 0'
        )
        proc = subprocess.run(
            [binary, "-p", profile, "/bin/sh", "-c", script, "probe", str(workspace), str(outside)],
            capture_output=True, text=True, timeout=5, check=False,
        )
        if proc.returncode == 0 and (workspace / "inside.txt").is_file():
            return True, ""
        detail = (proc.stderr or proc.stdout or f"exit {proc.returncode}").strip()
        if proc.returncode == 9:
            detail = "out-of-workspace write was not blocked"
        return False, detail[:300]
    except Exception as exc:  # noqa: BLE001
        return False, f"Seatbelt probe failed: {type(exc).__name__}: {exc}"
    finally:
        try:
            if outside.exists():
                outside.unlink()
        except OSError:
            pass
        shutil.rmtree(probe_root, ignore_errors=True)


def get_seatbelt_status(force_unavailable: bool | None = None) -> SeatbeltStatus:
    """Report whether macOS Seatbelt isolation is usable (actual apply probe)."""
    if force_unavailable or os.environ.get("ENTELECHY_FORCE_SANDBOX_UNAVAILABLE") == "1":
        return SeatbeltStatus(False, "restricted_subprocess", True, "forced sandbox unavailability")
    if platform.system() != "Darwin":
        return SeatbeltStatus(False, "restricted_subprocess", True, "macOS Seatbelt is only available on macOS")
    binary = shutil.which("sandbox-exec")
    if not binary:
        return SeatbeltStatus(False, "restricted_subprocess", True, "sandbox-exec not found")
    ok, reason = _probe_seatbelt_cached(binary)
    if not ok:
        return SeatbeltStatus(
            False, "restricted_subprocess", True,
            f"sandbox-exec cannot apply confinement profile: {reason}",
        )
    return SeatbeltStatus(True, "seatbelt", False, "")


def _quote_path(path: Path) -> str:
    text = str(path).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def build_seatbelt_profile(
    workspace: str | Path,
    *,
    allow_network: bool = False,
    temp_dir: str | Path | None = None,
    extra_read_paths: list[str] | tuple[str, ...] = (),
) -> str:
    """Build an SBPL profile: workspace-only writes, deny network by default.

    P0-3 read tightening: credential-bearing locations (``~/.ssh``, ``~/.aws``,
    keychains, shell histories, ``~/.entelechy`` credentials, ...) are denied
    for reading even though normal system/library reads stay allowed so the
    Python interpreter and its packages can load.
    """
    ws = Path(workspace).expanduser().resolve()
    tmp = Path(temp_dir or tempfile.gettempdir()).expanduser().resolve()
    writable = sorted({ws, tmp, Path("/private/tmp"), Path("/tmp")})
    write_parts = " ".join(f"(subpath {_quote_path(p)})" for p in writable)
    write_parts += ' (literal "/dev/null") (literal "/dev/tty")'
    home = Path.home()
    sensitive_dirs = [
        home / ".ssh", home / ".aws", home / ".gnupg", home / ".kube", home / ".docker",
        home / ".config", home / ".entelechy", home / ".hermes", home / ".codex",
        home / "Library" / "Keychains", home / "Library" / "Application Support",
    ]
    sensitive_files = [
        home / ".netrc", home / ".git-credentials", home / ".zsh_history",
        home / ".bash_history", home / ".npmrc", home / ".pypirc",
    ]
    read_deny_parts = " ".join(
        [f"(subpath {_quote_path(p)})" for p in sensitive_dirs]
        + [f"(literal {_quote_path(p)})" for p in sensitive_files]
    )
    rules = [
        "(version 1)",
        "(allow default)",
        f"(deny file-read* {read_deny_parts})",
        # The analysis interpreter + font cache live under ~/.entelechy; allow
        # reading them (credentials/config elsewhere stay denied).
        f"(allow file-read* (subpath {_quote_path(home / '.entelechy' / 'science-venv')}) "
        f"(subpath {_quote_path(home / '.entelechy' / 'mplconfig')}))",
        "(deny file-write*)",
        f"(allow file-write* {write_parts})",
    ]
    extra_reads = [
        Path(p).expanduser().resolve()
        for p in extra_read_paths
        if str(p or "").strip()
    ]
    if extra_reads:
        allow_reads = " ".join(f"(subpath {_quote_path(p)})" for p in extra_reads)
        rules.append(f"(allow file-read* {allow_reads})")
    if not allow_network:
        rules.append("(deny network*)")
    return "\n".join(rules)


def wrap_with_seatbelt(
    command: str,
    workspace: str | Path,
    *,
    allow_network: bool = False,
    status: SeatbeltStatus | None = None,
    extra_read_paths: list[str] | tuple[str, ...] = (),
) -> list[str] | None:
    """Return argv running ``command`` under sandbox-exec, or None if degraded."""
    status = status or get_seatbelt_status()
    if not status.available:
        return None
    binary = shutil.which("sandbox-exec") or "sandbox-exec"
    profile = build_seatbelt_profile(
        workspace, allow_network=allow_network, extra_read_paths=extra_read_paths
    )
    return [binary, "-p", profile, "/bin/zsh", "-c", command]


def is_high_risk_command(command: str) -> bool:
    """Commands that must not run without real isolation."""
    from entelechy.tools.shell import assess_risk

    risk = assess_risk(command)
    if risk.get("level") in {"blocked", "risky"}:
        return True
    stripped = (command or "").strip()
    if not stripped:
        return False
    first = stripped.split()[0].split("/")[-1].lower()
    if first in _HIGH_RISK_BASE:
        return True
    lowered = stripped.lower()
    return any(token in lowered for token in (" > ", " >> ", " | ", "curl", "wget", "sudo", "rm -"))
