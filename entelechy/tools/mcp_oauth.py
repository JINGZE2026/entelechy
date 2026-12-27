"""Interactive OAuth 2.1 (PKCE) helper for remote MCP servers.

Flow:
  1. ``start_flow(server, oauth)`` builds the authorization URL + PKCE/state.
  2. User approves in browser; callback code + state go to ``exchange_code``.
  3. Tokens are persisted to ``mcp_oauth_tokens.json`` (0600) and refreshed
     automatically before expiry by ``ensure_access_token``.
"""
from __future__ import annotations

import base64
import hashlib
import json
import os
import secrets
import time
from pathlib import Path
from typing import Any
from urllib.parse import urlencode, urlparse

import httpx


class MCPOAuthError(RuntimeError):
    """Raised for invalid OAuth configuration or failed token operations."""


_PENDING_TTL_S = 600.0
_PENDING: dict[str, dict[str, Any]] = {}


def tokens_path() -> Path:
    override = os.environ.get("ENTELECHY_MCP_OAUTH_TOKENS", "").strip()
    if override:
        return Path(override).expanduser()
    from entelechy.config import get_config_dir

    return get_config_dir() / "mcp_oauth_tokens.json"


def _load_tokens() -> dict[str, dict[str, Any]]:
    path = tokens_path()
    if not path.is_file():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:  # noqa: BLE001
        return {}


def _save_tokens(tokens: dict[str, dict[str, Any]]) -> None:
    path = tokens_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(tokens, ensure_ascii=False, indent=2), encoding="utf-8")
    try:
        os.chmod(tmp, 0o600)
    except OSError:
        pass
    tmp.replace(path)
    try:
        os.chmod(path, 0o600)
    except OSError:
        pass


def create_pkce_pair() -> tuple[str, str]:
    verifier = base64.urlsafe_b64encode(secrets.token_bytes(48)).rstrip(b"=").decode("ascii")
    challenge = base64.urlsafe_b64encode(
        hashlib.sha256(verifier.encode("ascii")).digest()
    ).rstrip(b"=").decode("ascii")
    return verifier, challenge


def _validate_oauth_config(oauth: dict[str, Any] | None) -> dict[str, Any]:
    if not isinstance(oauth, dict):
        raise MCPOAuthError("oauth config must be an object")
    for key in ("authorization_url", "token_url", "client_id"):
        if not str(oauth.get(key) or "").strip():
            raise MCPOAuthError(f"oauth config missing {key}")
    return oauth


def _scopes_text(oauth: dict[str, Any]) -> str:
    scopes = oauth.get("scopes") or oauth.get("scope") or ""
    if isinstance(scopes, (list, tuple)):
        return " ".join(str(s).strip() for s in scopes if str(s).strip())
    return str(scopes).strip()


def start_flow(server: str, oauth: dict[str, Any], *, redirect_uri: str = "") -> dict[str, Any]:
    """Create a pending PKCE flow and return the URL the user must open."""
    cfg = _validate_oauth_config(oauth)
    redirect = str(redirect_uri or cfg.get("redirect_uri") or "").strip()
    if not redirect:
        redirect = "http://127.0.0.1:18755/mcp/oauth/callback"
    verifier, challenge = create_pkce_pair()
    state = secrets.token_urlsafe(24)
    now = time.time()
    _PENDING[state] = {
        "server": server,
        "verifier": verifier,
        "redirect_uri": redirect,
        "oauth": dict(cfg),
        "created_at": now,
    }
    for stale in [k for k, v in _PENDING.items() if now - float(v.get("created_at") or 0) > _PENDING_TTL_S]:
        _PENDING.pop(stale, None)
    params: dict[str, str] = {
        "response_type": "code",
        "client_id": str(cfg["client_id"]),
        "redirect_uri": redirect,
        "state": state,
        "code_challenge": challenge,
        "code_challenge_method": "S256",
    }
    scopes = _scopes_text(cfg)
    if scopes:
        params["scope"] = scopes
    resource = str(cfg.get("resource") or "").strip()
    if resource:
        params["resource"] = resource
    auth_url = str(cfg["authorization_url"]).strip()
    sep = "&" if "?" in auth_url else "?"
    return {
        "authorization_url": f"{auth_url}{sep}{urlencode(params)}",
        "state": state,
        "redirect_uri": redirect,
        "expires_in": int(_PENDING_TTL_S),
    }


def pending_server(state: str) -> str:
    """Return the server that started *state*, or an empty string if invalid/expired."""
    key = str(state or "")
    pending = _PENDING.get(key)
    if pending is None:
        return ""
    if time.time() - float(pending.get("created_at") or 0) > _PENDING_TTL_S:
        _PENDING.pop(key, None)
        return ""
    return str(pending.get("server") or "")


async def _token_request(
    oauth: dict[str, Any], form: dict[str, str], *, client: httpx.AsyncClient | None = None
) -> dict[str, Any]:
    token_url = str(oauth.get("token_url") or "").strip()
    if not token_url:
        raise MCPOAuthError("oauth config missing token_url")
    form = dict(form)
    if oauth.get("client_secret"):
        form["client_secret"] = str(oauth["client_secret"])
    owned = client is None
    http = client or httpx.AsyncClient(timeout=20.0)
    try:
        resp = await http.post(token_url, data=form, headers={"Accept": "application/json"})
        resp.raise_for_status()
        data = resp.json()
    except Exception as exc:  # noqa: BLE001
        raise MCPOAuthError(f"token request failed: {exc}") from exc
    finally:
        if owned:
            await http.aclose()
    if not isinstance(data, dict) or not data.get("access_token"):
        raise MCPOAuthError("token endpoint returned no access_token")
    return data


def _store_token(server: str, token: dict[str, Any], oauth: dict[str, Any], previous: dict[str, Any] | None = None) -> dict[str, Any]:
    previous = previous or {}
    expires_in = token.get("expires_in")
    try:
        expires_at = time.time() + float(expires_in) - 60.0 if expires_in is not None else None
    except (TypeError, ValueError):
        expires_at = None
    stored = {
        "access_token": str(token.get("access_token") or ""),
        "refresh_token": str(token.get("refresh_token") or previous.get("refresh_token") or ""),
        "token_type": str(token.get("token_type") or "Bearer"),
        "scope": str(token.get("scope") or previous.get("scope") or _scopes_text(oauth)),
        "expires_at": expires_at,
        "updated_at": time.time(),
    }
    tokens = _load_tokens()
    tokens[server] = stored
    _save_tokens(tokens)
    return stored


async def exchange_code(
    server: str,
    code: str,
    state: str,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, Any]:
    pending = _PENDING.pop(str(state or ""), None)
    if pending is None:
        raise MCPOAuthError("invalid or expired OAuth state")
    if pending.get("server") != server:
        raise MCPOAuthError("OAuth state does not belong to this server")
    if time.time() - float(pending.get("created_at") or 0) > _PENDING_TTL_S:
        raise MCPOAuthError("OAuth state expired")
    oauth = pending["oauth"]
    data = await _token_request(
        oauth,
        {
            "grant_type": "authorization_code",
            "code": str(code or "").strip(),
            "redirect_uri": str(pending.get("redirect_uri") or ""),
            "client_id": str(oauth.get("client_id") or ""),
            "code_verifier": str(pending.get("verifier") or ""),
        },
        client=client,
    )
    return _store_token(server, data, oauth)


async def refresh_access_token(
    server: str, oauth: dict[str, Any] | None = None, *, client: httpx.AsyncClient | None = None
) -> dict[str, Any]:
    cfg = oauth if isinstance(oauth, dict) and oauth.get("token_url") else None
    stored = get_stored_token(server)
    if not stored or not stored.get("refresh_token"):
        raise MCPOAuthError(f"no refresh_token stored for MCP server '{server}'")
    if not isinstance(cfg, dict) or not cfg.get("token_url"):
        raise MCPOAuthError("oauth config with token_url is required to refresh")
    data = await _token_request(
        cfg,
        {
            "grant_type": "refresh_token",
            "refresh_token": stored["refresh_token"],
            "client_id": str(cfg.get("client_id") or ""),
        },
        client=client,
    )
    return _store_token(server, data, cfg, previous=stored)


def get_stored_token(server: str) -> dict[str, Any] | None:
    return _load_tokens().get(server)


def clear_token(server: str) -> bool:
    tokens = _load_tokens()
    if server not in tokens:
        return False
    tokens.pop(server, None)
    _save_tokens(tokens)
    return True


def oauth_status(server: str) -> dict[str, Any]:
    stored = get_stored_token(server)
    if not stored:
        return {"server": server, "authorized": False, "expires_at": None, "expired": False}
    expires_at = stored.get("expires_at")
    expired = bool(expires_at and float(expires_at) <= time.time())
    return {
        "server": server,
        "authorized": bool(stored.get("access_token")),
        "expires_at": expires_at,
        "expired": expired,
        "has_refresh_token": bool(stored.get("refresh_token")),
        "scope": stored.get("scope") or "",
    }


async def ensure_access_token(
    server: str, oauth: dict[str, Any] | None, *, client: httpx.AsyncClient | None = None
) -> str:
    stored = get_stored_token(server)
    expires_at = stored.get("expires_at") if stored else None
    near_expiry = bool(expires_at and float(expires_at) <= time.time() + 5.0)
    if stored and stored.get("access_token") and not near_expiry:
        return str(stored["access_token"])
    if stored and stored.get("refresh_token"):
        cfg = oauth if isinstance(oauth, dict) else {}
        if cfg.get("token_url"):
            refreshed = await refresh_access_token(server, cfg, client=client)
            return str(refreshed["access_token"])
    return ""


async def auth_headers(
    server: str,
    base_headers: dict[str, str],
    oauth: dict[str, Any] | None,
    *,
    client: httpx.AsyncClient | None = None,
) -> dict[str, str]:
    headers = dict(base_headers or {})
    if oauth:
        token = await ensure_access_token(server, oauth, client=client)
        if not token:
            raise MCPOAuthError(
                f"MCP server '{server}' requires OAuth authorization (start the interactive OAuth flow first)"
            )
        headers["Authorization"] = f"Bearer {token}"
    return headers


def validate_oauth_url(url: str) -> bool:
    parsed = urlparse(str(url or ""))
    return parsed.scheme in {"http", "https"} and bool(parsed.hostname)
