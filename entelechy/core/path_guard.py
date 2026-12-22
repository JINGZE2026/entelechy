"""Canonical path boundary checks shared by HardHarness/Executor (W07)."""
from __future__ import annotations

import tempfile
from dataclasses import dataclass
from pathlib import Path

SENSITIVE_SUBSTRINGS = (
    "/.ssh",
    "/.aws",
    "/.gnupg",
    "/.kube",
    "/.docker/config.json",
    "/.netrc",
    "/.npmrc",
    "/.pypirc",
    "/.git-credentials",
    "/id_rsa",
    "/id_ed25519",
    "/.config/entelechy/config.json",
    "/etc/shadow",
    "/etc/sudoers",
)
_SENSITIVE_PARTS = {".ssh", ".aws", ".gnupg", ".kube", ".git-credentials", "id_rsa", "id_ed25519"}


@dataclass(frozen=True)
class PathDecision:
    allowed: bool
    code: str = "ok"
    reason: str = ""
    resolved: str = ""


def canonicalize(path: str | Path, base: str | Path | None = None) -> Path:
    p = Path(str(path)).expanduser()
    if not p.is_absolute() and base is not None:
        p = Path(base).expanduser() / p
    try:
        return p.resolve(strict=False)
    except OSError:
        return p.absolute()


def is_sensitive_text(path_text: str) -> bool:
    normalized = "/" + str(path_text).replace("\\", "/").lstrip("/")
    lowered = normalized.lower()
    if any(part in lowered for part in SENSITIVE_SUBSTRINGS):
        return True
    parts = [p for p in lowered.split("/") if p]
    return any(p in _SENSITIVE_PARTS for p in parts)


def is_sensitive_path(path: str | Path, base: str | Path | None = None) -> bool:
    if is_sensitive_text(str(path)):
        return True
    try:
        resolved = canonicalize(path, base)
    except OSError:
        return True
    return is_sensitive_text(str(resolved))


def is_inside_workspace_or_temp(path: str | Path, workspace: str | Path | None = None) -> bool:
    try:
        resolved = Path(path).expanduser().resolve(strict=False)
    except OSError:
        resolved = Path(path).expanduser().absolute()
    bases = [Path(tempfile.gettempdir()).resolve(strict=False)]
    try:
        bases.append(Path(tempfile.gettempdir()).resolve(strict=False).parent)
    except OSError:
        pass
    if any(resolved == b or b in resolved.parents for b in bases):
        return True
    if workspace is not None:
        try:
            ws = Path(workspace).expanduser().resolve(strict=False)
        except OSError:
            ws = Path(workspace).expanduser().absolute()
        return resolved == ws or ws in resolved.parents
    return False


def check_path(
    raw_path: str,
    *,
    workspace: str | Path | None = None,
    write: bool = False,
) -> PathDecision:
    """Validate a tool path argument, canonicalizing symlinks where possible."""
    workspace_str = str(workspace) if workspace else None
    if is_sensitive_path(raw_path, base=workspace_str):
        return PathDecision(False, "sensitive_path", f"Access to sensitive path is blocked: {Path(raw_path).name}")
    try:
        resolved = canonicalize(raw_path, base=workspace_str)
    except OSError as exc:
        return PathDecision(False, "invalid_path", f"Unable to resolve path: {exc}")
    if is_sensitive_text(str(resolved)):
        return PathDecision(
            False, "sensitive_path",
            f"Path resolves to a sensitive location: {resolved.name}",
        )
    if write and not is_inside_workspace_or_temp(resolved, workspace_str):
        return PathDecision(
            False,
            "path_outside_workspace",
            "Write target is outside the workspace and system temp directory",
        )
    return PathDecision(True, "ok", "", str(resolved))
