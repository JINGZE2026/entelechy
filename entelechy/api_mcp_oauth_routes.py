"""Interactive OAuth routes for remote MCP servers (P4)."""
from __future__ import annotations

from fastapi import FastAPI, HTTPException, Request


def register_mcp_oauth_routes(app: FastAPI, *, is_loopback_client) -> None:
    def _require_local(request: Request) -> None:
        if not is_loopback_client(request):
            raise HTTPException(status_code=403, detail="MCP OAuth requires a local client")

    @app.get("/mcp/servers/{name}/oauth/status")
    async def mcp_oauth_status(name: str):
        from entelechy.tools.mcp_runtime import get_runtime

        return await get_runtime().oauth_status(name)

    @app.post("/mcp/servers/{name}/oauth/start")
    async def mcp_oauth_start(name: str, request: Request):
        _require_local(request)
        from entelechy.tools import mcp_oauth
        from entelechy.tools.mcp_runtime import get_runtime

        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            data = {}
        if not isinstance(data, dict):
            data = {}
        try:
            return await get_runtime().start_oauth(name, redirect_uri=str(data.get("redirect_uri") or ""))
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except mcp_oauth.MCPOAuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.post("/mcp/servers/{name}/oauth/callback")
    async def mcp_oauth_callback(name: str, request: Request):
        _require_local(request)
        from entelechy.tools import mcp_oauth
        from entelechy.tools.mcp_runtime import get_runtime

        try:
            data = await request.json()
        except Exception:  # noqa: BLE001
            data = {}
        if not isinstance(data, dict):
            raise HTTPException(status_code=400, detail="JSON object body is required")
        code = str(data.get("code") or "").strip()
        state = str(data.get("state") or "").strip()
        if not code or not state:
            raise HTTPException(status_code=400, detail="code and state are required")
        try:
            return await get_runtime().complete_oauth(name, code, state)
        except mcp_oauth.MCPOAuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc

    @app.get("/mcp/oauth/callback")
    async def mcp_oauth_browser_callback(
        code: str = "",
        state: str = "",
        error: str = "",
        error_description: str = "",
    ):
        """Browser redirect target for the interactive PKCE flow.

        The authorization server redirects the user's browser here; the state
        maps back to the pending flow, we exchange the code and show a minimal
        local confirmation page. The app polls/flips status on return.
        """
        import html

        from fastapi.responses import HTMLResponse

        from entelechy.tools import mcp_oauth
        from entelechy.tools.mcp_runtime import get_runtime

        def _page(ok: bool, message: str, status_code: int) -> HTMLResponse:
            color = "#16a34a" if ok else "#dc2626"
            title = "Entelechy · 授权成功" if ok else "Entelechy · 授权未完成"
            body = (
                "<!doctype html><html lang=\"zh-CN\"><head><meta charset=\"utf-8\">"
                "<meta name=\"viewport\" content=\"width=device-width,initial-scale=1\">"
                f"<title>{title}</title></head>"
                "<body style=\"margin:0;font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif;"
                "background:#0f1115;color:#e5e7eb;display:flex;min-height:100vh;align-items:center;justify-content:center\">"
                "<main style=\"max-width:520px;padding:32px;text-align:center\">"
                f"<div style=\"font-size:44px;color:{color}\">{'✓' if ok else '!'}</div>"
                f"<h1 style=\"font-size:20px;margin:12px 0 8px\">{title}</h1>"
                f"<p style=\"color:#9ca3af;line-height:1.6;word-break:break-word\">{html.escape(message)}</p>"
                "</main></body></html>"
            )
            return HTMLResponse(body, status_code=status_code)

        if error:
            detail = f"授权被拒绝（{error}）：{error_description}" if error_description else f"授权被拒绝：{error}"
            return _page(False, detail, 400)
        if not code or not state:
            return _page(False, "回调缺少 code 或 state 参数。", 400)
        server = mcp_oauth.pending_server(state)
        if not server:
            return _page(False, "授权状态无效或已过期，请返回 Entelechy 重新发起授权。", 400)
        try:
            result = await get_runtime().complete_oauth(server, code, state)
        except Exception as exc:  # noqa: BLE001
            return _page(False, f"授权交换失败：{exc}", 400)
        if result.get("connected"):
            return _page(True, f"「{server}」授权成功并已重新连接，可关闭此页面返回 Entelechy。", 200)
        return _page(True, f"「{server}」授权信息已保存，但重新连接失败；请返回 Entelechy 点击刷新或重试。", 200)

    @app.post("/mcp/servers/{name}/oauth/refresh")
    async def mcp_oauth_refresh(name: str, request: Request):
        _require_local(request)
        from entelechy.tools import mcp_oauth
        from entelechy.tools.mcp_runtime import get_runtime

        try:
            return await get_runtime().refresh_oauth(name)
        except KeyError as exc:
            raise HTTPException(status_code=404, detail=str(exc)) from exc
        except mcp_oauth.MCPOAuthError as exc:
            raise HTTPException(status_code=400, detail=str(exc)) from exc
