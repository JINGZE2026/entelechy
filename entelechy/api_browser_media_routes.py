"""Browser automation, computer-use, Python env, voice, media and remote-access routes.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

import entelechy.api_server as _api_server

def _is_local_or_test_client(*args, **kwargs):
    return _api_server._is_local_or_test_client(*args, **kwargs)

def _is_loopback_client(*args, **kwargs):
    return _api_server._is_loopback_client(*args, **kwargs)

from entelechy.remote.gateway import RemoteGateway
from fastapi import Request
from fastapi import UploadFile

def register_browser_media_routes(app: FastAPI, *, File, HTMLResponse, HTTPException, JSONResponse, _api_state, asyncio, get_browser_engine, get_media_gen, get_remote_gateway, get_stt, re) -> None:
    # ------------------------------------------------------------------
    # P1-4: Browser automation (Playwright-backed, optional)
    # ------------------------------------------------------------------
    @app.get("/browser/status")
    async def browser_status():
        from entelechy.tools.native_browser import native_status

        eng = get_browser_engine()
        st = eng.status()
        return {
            "available": st.available,
            "browser_installed": st.browser_installed,
            "running": st.running,
            "message": st.message,
            "native": native_status(),
        }

    # P1-4 前端中继：桌面端 WKWebView「网页」标签长轮询领取命令 / 回传结果。
    @app.get("/browser/native/next")
    async def browser_native_next(request: Request, wait: float = 20.0):
        if not _is_local_or_test_client(request):
            raise HTTPException(status_code=403, detail="native browser relay is loopback-only")
        from entelechy.tools.native_browser import get_relay

        wait_s = max(0.0, min(float(wait or 0.0), 25.0))
        return {"op": await get_relay().wait_next(wait_s)}

    @app.post("/browser/native/result")
    async def browser_native_result(request: Request, payload: dict):
        if not _is_local_or_test_client(request):
            raise HTTPException(status_code=403, detail="native browser relay is loopback-only")
        from entelechy.tools.native_browser import get_relay

        cmd_id = str((payload or {}).get("id") or "")
        if not cmd_id:
            raise HTTPException(status_code=400, detail="missing 'id'")
        resolved = get_relay().resolve(
            cmd_id,
            bool((payload or {}).get("ok")),
            (payload or {}).get("result"),
            str((payload or {}).get("error") or ""),
        )
        return {"ok": True, "resolved": resolved}

    @app.get("/browser/policy")
    async def browser_policy_get():
        from entelechy.security.browser_policy import get_browser_policy

        return get_browser_policy(include_meta=True)

    @app.post("/browser/policy")
    async def browser_policy_save(payload: dict):
        from entelechy.security.browser_policy import save_browser_policy

        return save_browser_policy(payload)

    @app.post("/browser/open")
    async def browser_open(payload: dict):
        from entelechy.security.browser_policy import check_browser_url

        eng = get_browser_engine()
        if not eng.is_available():
            raise HTTPException(status_code=503, detail=eng.status().message)
        url = (payload or {}).get("url")
        if not url:
            raise HTTPException(status_code=400, detail="missing 'url'")
        denial = check_browser_url(str(url))
        if denial:
            raise HTTPException(status_code=403, detail=denial)
        try:
            snap = await eng.open(url)
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"浏览器操作失败：{type(exc).__name__}: {exc}"
            ) from exc
        return {
            "ok": snap.ok,
            "title": snap.title,
            "url": snap.url,
            "text": snap.text,
            "links": snap.links,
            "screenshot": snap.screenshot,
            "error": snap.error,
        }

    @app.post("/browser/act")
    async def browser_act(payload: dict):
        from entelechy.security.browser_policy import browser_permission_blocked

        eng = get_browser_engine()
        if not eng.status().running:
            raise HTTPException(status_code=400, detail="浏览器尚未打开，请先用 /browser/open 打开网页。")
        action = (payload or {}).get("action", "")
        denial = browser_permission_blocked(str(action))
        if denial:
            raise HTTPException(status_code=403, detail=denial)
        target = (payload or {}).get("target", "")
        value = (payload or {}).get("value", "")
        try:
            snap = await eng.act(action, target=target, value=value)
        except Exception as exc:
            raise HTTPException(
                status_code=502, detail=f"浏览器操作失败：{type(exc).__name__}: {exc}"
            ) from exc
        return {
            "ok": snap.ok,
            "title": snap.title,
            "url": snap.url,
            "text": snap.text,
            "links": snap.links,
            "screenshot": snap.screenshot,
            "error": snap.error,
        }

    @app.get("/browser/tabs")
    async def browser_tabs():
        eng = get_browser_engine()
        return {"ok": True, "tabs": await eng.tabs()}

    @app.post("/browser/tab")
    async def browser_tab(payload: dict):
        eng = get_browser_engine()
        action = (payload or {}).get("action", "")
        tab_id = (payload or {}).get("tab_id", "")
        url = (payload or {}).get("url", "")
        if action == "new":
            if url and url != "about:blank":
                from entelechy.security.browser_policy import check_browser_url

                denial = check_browser_url(str(url))
                if denial:
                    raise HTTPException(status_code=403, detail=denial)
            return {"ok": True, **await eng.new_tab(url or "about:blank")}
        if action == "close":
            return await eng.close_tab(tab_id)
        if action == "switch":
            return await eng.switch_tab(tab_id)
        raise HTTPException(status_code=400, detail=f"unknown tab action: {action}")

    @app.get("/browser/proxy")
    async def browser_proxy(url: str = ""):
        """Proxy a page for iframe embedding: strips X-Frame-Options / CSP and
        injects a <base> tag so relative resources resolve to the origin. This
        lets the sidebar render real pages that normally refuse framing
        (e.g. baidu.com) — the same approach a real embedded browser uses."""
        if not url:
            raise HTTPException(status_code=400, detail="missing 'url'")
        if not url.startswith(("http://", "https://")):
            url = "https://" + url
        from entelechy.security.browser_policy import check_browser_url

        denial = check_browser_url(url)
        if denial:
            raise HTTPException(status_code=403, detail=denial)
        import httpx

        try:
            async with httpx.AsyncClient(follow_redirects=True, timeout=25.0) as c:
                r = await c.get(
                    url,
                    headers={
                        "User-Agent": (
                            "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) "
                            "AppleWebKit/537.36 (KHTML, like Gecko) "
                            "Chrome/124.0 Safari/537.36"
                        )
                    },
                )
        except Exception as e:
            raise HTTPException(status_code=502, detail=f"代理抓取失败：{e}")

        html = r.text
        base_tag = f'<base href="{url}">'
        if re.search(r"<head[^>]*>", html, re.I):
            html = re.sub(r"(<head[^>]*>)", r"\1" + base_tag, html, count=1, flags=re.I)
        else:
            html = base_tag + html
        ctype = r.headers.get("content-type", "text/html; charset=utf-8")
        return HTMLResponse(html, headers={"Content-Type": ctype})

    @app.post("/browser/close")
    async def browser_close():
        eng = get_browser_engine()
        await eng.close()
        return {"ok": True, "message": "浏览器已关闭。"}

    @app.post("/browser/install")
    async def browser_install():
        # NOTE: do NOT gate on is_available() here. The entire purpose of
        # install_browser() is to bootstrap Playwright + Chromium from scratch
        # when neither is present. Gating on availability would make the
        # one-click install a dead end (503 before it can ever run).
        eng = get_browser_engine()
        res = await eng.install_browser()
        return res

    # ------------------------------------------------------------------
    # Computer use (macOS GUI automation) — capability & permission status
    # ------------------------------------------------------------------
    @app.get("/computer/status")
    async def computer_status():
        from entelechy.tools.computer_use import computer_use_status

        return computer_use_status()

    @app.post("/computer/request-permissions")
    async def computer_request_permissions(request: Request, payload: dict | None = None):
        """引导授权：触发 macOS 屏幕录制 / 辅助功能系统弹窗（自动加入系统设置列表），
        可选同时打开系统设置对应面板。仅本机可用。"""
        if not _is_local_or_test_client(request):
            raise HTTPException(status_code=403, detail="computer permission prompts are local-only")
        from entelechy.tools.computer_use import request_permissions

        open_settings = bool((payload or {}).get("open_settings"))
        return request_permissions(open_settings=open_settings)

    # ------------------------------------------------------------------
    # Managed Python environment (data-science stack for code_execute / terminal)
    # ------------------------------------------------------------------
    @app.get("/python/status")
    async def python_status():
        from entelechy.core.python_env import science_status

        return await asyncio.to_thread(science_status)

    @app.post("/python/install-science")
    async def python_install_science(request: Request):
        if not _is_loopback_client(request):
            raise HTTPException(status_code=403, detail="python environment install is local-only")
        from entelechy.core.python_env import install_science_env

        return await install_science_env()

    # ------------------------------------------------------------------
    # Voice input — speech-to-text (P2-3)
    # ------------------------------------------------------------------
    @app.get("/voice/status")
    async def voice_status():
        st = get_stt().status()
        return {
            "available": st.available,
            "backend": st.backend,
            "message": st.message,
        }

    @app.post("/voice/transcribe")
    async def voice_transcribe_endpoint(
        file: UploadFile = File(...),
        language: str = "",
    ):
        stt = get_stt()
        if not stt.status().available:
            raise HTTPException(status_code=503, detail=stt.status().message)
        data = await file.read()
        if not data:
            raise HTTPException(status_code=400, detail="空音频数据。")
        fmt = (file.filename or "").rsplit(".", 1)[-1].lower() or "wav"
        t = await stt.transcribe(data, fmt=fmt, language=language or None)
        if not t.ok:
            raise HTTPException(status_code=422, detail=t.error or "转写失败。")
        return {
            "text": t.text,
            "language": t.language,
            "backend": t.backend,
            "duration": t.duration,
        }

    @app.post("/voice/install")
    async def voice_install():
        stt = get_stt()
        if stt.status().available:
            return {"ok": True, "message": "语音引擎已可用，无需安装。"}
        return await stt.install()

    # ------------------------------------------------------------------
    # Media generation — text-to-video + text-to-3D (P2-4)
    # ------------------------------------------------------------------
    @app.get("/media/status")
    async def media_status():
        return get_media_gen().status()

    @app.post("/media/video")
    async def media_video(req: dict):
        prompt = (req.get("prompt") or "").strip()
        if not prompt:
            return JSONResponse({"ok": False, "message": "prompt 不能为空"}, status_code=400)
        res = await get_media_gen().generate_video(
            prompt=prompt,
            images=req.get("images") or None,
            duration=float(req.get("duration", 5.0)),
            fps=int(req.get("fps", 24)),
            style=req.get("style", "kenburns"),
            provider=req.get("provider", "auto"),
        )
        if not res["ok"]:
            return JSONResponse(res, status_code=503)
        return res

    @app.post("/media/3d")
    async def media_3d(req: dict):
        prompt = (req.get("prompt") or "").strip()
        if not prompt:
            return JSONResponse({"ok": False, "message": "prompt 不能为空"}, status_code=400)
        res = await get_media_gen().generate_3d(
            prompt=prompt, fmt=req.get("format", "glb")
        )
        if not res["ok"]:
            return JSONResponse(res, status_code=503)
        return res

    # ------------------------------------------------------------------
    # Remote access bridge — pair / LAN QR / cloud relay / push inbox (P2-2)
    # ------------------------------------------------------------------
    def _remote() -> RemoteGateway:
        return get_remote_gateway()

    @app.get("/remote/status")
    async def remote_status():
        return _remote().status()

    @app.post("/remote/pair")
    async def remote_pair():
        return _remote().pair()

    @app.post("/remote/set_mode")
    async def remote_set_mode(payload: dict):
        mode = payload.get("mode", "off")
        relay_url = payload.get("relay_url")
        token = payload.get("token")
        res = _remote().set_mode(mode, relay_url, token)
        if not res.get("ok"):
            return JSONResponse(res, status_code=res.get("status", 400))
        return res

    @app.get("/remote/qr")
    async def remote_qr():
        return _remote().qr()

    @app.post("/remote/push")
    async def remote_push(payload: dict):
        task = payload.get("task", "")
        token = payload.get("token")
        from_device = payload.get("from_device", "phone")
        res = _remote().push(task, token, from_device)
        if not res.get("ok"):
            return JSONResponse(res, status_code=res.get("status", 400))
        return res

    @app.get("/remote/pull")
    async def remote_pull(token: str = "", clear: bool = False):
        res = _remote().pull(token or None, bool(clear))
        if not res.get("ok"):
            return JSONResponse(res, status_code=res.get("status", 401))
        return res

    @app.post("/remote/execute")
    async def remote_execute(payload: dict, request: Request):
        """Claim and execute one authenticated remote task, returning its result."""
        token = request.headers.get("X-Device-Token") or (payload or {}).get("token")
        item_id = (payload or {}).get("id") or (payload or {}).get("task_id")
        if not _remote().authenticate(token):
            return JSONResponse({"ok": False, "error": "unauthorized"}, status_code=401)
        if not item_id:
            raise HTTPException(status_code=400, detail="missing 'id'")
        claimed = _remote().claim(str(item_id), token)
        if not claimed.get("ok"):
            return JSONResponse(claimed, status_code=claimed.get("status", 409))
        item = claimed["item"]
        session_id = str((payload or {}).get("session_id") or f"remote-{item['id']}")
        try:
            from entelechy.core.session_runtime import run_native_task_once

            result = await run_native_task_once(
                _api_state["config"], task=item["task"], session_id=session_id,
            )
            answer = str(getattr(result, "answer", result))
            completed = _remote().complete(str(item_id), token, result=answer)
            return {"ok": True, "task_id": item_id, "session_id": session_id, "answer": answer, "item": completed.get("item")}
        except Exception as exc:  # noqa: BLE001
            _remote().complete(str(item_id), token, error=str(exc))
            return JSONResponse({"ok": False, "task_id": item_id, "error": str(exc)}, status_code=500)
