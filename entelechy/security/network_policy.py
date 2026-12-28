"""SSRF / private-network URL validation for web tools (W07)."""
from __future__ import annotations

import ipaddress
import socket
from dataclasses import dataclass
from typing import Any
from urllib.parse import urlparse

import httpx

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
        # inet_aton accepts non-canonical IPv4 literals such as 2130706433,
        # 0x7f000001, 0177.0.0.1 and 127.1. Treat any numeric-looking host
        # that it accepts as an IP literal so it cannot bypass _check_ip.
        if host and all(ch in "0123456789abcdefABCDEFxX." for ch in host):
            try:
                packed = socket.inet_aton(host)
            except OSError:
                packed = None
            if packed is not None:
                return _check_ip(socket.inet_ntoa(packed), allow_loopback=allow_loopback)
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


class BlockedUrlError(ValueError):
    """Raised when a URL (or one of its redirects) violates network policy."""

    def __init__(self, decision: NetworkDecision) -> None:
        super().__init__(f"{decision.code}: {decision.reason}")
        self.decision = decision


def resolve_validated_ip(
    url: str,
    *,
    allow_loopback: bool = False,
) -> tuple[NetworkDecision, str | None]:
    """Validate ``url`` and return a resolved IPv4 safe to pin the connection to.

    The second element is None when there is nothing to pin (IP literal hosts,
    blocked decisions, or IPv6-only resolution — those still get validated,
    they just connect by hostname).
    """
    decision = validate_url(url, allow_loopback=allow_loopback, resolve_dns=True)
    if not decision.allowed:
        return decision, None
    parsed = urlparse(url.strip())
    host = (parsed.hostname or "").strip().lower().rstrip(".")
    if not host:
        return decision, None
    try:
        ipaddress.ip_address(host.strip("[]"))
        return decision, None
    except ValueError:
        pass
    if host and all(ch in "0123456789abcdefABCDEFxX." for ch in host):
        # Non-canonical IPv4 literal; validate_url already checked the value.
        return decision, None
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    try:
        infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except OSError as exc:
        return NetworkDecision(False, "dns_failed", f"DNS resolution failed: {exc}"), None
    for info in infos:
        if info[0] != socket.AF_INET:
            continue
        candidate = str(info[4][0])
        if _check_ip(candidate, allow_loopback=allow_loopback).allowed:
            return decision, candidate
    return decision, None


class SafeAsyncTransport(httpx.AsyncHTTPTransport):
    """Transport that pins every connection to a validated, resolved IP.

    Closes the DNS-rebinding window: the hostname is resolved once here, all
    resolved addresses are validated, and the connection then goes to that
    exact IP. The original hostname stays in the Host header (set by httpx)
    and in TLS SNI (``sni_hostname`` extension), so virtual hosting and
    certificate verification keep working.
    """

    def __init__(self, *args: Any, allow_loopback: bool = False, **kwargs: Any) -> None:
        super().__init__(*args, **kwargs)
        self._allow_loopback = allow_loopback

    async def handle_async_request(self, request: Any) -> Any:
        import httpcore

        url = request.url
        raw_host = url.host
        host = raw_host.decode("ascii") if isinstance(raw_host, bytes) else str(raw_host)
        raw_scheme = url.scheme
        scheme = raw_scheme.decode("ascii") if isinstance(raw_scheme, bytes) else str(raw_scheme)
        if scheme in {"http", "https"} and host:
            port = url.port or (443 if scheme == "https" else 80)
            decision, pinned = resolve_validated_ip(
                f"{scheme}://{host}:{port}", allow_loopback=self._allow_loopback
            )
            if not decision.allowed:
                raise BlockedUrlError(decision)
            if pinned and pinned != host:
                request.extensions = dict(request.extensions or {})
                request.extensions["sni_hostname"] = host
                if hasattr(url, "copy_with") and not hasattr(url, "target"):
                    # httpx.Request: pin connection host while keeping path/query
                    # and the original Host header (virtual hosting + TLS SNI).
                    original_host = request.headers.get("host")
                    request.url = url.copy_with(host=pinned)
                    if original_host:
                        request.headers["host"] = original_host
                else:
                    request.url = httpcore.URL(
                        scheme=raw_scheme,
                        host=pinned.encode("ascii"),
                        port=url.port,
                        target=url.target,
                    )
        return await super().handle_async_request(request)


def safe_async_client(
    *,
    timeout: Any = None,
    headers: dict[str, str] | None = None,
    allow_loopback: bool = False,
    **client_kwargs: Any,
) -> httpx.AsyncClient:
    """httpx.AsyncClient with connection pinning and redirects disabled.

    Redirects must be driven through ``safe_http_get`` so every hop is
    re-validated before it is followed.
    """
    client_kwargs.setdefault("follow_redirects", False)
    return httpx.AsyncClient(
        transport=SafeAsyncTransport(allow_loopback=allow_loopback),
        timeout=timeout,
        headers=headers,
        **client_kwargs,
    )


async def safe_http_get(
    client: Any,
    url: str,
    *,
    headers: dict[str, str] | None = None,
    max_redirects: int = 5,
    workspace: Any = None,
    allow_loopback: bool = False,
) -> Any:
    """GET a URL with per-hop SSRF validation.

    The caller's httpx client must be created with ``follow_redirects=False``;
    every Location target is re-validated (including DNS resolution) before
    the next request is issued.
    """
    from urllib.parse import urljoin

    current = url
    for hop in range(max_redirects + 1):
        decision = validate_url(
            current,
            allow_loopback=allow_loopback,
            resolve_dns=True,
            workspace=workspace,
        )
        if not decision.allowed:
            raise BlockedUrlError(decision)
        response = await client.get(current, headers=headers) if headers else await client.get(current)
        if getattr(response, "status_code", 200) in {301, 302, 303, 307, 308}:
            location = (getattr(response, "headers", None) or {}).get("location")
            if not location:
                return response
            if hop >= max_redirects:
                raise BlockedUrlError(
                    NetworkDecision(False, "too_many_redirects", "Too many redirects")
                )
            current = urljoin(current, location)
            continue
        return response
    return response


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
