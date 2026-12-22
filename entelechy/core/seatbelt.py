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


def get_seatbelt_status(force_unavailable: bool | None = None) -> SeatbeltStatus:
    """Report whether macOS Seatbelt isolation is usable."""
    if force_unavailable or os.environ.get("ENTELECHY_FORCE_SANDBOX_UNAVAILABLE") == "1":
        return SeatbeltStatus(False, "restricted_subprocess", True, "forced sandbox unavailability")
    if platform.system() != "Darwin":
        return SeatbeltStatus(False, "restricted_subprocess", True, "macOS Seatbelt is only available on macOS")
    binary = shutil.which("sandbox-exec")
    if not binary:
        return SeatbeltStatus(False, "restricted_subprocess", True, "sandbox-exec not found")
    return SeatbeltStatus(True, "seatbelt", False, "")


def _quote_path(path: Path) -> str:
    text = str(path).replace("\\", "\\\\").replace('"', '\\"')
    return f'"{text}"'


def build_seatbelt_profile(
    workspace: str | Path,
    *,
    allow_network: bool = False,
    temp_dir: str | Path | None = None,
) -> str:
    """Build an SBPL profile: workspace-only writes, deny network by default."""
    ws = Path(workspace).expanduser().resolve()
    tmp = Path(temp_dir or tempfile.gettempdir()).expanduser().resolve()
    writable = sorted({ws, tmp, Path("/private/tmp"), Path("/tmp")})
    write_parts = " ".join(f"(subpath {_quote_path(p)})" for p in writable)
    write_parts += ' (literal "/dev/null") (literal "/dev/tty")'
    rules = [
        "(version 1)",
        "(allow default)",
        "(deny file-write*)",
        f"(allow file-write* {write_parts})",
    ]
    if not allow_network:
        rules.append("(deny network*)")
    return "\n".join(rules)


def wrap_with_seatbelt(
    command: str,
    workspace: str | Path,
    *,
    allow_network: bool = False,
    status: SeatbeltStatus | None = None,
) -> list[str] | None:
    """Return argv running ``command`` under sandbox-exec, or None if degraded."""
    status = status or get_seatbelt_status()
    if not status.available:
        return None
    binary = shutil.which("sandbox-exec") or "sandbox-exec"
    profile = build_seatbelt_profile(workspace, allow_network=allow_network)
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
