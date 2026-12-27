"""Security HTTP routes (SSRF policy checks for native browser navigation)."""
from __future__ import annotations

from fastapi import FastAPI


def register_security_routes(app: FastAPI) -> None:
    @app.get("/security/network-policy/check")
    async def check_network_policy(url: str = ""):
        """SSRF policy check for native browser navigation (WKWebView hops).

        The desktop shell calls this from its on_navigation guard so redirects
        and JS-initiated navigations inside the native webview are validated
        with the same policy as backend fetch tools. Loopback-only like the
        rest of the local API.
        """
        from entelechy.security.network_policy import validate_url

        decision = validate_url(url, resolve_dns=True)
        return {"allowed": decision.allowed, "code": decision.code, "reason": decision.reason}
