"""WeCom (企业微信) intelligent-bot channel — official long-connection mode.

Official docs: developer.work.weixin.qq.com/document/60904 (智能机器人长连接)

Flow
----
1. User creates an "智能机器人" in WeCom: 工作台 → 智能机器人 → 创建机器人 →
   手动创建 → API 模式 → 使用长连接 → copy **Bot ID + Secret** (help2/pc/21657).
2. This client connects to ``wss://openws.work.weixin.qq.com`` and sends an
   ``aibot_subscribe`` frame carrying bot_id + secret.
3. Inbound user messages arrive as ``aibot_msg_callback`` frames; replies are
   sent as ``aibot_respond`` frames echoing the callback's ``req_id``.
4. Keep-alive: server expects a heartbeat ping every ~30s.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import uuid
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

WS_URL = "wss://openws.work.weixin.qq.com"
PING_INTERVAL = 30.0
RECV_TIMEOUT = 35.0
# Official QR-code bot-creation endpoints (used by the official wecom-cli).
QC_GENERATE = "https://work.weixin.qq.com/ai/qc/generate?source=wecom-cli"
QC_POLL = "https://work.weixin.qq.com/ai/qc/query_result?scode={scode}"


def gen_scan() -> Dict[str, Any]:
    """Request an official QR-code session. Returns {ok, scode, auth_url}."""
    import base64
    import io

    import urllib.request

    req = urllib.request.Request(
        QC_GENERATE, headers={"User-Agent": "Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7)"}
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except Exception as exc:
        return {"ok": False, "error": f"获取二维码失败: {exc}"}
    data = body.get("data") or {}
    scode = data.get("scode", "")
    auth_url = data.get("auth_url", "")
    if not scode or not auth_url:
        return {"ok": False, "error": f"企业微信未返回二维码会话: {str(body)[:200]}"}
    # Render the auth page URL as a PNG data URI so the user can scan it with WeCom.
    qr_uri = ""
    try:
        import qrcode as _qr
        from qrcode.image.pil import PilImage

        img = _qr.make(auth_url, image_factory=PilImage, box_size=7, border=2)
        buf = io.BytesIO()
        img.save(buf, format="PNG")
        qr_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
    except Exception as exc:
        logging.getLogger(__name__).warning("wecom qr render failed: %s", exc)
    return {"ok": True, "scode": scode, "auth_url": auth_url, "qr_data_uri": qr_uri}


def poll_scan(scode: str) -> Dict[str, Any]:
    """Poll scan status. On success returns bot_id + secret from bot_info."""
    import urllib.request

    req = urllib.request.Request(
        QC_POLL.format(scode=scode), headers={"User-Agent": "Mozilla/5.0"}
    )
    try:
        with urllib.request.urlopen(req, timeout=12) as resp:
            body = json.loads(resp.read().decode("utf-8", "replace") or "{}")
    except Exception as exc:
        return {"ok": False, "error": f"轮询失败: {exc}"}
    data = body.get("data") or {}
    status = data.get("status", "init")
    if status == "success":
        bot = data.get("bot_info") or {}
        bot_id = bot.get("botid") or bot.get("bot_id")
        secret = bot.get("secret")
        if bot_id and secret:
            return {"ok": True, "status": "success", "bot_id": bot_id, "secret": secret}
        return {"ok": False, "status": "success", "error": "扫码成功但未返回机器人凭证"}
    return {"ok": True, "status": status}


class WeComBot:
    """Blocking long-connection client; run ``run()`` inside a daemon thread."""

    def __init__(self, bot_id: str, secret: str) -> None:
        self.bot_id = bot_id
        self.secret = secret
        self._stop = threading.Event()
        self._ws: Any = None
        self._connected = False

    # ------------------------------------------------------------- connect
    def run(self, on_msg: Callable[[Dict[str, Any]], None]) -> None:
        import websocket

        while not self._stop.is_set():
            try:
                ws = websocket.create_connection(WS_URL, timeout=RECV_TIMEOUT)
                self._ws = ws
                # subscribe
                req = {
                    "cmd": "aibot_subscribe",
                    "headers": {"req_id": uuid.uuid4().hex[:16]},
                    "body": {"bot_id": self.bot_id, "secret": self.secret},
                }
                ws.send(json.dumps(req, ensure_ascii=False))
                sub = json.loads(ws.recv())
                if sub.get("errcode", 0) != 0:
                    logger.error("WeCom subscribe failed: %s", sub.get("errmsg"))
                    self._connected = False
                    time.sleep(10)
                    continue
                self._connected = True
                logger.info("WeCom bot %s subscribed", self.bot_id[:6])
                last_ping = time.time()
                while not self._stop.is_set():
                    try:
                        frame = ws.recv()
                    except Exception:
                        frame = None
                    if frame:
                        try:
                            msg = json.loads(frame)
                        except json.JSONDecodeError:
                            continue
                        if msg.get("cmd") == "aibot_msg_callback":
                            try:
                                on_msg(msg)
                            except Exception:
                                logger.exception("WeCom on_msg handler failed")
                        elif msg.get("cmd") in ("pong", "ping"):
                            pass
                    # heartbeat
                    now = time.time()
                    if now - last_ping > PING_INTERVAL:
                        try:
                            ws.send(json.dumps({"cmd": "ping"}, ensure_ascii=False))
                        except Exception:
                            break
                        last_ping = now
            except Exception as exc:
                logger.warning("WeCom ws error (reconnect in 5s): %s", exc)
                self._connected = False
                try:
                    if self._ws:
                        self._ws.close()
                except Exception:
                    pass
                if not self._stop.is_set():
                    time.sleep(5)
        self._connected = False

    # ------------------------------------------------------------- reply
    def reply(self, ctx: Dict[str, Any], text: str) -> tuple[bool, Optional[str]]:
        """Reply to a message; ctx carries req_id/chatid/from from the callback."""
        if not self._connected or not self._ws:
            return False, "未连接（长连接未建立）"
        req_id = ctx.get("req_id") or uuid.uuid4().hex[:16]
        body: Dict[str, Any] = {
            "chatid": ctx.get("chatid"),
            "from": {"userid": ctx.get("from_userid")},
            "msgtype": "text",
            "text": {"content": text[:4000]},
        }
        frame = {
            "cmd": "aibot_respond",
            "headers": {"req_id": req_id},
            "body": body,
        }
        try:
            self._ws.send(json.dumps(frame, ensure_ascii=False))
            return True, None
        except Exception as exc:
            return False, str(exc)

    def stop(self) -> None:
        self._stop.set()
        try:
            if self._ws:
                self._ws.close()
        except Exception:
            pass

    @property
    def connected(self) -> bool:
        return self._connected


def parse_wecom_msg(raw: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extract a text inbound message from an aibot_msg_callback frame."""
    try:
        body = raw.get("body") or {}
        msgtype = body.get("msgtype", "")
        if msgtype != "text":
            return None
        text = (body.get("text") or {}).get("content", "")
        if not text:
            return None
        return {
            "text": text[:2000],
            "from": body.get("from", {}).get("userid", "wecom"),
            "msgid": body.get("msgid", ""),
            "reply_ctx": {
                "req_id": (raw.get("headers") or {}).get("req_id", ""),
                "chatid": body.get("chatid", ""),
                "chattype": body.get("chattype", "single"),
                "from_userid": body.get("from", {}).get("userid", ""),
            },
        }
    except Exception:
        return None
