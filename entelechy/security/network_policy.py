"""SSRF / private-network URL validation for web tools (W07)."""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

URL_ARGUMENT_KEYS = {
    "url", "urls", "uri", "href", "endpoint", "target_url", "base_url", "link", "links",
}
_LOCAL_HOSTNAMES = {
    "localhost", "localhost.localdomain", "ip6-localhost", "metadata.google.internal",
    "host.docker.internal", "gateway.docker.internal",
}
_LOCAL_SUFFIXES = (".localhost", ".local", ".internal", ".lan", ".home.arpa")


@dataclass(frozen=True)
class NetworkDecision:
    allowed: bool
    code: str = "ok"
    reason: str = ""


def _check_ip(ip_text: str, *, allow_loopback: bool) -> NetworkDecision:
    try:
        ip = ipaddress.ip_address(ip_text.strip("[]"))
    except ValueError:
        return NetworkDecision(False, "invalid_ip", f"Invalid IP address: {ip_text}")
    if getattr(ip, "ipv4_mapped", None) is not None:
        ip = ip.ipv4_mapped
    if getattr(ip, "sixtofour", None) is not None:
        ip = ip.sixtofour
    if ip.is_loopback:
        if allow_loopback:
            return NetworkDecision(True)
        return NetworkDecision(False, "loopback", "Loopback addresses are blocked")
    if (
        ip.is_private
        or ip.is_link_local
        or ip.is_multicast
        or ip.is_reserved
        or ip.is_unspecified
        or not ip.is_global
    ):
        return NetworkDecision(False, "private_network", "Private/link-local/reserved IP addresses are blocked")
    return NetworkDecision(True)


def _check_local_file(path_text: str, workspace: Any) -> NetworkDecision:
    """Allow ``file://`` URLs that point inside the workspace / generated dir.

    Agents must be able to open a page they just wrote in order to verify it
    (browser self-check).  Everything outside those two roots stays blocked so
    the SSRF guard keeps protecting the rest of the filesystem.
    """
    from pathlib import Path
    from urllib.parse import unquote

    if not path_text:
        return NetworkDecision(False, "invalid_url", "file:// URL has no path")
    try:
        target = Path(unquote(path_text)).expanduser().resolve()
    except OSError as exc:
        return NetworkDecision(False, "invalid_url", f"Cannot resolve file URL: {exc}")

    roots: list[Path] = []
    if workspace:
        try:
            roots.append(Path(str(workspace)).expanduser().resolve())
        except OSError:
            pass
    try:
        from entelechy.generated import get_generated_dir

        roots.append(get_generated_dir().resolve())
    except Exception:  # noqa: BLE001 - generated dir is optional
        pass

    for root in roots:
        if target == root or root in target.parents:
            return NetworkDecision(True)
    return NetworkDecision(
        False,
        "file_outside_workspace",
        "file:// 仅允许打开工作区或生成目录内的文件",
    )


def validate_url(
    url: str,
    *,
    allow_loopback: bool = False,
    resolve_dns: bool = False,
    workspace: Any = None,
) -> NetworkDecision:
    """Validate a URL against SSRF/private/loopback policy."""
    if not isinstance(url, str) or not url.strip():
        return NetworkDecision(False, "invalid_url", "URL is empty")
    parsed = urlparse(url.strip())
    scheme = parsed.scheme.lower()
    if scheme == "file":
        return _check_local_file(parsed.path, workspace)
    if scheme not in {"http", "https"}:
        return NetworkDecision(False, "unsupported_scheme", f"Unsupported URL scheme: {scheme or '(none)'}")
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return NetworkDecision(False, "invalid_url", "URL host is missing")
    if host in _LOCAL_HOSTNAMES or any(host.endswith(suffix) for suffix in _LOCAL_SUFFIXES):
        if allow_loopback and host in {"localhost", "127.0.0.1", "::1"}:
            return NetworkDecision(True)
        return NetworkDecision(False, "local_host", f"Local host is blocked: {host}")
    try:
        ipaddress.ip_address(host.strip("[]"))
        is_ip = True
    except ValueError:
        is_ip = False
    if is_ip:
        return _check_ip(host, allow_loopback=allow_loopback)
    if resolve_dns:
        try:
            infos = socket.getaddrinfo(host, parsed.port or (443 if scheme == "https" else 80), type=socket.SOCK_STREAM)
        except OSError as exc:
            return NetworkDecision(False, "dns_failed", f"DNS resolution failed: {exc}")
        for info in infos:
            sockaddr = info[4]
            if not sockaddr:
                continue
            decision = _check_ip(str(sockaddr[0]), allow_loopback=allow_loopback)
            if not decision.allowed:
                return NetworkDecision(False, "private_network", f"Host resolves to blocked IP: {sockaddr[0]}")
    return NetworkDecision(True)


def extract_urls(arguments: dict[str, Any] | None) -> list[str]:
    urls: list[str] = []
    for key, value in (arguments or {}).items():
        if key not in URL_ARGUMENT_KEYS:
            continue
        if isinstance(value, str) and value.strip():
            urls.append(value.strip())
        elif isinstance(value, (list, tuple)):
            urls.extend(str(item).strip() for item in value if isinstance(item, str) and item.strip())
    return urls


def validate_arguments(
    arguments: dict[str, Any] | None,
    *,
    allow_loopback: bool = False,
    resolve_dns: bool = False,
    workspace: Any = None,
) -> NetworkDecision:
    for url in extract_urls(arguments):
        decision = validate_url(
            url,
            allow_loopback=allow_loopback,
            resolve_dns=resolve_dns,
            workspace=workspace,
        )
        if not decision.allowed:
            return decision
    return NetworkDecision(True)
