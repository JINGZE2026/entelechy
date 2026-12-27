"""Message gateway push/channel configuration and inbox routes.

Extracted from api_server.create_app; registered at the same position in the
route table so FastAPI path-matching order is preserved.
"""
from __future__ import annotations

from fastapi import FastAPI

def register_gateway_routes(app: FastAPI, *, CHANNEL_DEFS, JSONResponse) -> None:
    # ------------------------------------------------------------------
    # Message gateway — WeChat / Feishu / WeCom / DingTalk push (替代远程访问)
    # ------------------------------------------------------------------
    def _gateway():
        from entelechy.gateway.manager import get_gateway

        return get_gateway()

    @app.get("/gateway/status")
    async def gateway_status():
        return _gateway().status()

    @app.post("/gateway/configure")
    async def gateway_configure(payload: dict):
        cid = payload.get("channel", "")
        fields = payload.get("fields", {}) or {}
        set_default = bool(payload.get("set_default", False))
        res = await _gateway().configure(cid, fields, set_default)
        if not res.get("ok"):
            return JSONResponse(res, status_code=400)
        return res

    @app.post("/gateway/test")
    async def gateway_test(payload: dict):
        cid = payload.get("channel", "")
        if cid not in CHANNEL_DEFS:
            return JSONResponse({"ok": False, "error": "unknown channel"}, status_code=400)
        return await _gateway().test(cid)

    @app.post("/gateway/send")
    async def gateway_send(payload: dict):
        title = payload.get("title", "Entelechy 通知")
        message = payload.get("message", "")
        cid = payload.get("channel") or ""
        if not message.strip():
            return JSONResponse({"ok": False, "error": "message required"}, status_code=400)
        if cid:
            return await _gateway().send(cid, title, message)
        return await _gateway().send_default(title, message)

    @app.post("/gateway/remove")
    async def gateway_remove(payload: dict):
        cid = payload.get("channel", "")
        return await _gateway().remove(cid)

    @app.post("/gateway/set_default")
    async def gateway_set_default(payload: dict):
        cid = payload.get("channel", "")
        return await _gateway().set_default(cid)

    # ---- iLink (微信官方) 扫码绑定 + 收件箱 ----
    @app.post("/gateway/ilink/qr")
    async def gateway_ilink_qr():
        return await _gateway().start_ilink_qr()

    @app.post("/gateway/ilink/status")
    async def gateway_ilink_status(payload: dict):
        qrcode = payload.get("qrcode", "")
        if not qrcode:
            return JSONResponse({"ok": False, "error": "qrcode required"}, status_code=400)
        return await _gateway().poll_ilink_qr(qrcode)

    @app.get("/gateway/inbox")
    async def gateway_inbox():
        st = _gateway().status()
        return {"ok": True, "items": await _gateway().inbox_list(), "count": st["inbox_count"]}

    @app.post("/gateway/inbox/reply")
    async def gateway_inbox_reply(payload: dict):
        inbox_id = payload.get("id", "")
        text = payload.get("text", "")
        gw = _gateway()
        # 找到该条消息的通道，分发到对应 bot 回复
        item = next((it for it in gw._inbox if it["id"] == inbox_id), None)
        channel = (item or {}).get("channel", "ilink")
        if channel == "ilink":
            res = await gw.send_ilink_reply(inbox_id, text)
        elif channel in ("wecom", "feishu"):
            res = await gw.send_bot_reply(inbox_id, text)
        else:
            return JSONResponse({"ok": False, "error": f"未知通道 {channel}"}, status_code=400)
        if not res.get("ok"):
            return JSONResponse(res, status_code=401 if res.get("session_expired") else 400)
        return res

    @app.post("/gateway/inbox/clear")
    async def gateway_inbox_clear():
        return await _gateway().inbox_clear()

    # ---- 企业微信扫码一键创建机器人（官方 ai/qc 接口）----
    @app.post("/gateway/wecom/scan")
    async def gateway_wecom_scan():
        return await _gateway().start_wecom_scan()

    @app.post("/gateway/wecom/scan_status")
    async def gateway_wecom_scan_status(payload: dict):
        scode = payload.get("scode", "")
        if not scode:
            return JSONResponse({"ok": False, "error": "scode required"}, status_code=400)
        return await _gateway().poll_wecom_scan(scode)
