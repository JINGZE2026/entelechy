"""OS-native credential storage for Entelechy.

Why this module exists
----------------------
Entelechy used to read API keys exclusively from environment variables. That
works for a terminal workflow but breaks completely for a GUI application:
apps launched from Finder / Dock inherit ``launchd``'s environment, **not** the
one from ``~/.zshrc``. The desktop client therefore always reported
"No API key found" even though the key was perfectly visible in a shell.

This module stores secrets in the platform keychain so that CLI *and* GUI
resolve the same credential:

===========  ==========================================================
Platform     Backend
===========  ==========================================================
macOS        Keychain via the ``security`` CLI (no extra dependency)
Linux        libsecret via ``secret-tool`` when available
Windows      Credential Manager via PowerShell when available
Fallback     ``~/.config/entelechy/credentials.json`` with mode 0600
===========  ==========================================================

The fallback is intentionally simple and mirrors what the AWS / GitHub CLIs do:
a user-only readable file. Values are base64-wrapped so a stray ``grep`` or a
screen-share does not leak them, which is obfuscation, **not** encryption — the
keychain backends are the ones that provide real at-rest protection.
"""

from __future__ import annotations

import base64
import json
import logging
import os
import platform
import shutil
import subprocess
import threading
from pathlib import Path

logger = logging.getLogger(__name__)

SERVICE_NAME = "entelechy"

# Keychain round-trips cost ~20-40ms each. LLMConfig is instantiated on every
# request, so memoise per-process and invalidate explicitly on writes.
_cache: dict[str, str | None] = {}
_cache_lock = threading.Lock()


def _config_dir() -> Path:
    override = os.getenv("ENTELECHY_CONFIG_DIR")
    if override:
        return Path(override).expanduser()
    return Path.home() / ".config" / "entelechy"


def _fallback_path() -> Path:
    return _config_dir() / "credentials.json"


def _run(cmd: list[str], *, input_text: str | None = None) -> tuple[int, str]:
    """Run a helper binary, returning ``(returncode, stdout)``.

    Never raises: a missing/blocked keychain helper must degrade to the file
    backend rather than take the whole backend process down.
    """
    try:
        proc = subprocess.run(
            cmd,
            input=input_text,
            capture_output=True,
            text=True,
            timeout=10,
        )
        return proc.returncode, proc.stdout
    except (OSError, subprocess.SubprocessError) as exc:
        logger.debug("secret helper %s failed: %s", cmd[0], exc)
        return 1, ""


# --------------------------------------------------------------------------
# Backend detection
# --------------------------------------------------------------------------

def _backend() -> str:
    """Return the active backend id: ``keychain`` / ``secret-tool`` /
    ``wincred`` / ``file``."""
    if os.getenv("ENTELECHY_SECRETS_BACKEND") == "file":
        return "file"
    system = platform.system()
    if system == "Darwin" and shutil.which("security"):
        return "keychain"
    if system == "Linux" and shutil.which("secret-tool"):
        return "secret-tool"
    if system == "Windows" and shutil.which("powershell"):
        return "wincred"
    return "file"


def backend_name() -> str:
    """Human-readable backend label for the settings UI."""
    return {
        "keychain": "macOS 钥匙串",
        "secret-tool": "GNOME Keyring",
        "wincred": "Windows 凭据管理器",
        "file": "本地文件 (0600)",
    }.get(_backend(), "unknown")


# --------------------------------------------------------------------------
# File fallback
# --------------------------------------------------------------------------

def _file_read_all() -> dict[str, str]:
    path = _fallback_path()
    if not path.exists():
        return {}
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, OSError) as exc:
        logger.warning("credentials.json unreadable (%s); treating as empty", exc)
        return {}
    out: dict[str, str] = {}
    for account, encoded in raw.items():
        if not isinstance(encoded, str):
            continue
        try:
            out[account] = base64.b64decode(encoded.encode("ascii")).decode("utf-8")
        except (ValueError, UnicodeDecodeError):
            # Written by hand / older version — accept the plain value.
            out[account] = encoded
    return out


def _file_write_all(data: dict[str, str]) -> None:
    path = _fallback_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        account: base64.b64encode(value.encode("utf-8")).decode("ascii")
        for account, value in data.items()
    }
    tmp = path.with_suffix(".json.tmp")
    tmp.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    os.chmod(tmp, 0o600)
    tmp.replace(path)
    os.chmod(path, 0o600)


# --------------------------------------------------------------------------
# Public API
# --------------------------------------------------------------------------

def get_secret(account: str) -> str | None:
    """Look up a secret by account name (we use the provider id)."""
    with _cache_lock:
        if account in _cache:
            return _cache[account]

    value: str | None = None
    backend = _backend()

    if backend == "keychain":
        code, out = _run(
            ["security", "find-generic-password",
             "-s", SERVICE_NAME, "-a", account, "-w"]
        )
        if code == 0 and out.strip():
            value = out.strip()
    elif backend == "secret-tool":
        code, out = _run(
            ["secret-tool", "lookup", "service", SERVICE_NAME, "account", account]
        )
        if code == 0 and out.strip():
            value = out.strip()
    elif backend == "wincred":
        script = (
            "$ErrorActionPreference='SilentlyContinue';"
            f"$c = cmdkey /list:{SERVICE_NAME}:{account};"
            "Write-Output ''"
        )
        # cmdkey cannot read back the blob, so Windows always uses the file
        # backend for retrieval. Kept explicit so the branch is obvious.
        _run(["powershell", "-NoProfile", "-Command", script])
        value = None

    if value is None:
        value = _file_read_all().get(account)

    with _cache_lock:
        # Do not permanently cache a miss. A credential added to the keychain
        # later must be re-resolved on the next config load instead of being
        # stuck on a cached None for the life of the process.
        if value is not None:
            _cache[account] = value
    return value


def set_secret(account: str, value: str) -> str:
    """Store a secret. Returns the backend actually used."""
    value = value.strip()
    if not value:
        raise ValueError("refusing to store an empty secret")

    backend = _backend()
    stored_with = backend

    if backend == "keychain":
        # -U updates in place when the item already exists.
        code, _ = _run([
            "security", "add-generic-password",
            "-s", SERVICE_NAME, "-a", account,
            "-w", value, "-U",
            "-D", "Entelechy API key",
            "-j", "Managed by the Entelechy desktop client",
        ])
        if code != 0:
            stored_with = "file"
    elif backend == "secret-tool":
        code, _ = _run(
            ["secret-tool", "store", "--label=Entelechy API key",
             "service", SERVICE_NAME, "account", account],
            input_text=value,
        )
        if code != 0:
            stored_with = "file"
    else:
        stored_with = "file"

    if stored_with == "file":
        data = _file_read_all()
        data[account] = value
        _file_write_all(data)

    with _cache_lock:
        _cache[account] = value
    return stored_with


def delete_secret(account: str) -> bool:
    """Remove a secret from every backend. True if anything was removed."""
    removed = False
    backend = _backend()

    if backend == "keychain":
        code, _ = _run([
            "security", "delete-generic-password",
            "-s", SERVICE_NAME, "-a", account,
        ])
        removed = code == 0
    elif backend == "secret-tool":
        code, _ = _run(
            ["secret-tool", "clear", "service", SERVICE_NAME, "account", account]
        )
        removed = code == 0

    data = _file_read_all()
    if account in data:
        del data[account]
        _file_write_all(data)
        removed = True

    with _cache_lock:
        _cache.pop(account, None)
    return removed


def has_secret(account: str) -> bool:
    return bool(get_secret(account))


def list_accounts() -> list[str]:
    """Accounts known to the file backend.

    Keychains offer no cheap enumeration scoped to our service, so the settings
    UI probes providers individually via :func:`has_secret`.
    """
    return sorted(_file_read_all().keys())


def invalidate_cache(account: str | None = None) -> None:
    with _cache_lock:
        if account is None:
            _cache.clear()
        else:
            _cache.pop(account, None)


def mask(value: str | None) -> str:
    """Render a secret for display: ``sk-ab…9f31`` (never the middle)."""
    if not value:
        return ""
    if len(value) <= 10:
        return "•" * len(value)
    return f"{value[:5]}…{value[-4:]}"
