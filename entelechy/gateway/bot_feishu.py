"""Feishu (飞书) application-bot channel — official long-connection mode.

Flow
----
1. Create a bot on the Feishu Open Platform (open.feishu.cn): 创建企业自建应用 →
   添加「机器人」能力 → copy **App ID (cli_xxx)** + **App Secret**.
2. Exchange credentials for a ``tenant_access_token`` (2h valid, cached):
   POST /open-apis/auth/v3/tenant_access_token/internal
3. Open a WebSocket long connection: POST /open-apis/im/v1/websocket
   (returns a wss URL); inbound events (im.message.receive_v1) arrive there.
4. Reply via POST /open-apis/im/v1/messages/{message_id}/reply with the token.
"""
from __future__ import annotations

import json
import logging
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Optional

logger = logging.getLogger(__name__)

BASE = "https://open.feishu.cn/open-apis"
TOKEN_URL = f"{BASE}/auth/v3/tenant_access_token/internal"
WS_ENDPOINT = f"{BASE}/im/v1/websocket"
REPLY_URL = f"{BASE}/im/v1/messages/{{message_id}}/reply"
RECV_TIMEOUT = 55.0


def _post(url: str, payload: Dict[str, Any], token: Optional[str] = None) -> tuple[int, Any]:
    headers = {"Content-Type": "application/json; charset=utf-8"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    req = urllib.request.Request(
        url,
        data=json.dumps(payload).encode(),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=15) as resp:
            return resp.status, json.loads(resp.read().decode() or "{}")
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode()[:300]
        except Exception:
            pass
        return exc.code, {"code": exc.code, "msg": str(exc), "_raw": raw}
    except Exception as exc:
        return 0, {"code": 0, "msg": str(exc)}


class FeishuBot:
    """Blocking long-connection client; run ``run()`` inside a daemon thread."""

    def __init__(self, app_id: str, app_secret: str) -> None:
        self.app_id = app_id
        self.app_secret = app_secret
        self._stop = threading.Event()
        self._ws: Any = None
        self._connected = False
        self._token: Optional[str] = None
        self._token_expires = 0.0

    # ------------------------------------------------------------ token
    def _get_token(self) -> tuple[Optional[str], Optional[str]]:
        now = time.time()
        if self._token and self._token_expires > now + 300:
            return self._token, None
        code, body = _post(TOKEN_URL, {"app_id": self.app_id, "app_secret": self.app_secret})
        if code != 200 or body.get("code") != 0:
            return None, body.get("msg") or f"HTTP {code}"
        self._token = body["tenant_access_token"]
        self._token_expires = now + int(body.get("expire", 7200))
        return self._token, None

    # ------------------------------------------------------------- connect
    def run(self, on_msg: Callable[[Dict[str, Any]], None]) -> None:
        import websocket

        while not self._stop.is_set():
            try:
                token, err = self._get_token()
                if err or not token:
                    logger.error("Feishu token failed: %s", err)
                    time.sleep(15)
                    continue
                code, body = _post(WS_ENDPOINT, {}, token=token)
                ws_url = body.get("data", {}).get("url") if isinstance(body, dict) else None
                if not ws_url:
                    logger.error("Feishu ws url failed: %s", body)
                    time.sleep(15)
                    continue
                ws = websocket.create_connection(ws_url, timeout=RECV_TIMEOUT)
                self._ws = ws
                self._connected = True
                logger.info("Feishu bot %s connected", self.app_id[:8])
                while not self._stop.is_set():
                    try:
                        frame = ws.recv()
                    except Exception:
                        frame = None
                    if not frame:
                        continue
                    try:
                        evt = json.loads(frame)
                    except json.JSONDecodeError:
                        continue
                    # ack the event id (long-connection protocol)
                    if isinstance(evt, dict) and evt.get("id"):
                        try:
                            ws.send(json.dumps({"id": evt["id"]}))
                        except Exception:
                            pass
                    if (evt.get("header") or {}).get("event_type") == "im.message.receive_v1":
                        try:
                            on_msg(evt)
                        except Exception:
                            logger.exception("Feishu on_msg handler failed")
            except Exception as exc:
                logger.warning("Feishu ws error (reconnect in 5s): %s", exc)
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
        if not self._connected:
            return False, "未连接（长连接未建立）"
        message_id = ctx.get("message_id")
        if not message_id:
            return False, "缺少 message_id"
        token, err = self._get_token()
        if err or not token:
            return False, err or "获取 token 失败"
        code, body = _post(
            REPLY_URL.format(message_id=message_id),
            {"content": json.dumps({"text": text[:4000]}, ensure_ascii=False), "msg_type": "text"},
            token=token,
        )
        ok = code == 200 and body.get("code") == 0
        return ok, None if ok else (body.get("msg") or f"HTTP {code}")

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


def parse_feishu_msg(evt: Dict[str, Any]) -> Optional[Dict[str, Any]]:
    """Extract a text inbound message from an im.message.receive_v1 event."""
    try:
        event = evt.get("event") or {}
        message = event.get("message") or {}
        if message.get("message_type") != "text":
            return None
        try:
            content = json.loads(message.get("content") or "{}")
        except json.JSONDecodeError:
            content = {}
        text = content.get("text", "")
        if not text:
            return None
        sender = event.get("sender") or {}
        open_id = (sender.get("sender_id") or {}).get("open_id", "feishu")
        return {
            "text": text[:2000],
            "from": open_id,
            "msgid": message.get("message_id", ""),
            "reply_ctx": {"message_id": message.get("message_id", "")},
        }
    except Exception:
        return None
