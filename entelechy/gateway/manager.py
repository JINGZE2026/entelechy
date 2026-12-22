"""Message gateway for Entelechy — push notifications to your phone via
WeChat / Feishu / WeCom / DingTalk channels, plus the official WeChat iLink
bot channel for two-way chat.

Replaces the old "remote access" concept (device pairing + LAN QR) with the
much more practical pattern used by WorkBuddy / OpenClaw-style assistants:
**bind a chat channel once (scan a QR with WeChat, or paste a webhook URL),
then Entelechy can push to your phone** — automation results, agent
completion summaries, alerts — and, via iLink, **carry a real two-way
conversation with the user's WeChat**.

Design goals
------------
* Dependency-light (stdlib only) so it survives PyInstaller freezing.
* Channel config + notification log + WeChat inbox persisted to
  ``~/.entelechy/gateway.json``.
* Every channel is optional and independent; any bound channel can be the
  default target for automations / agent notifications.
* Failures are logged, never thrown — a broken channel must not break the
  agent run that triggered the notification.

Channel inventory
-----------------
* ``ilink``     — WeChat official iLink bot (ClawBot). One-click QR binding,
                  long-poll receive + context-token replies. **Conversational**:
                  user must send first; Entelechy replies in the inbox.
* ``serverchan``— Server酱 (sct.ftqq.com). WeChat-scan binding → SENDKEY.
* ``pushplus``  — PushPlus (pushplus.plus). WeChat-scan binding → token.
* ``wecom``     — WeCom group robot webhook.
* ``feishu``    — Feishu custom bot webhook.
* ``dingtalk``  — DingTalk robot webhook + optional sign secret.
"""
from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import logging
import os
import secrets
import threading
import time
import urllib.error
import urllib.parse
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

from entelechy.gateway.ilink import ILinkClient
from entelechy.gateway.bot_wecom import WeComBot, parse_wecom_msg
from entelechy.gateway.bot_feishu import FeishuBot, parse_feishu_msg

logger = logging.getLogger(__name__)

CONFIG_PATH = Path(os.path.expanduser("~/.entelechy/gateway.json"))
_MAX_LOGS = 50
_MAX_INBOX = 100

# ---------------------------------------------------------------------------
# Channel definitions (static metadata used by the UI + manager)
# All channels are OFFICIAL — no third-party relay services.
# ---------------------------------------------------------------------------
CHANNEL_DEFS: Dict[str, Dict[str, Any]] = {
    "ilink": {
        "label": "微信",
        "icon": "wechat",
        "desc": "微信官方 ClawBot 接口（ilinkai.weixin.qq.com）。一键扫码绑定，用户微信发消息 → 收件箱 → 直接回复，双向对话。",
        "bind_url": "https://github.com/epiral/weixin-bot",
        "docs_url": "https://github.com/epiral/weixin-bot/blob/main/PROTOCOL.md",
        "qr_flow": True,
        "group": "微信对话",
        "fields": [],
    },
    "wecom": {
        "label": "企业微信",
        "icon": "briefcase",
        "desc": "官方「智能机器人 · API 长连接」：企业微信工作台 → 智能机器人 → 创建机器人（手动创建 → API 模式 → 使用长连接），生成 Bot ID 与 Secret。支持双向对话、主动推送，无需域名/IP。",
        "bind_url": "https://open.work.weixin.qq.com/help2/pc/21657",
        "docs_url": "https://open.work.weixin.qq.com/help2/pc/21657",
        "features": [
            "官方智能机器人 · 长连接双向对话",
            "一键扫码创建机器人",
            "无需公网 IP 与域名",
            "收件箱直接回复",
        ],
        "bot_flow": True,
        "group": "企业推送",
        "fields": [
            {"key": "bot_id", "label": "Bot ID", "placeholder": "智能机器人 Bot ID", "secret": False},
            {"key": "secret", "label": "Secret（长连接专用密钥）", "placeholder": "长连接 Secret", "secret": True},
        ],
    },
    "feishu": {
        "label": "飞书",
        "icon": "send",
        "desc": "官方「开放平台应用机器人」：在飞书开放平台（open.feishu.cn）创建企业自建应用 → 添加「机器人」能力 → 获取 App ID 与 App Secret。支持双向对话（长连接），无需公网回调。",
        "bind_url": "https://open.feishu.cn/document/server-docs/application-guides/getting-started",
        "docs_url": "https://open.feishu.cn/document/server-docs/application-guides/getting-started",
        "create_url": "https://open.feishu.cn/app",
        "features": [
            "开放平台应用机器人 · 双向对话",
            "长连接免回调 URL",
            "App ID + App Secret 绑定",
            "收件箱直接回复",
        ],
        "bot_flow": True,
        "group": "企业推送",
        "scan_note": "飞书官方暂未开放扫码创建接口：需在飞书开放平台（open.feishu.cn）登录后手动创建企业自建应用，并添加「机器人」能力获取 App ID / App Secret。",
        "fields": [
            {"key": "app_id", "label": "App ID", "placeholder": "cli_xxxxxxxx", "secret": False},
            {"key": "app_secret", "label": "App Secret", "placeholder": "App Secret", "secret": True},
        ],
    },
    "dingtalk": {
        "label": "钉钉",
        "icon": "bell",
        "desc": "官方方式：在钉钉群里「群设置 → 智能群助手 → 添加机器人 → 自定义」，复制 Webhook 地址；如开启「加签」请填密钥。",
        "bind_url": "https://open.dingtalk.com/document/group/custom-robot-access",
        "docs_url": "https://open.dingtalk.com/document/group/custom-robot-access",
        "create_url": "https://open-dev.dingtalk.com/",
        "features": [
            "群机器人 Webhook 主动推送",
            "20 条/分钟 · 支持加签",
            "自动任务结果直达群",
            "PC 客户端群内创建",
        ],
        "group": "企业推送",
        "scan_note": "钉钉官方暂未开放扫码创建接口：需在钉钉 PC 端群内（群设置 → 智能群助手 → 添加机器人 → 自定义）手动创建，复制 Webhook 地址与加签密钥。",
        "fields": [
            {"key": "webhook", "label": "Webhook URL", "placeholder": "https://oapi.dingtalk.com/robot/send?access_token=...", "secret": True},
            {"key": "secret", "label": "加签密钥（可选）", "placeholder": "SECxxxxxxxx", "secret": True},
        ],
    },
    "qq": {
        "label": "QQ",
        "icon": "message",
        "desc": "官方方式：在 QQ 开放平台（q.qq.com）创建机器人并通过审核上线，获取 AppID 与 AppSecret；在管理端配置沙箱群获取 group_openid 后即可推送。",
        "bind_url": "https://q.qq.com/",
        "docs_url": "https://bot.qq.com/wiki/",
        "create_url": "https://q.qq.com/qqbot/openclaw/login.html",
        "features": [
            "官方开放平台机器人",
            "AppID + Secret 鉴权（api-v2）",
            "沙箱群测试 · 审核上线",
            "群消息主动推送",
        ],
        "group": "QQ 消息",
        "scan_note": "QQ 官方暂未开放扫码创建接口：需在 QQ 开放平台（q.qq.com）注册开发者、创建机器人并通过审核上线，再获取 AppID / AppSecret。",
        "fields": [
            {"key": "appid", "label": "AppID", "placeholder": "机器人 AppID", "secret": False},
            {"key": "appsecret", "label": "AppSecret（ClientSecret）", "placeholder": "机器人 AppSecret", "secret": True},
            {"key": "group_openid", "label": "目标群 openid（可选）", "placeholder": "在管理端沙箱群配置中获取", "secret": False},
        ],
    },
}

# Channels that support *proactive* push. Conversational bot channels
# (ilink / wecom / feishu) are excluded — user must send first.
_PUSH_CHANNELS = [
    c for c, meta in CHANNEL_DEFS.items()
    if c != "ilink" and not meta.get("bot_flow")
]


def _mask(v: Optional[str]) -> Optional[str]:
    if not v:
        return None
    if len(v) <= 8:
        return v[:2] + "…"
    return v[:6] + "…" + v[-2:]


class GatewayManager:
    """Thread-safe, persistent manager for notification channels."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._channels: Dict[str, Dict[str, Any]] = {}
        self._default: Optional[str] = None
        self._logs: List[Dict[str, Any]] = []
        self._inbox: List[Dict[str, Any]] = []
        # iLink runtime state
        self._ilink_buf: str = ""
        self._ilink_poll_task: Optional[asyncio.Task] = None
        self._ilink_session_expired: bool = False
        self._ilink_pending_qr: str = ""
        # bot channels runtime (wecom / feishu long-connection threads)
        self._bots: Dict[str, Any] = {}
        self._bot_threads: Dict[str, threading.Thread] = {}
        self._load()

    # ------------------------------------------------------------------ io
    def _load(self) -> None:
        try:
            if CONFIG_PATH.exists():
                data = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                self._channels = {
                    k: v for k, v in data.get("channels", {}).items() if k in CHANNEL_DEFS
                }
                self._default = data.get("default_channel")
                if self._default not in self._channels:
                    self._default = next(
                        (k for k in _PUSH_CHANNELS if k in self._channels),
                        None,
                    )
                self._logs = data.get("logs", [])[:_MAX_LOGS]
                self._inbox = data.get("inbox", [])[:_MAX_INBOX]
                self._ilink_buf = data.get("ilink_buf", "")
        except Exception:
            logger.exception("failed to load gateway config")

    def _save(self) -> None:
        try:
            CONFIG_PATH.parent.mkdir(parents=True, exist_ok=True)
            data = {
                "channels": self._channels,
                "default_channel": self._default,
                "logs": self._logs[-_MAX_LOGS:],
                "inbox": self._inbox[-_MAX_INBOX:],
                "ilink_buf": self._ilink_buf,
            }
            tmp = CONFIG_PATH.with_suffix(".tmp")
            tmp.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(CONFIG_PATH)
        except Exception:
            logger.exception("failed to save gateway config")

    # ------------------------------------------------------------ queries
    def status(self) -> Dict[str, Any]:
        """Return a UI-friendly snapshot: each channel's config state (masked)."""
        out: Dict[str, Any] = {}
        for cid, meta in CHANNEL_DEFS.items():
            cfg = self._channels.get(cid)
            entry: Dict[str, Any] = {
                "id": cid,
                "label": meta["label"],
                "icon": meta["icon"],
                "desc": meta["desc"],
                "bind_url": meta["bind_url"],
                "docs_url": meta.get("docs_url", meta["bind_url"]),
                "create_url": meta.get("create_url"),
                "group": meta.get("group", "推送通道"),
                "scan_note": meta.get("scan_note"),
                "features": meta.get("features", []),
                "fields": meta["fields"],
                "qr_flow": bool(meta.get("qr_flow")),
                "bot_flow": bool(meta.get("bot_flow")),
                "bound": bool(cfg),
                "enabled": bool(cfg and cfg.get("enabled")),
                "tested_ok": bool(cfg and cfg.get("tested_ok")),
                "bound_at": cfg.get("bound_at") if cfg else None,
                "config": {f["key"]: _mask(cfg.get(f["key"])) for f in meta["fields"] if f["key"] in (cfg or {})},
            }
            if cid == "ilink" and cfg:
                entry["config"] = {
                    "bot_id": _mask(cfg.get("ilink_bot_id")),
                    "user_id": _mask(cfg.get("ilink_user_id")),
                }
                entry["session_expired"] = self._ilink_session_expired
            if cfg:
                entry["has_fields"] = {f["key"]: bool(cfg.get(f["key"])) for f in meta["fields"]}
            out[cid] = entry
        return {
            "ok": True,
            "channels": out,
            "default": self._default,
            "log_count": len(self._logs),
            "logs": list(self._logs[-10:][::-1]),
            "inbox_count": len(self._inbox),
            "ilink_polling": self._ilink_poll_task is not None and not self._ilink_poll_task.done(),
        }

    # ------------------------------------------------------------ config
    async def configure(self, cid: str, fields: Dict[str, Any], set_default: bool = False) -> Dict[str, Any]:
        """Save a channel config (fields are the raw values from the UI)."""
        if cid not in CHANNEL_DEFS:
            return {"ok": False, "error": f"unknown channel: {cid}"}
        if cid == "ilink":
            return {"ok": False, "error": "iLink 通道请使用扫码绑定（一键生成二维码）"}
        meta = CHANNEL_DEFS[cid]
        clean: Dict[str, Any] = {}
        for f in meta["fields"]:
            key = f["key"]
            v = str(fields.get(key, "") or "").strip()
            if v:
                clean[key] = v
        if not clean:
            return {"ok": False, "error": "请至少填写一个字段"}
        existing = self._channels.get(cid, {})
        merged = {**existing, **clean, "enabled": True, "bound_at": existing.get("bound_at", time.time())}
        async with self._lock:
            self._channels[cid] = merged
            if set_default or self._default is None:
                self._default = cid if cid in _PUSH_CHANNELS else self._default
            self._save()
        if meta.get("bot_flow"):
            self.start_bot(cid)
        logger.info("gateway channel %s configured", cid)
        return {"ok": True, **self.status()}

    async def remove(self, cid: str) -> Dict[str, Any]:
        async with self._lock:
            self._channels.pop(cid, None)
            if self._default == cid:
                self._default = next(
                    (k for k in _PUSH_CHANNELS if k in self._channels and self._channels[k].get("enabled")),
                    None,
                )
            if cid == "ilink":
                self._ilink_buf = ""
                self._ilink_session_expired = False
                self._inbox = []
            self._save()
        if cid == "ilink":
            await self.stop_ilink_polling()
        elif cid in ("wecom", "feishu"):
            self.stop_bot(cid)
        return {"ok": True, **self.status()}

    async def set_default(self, cid: str) -> Dict[str, Any]:
        if cid not in self._channels or cid == "ilink":
            return {"ok": False, "error": "channel not bound or not push-capable"}
        async with self._lock:
            self._default = cid
            self._save()
        return {"ok": True, **self.status()}

    # -------------------------------------------------------------- send
    async def test(self, cid: str) -> Dict[str, Any]:
        if cid == "ilink":
            return {"ok": False, "error": "微信 iLink 为对话式通道：请先扫码绑定，然后从微信发一条消息验证"}
        if CHANNEL_DEFS.get(cid, {}).get("bot_flow"):
            return {"ok": False, "error": f"{CHANNEL_DEFS[cid]['label']} 为对话式通道：绑定后请在{CHANNEL_DEFS[cid]['label']}里发消息验证"}
        return await self.send(cid, title="Entelechy 网关测试", message="✅ 网关已连通！这是来自 Entelechy 的测试消息。")

    async def send(
        self,
        cid: str,
        title: str,
        message: str,
    ) -> Dict[str, Any]:
        if cid == "ilink":
            return {"ok": False, "error": "iLink 为对话式通道：无法主动推送，请在微信发消息后从收件箱回复"}
        if CHANNEL_DEFS.get(cid, {}).get("bot_flow"):
            return {
                "ok": False,
                "error": f"{CHANNEL_DEFS[cid]['label']} 为对话式通道：无法主动推送，请在该平台发消息后从收件箱回复",
            }
        cfg = self._channels.get(cid)
        if not cfg:
            return {"ok": False, "error": f"通道 {cid} 未绑定", "channel": cid}
        try:
            ok, err = await asyncio.to_thread(_send_sync, cid, cfg, title, message)
        except Exception as exc:  # pragma: no cover - defensive
            ok, err = False, str(exc)
        log = {
            "id": secrets.token_hex(6),
            "channel": cid,
            "title": title[:80],
            "message": message[:500],
            "ok": ok,
            "error": err,
            "at": time.time(),
        }
        async with self._lock:
            self._logs.append(log)
            self._save()
            if ok:
                self._channels[cid]["tested_ok"] = True
        return {"ok": ok, "error": err, "channel": cid, "log": log}

    async def send_default(self, title: str, message: str) -> Dict[str, Any]:
        """Send to the default push channel (or the first bound one)."""
        if self._default and self._default in self._channels and self._default != "ilink":
            return await self.send(self._default, title, message)
        for cid in _PUSH_CHANNELS:
            if cid in self._channels and self._channels[cid].get("enabled"):
                return await self.send(cid, title, message)
        return {"ok": False, "error": "no bound push gateway channel"}

    def bound_count(self) -> int:
        return len(self._channels)

    # -------------------------------------------------------- iLink bind
    async def start_ilink_qr(self) -> Dict[str, Any]:
        """Step 1 of QR binding: ask WeChat for a QR, render it as a PNG data
        URI for the UI. Returns {qrcode, qr_data_uri, qrcode_img_content}."""
        client = ILinkClient()
        res = await client.get_bot_qrcode()
        if not res.get("ok"):
            return res
        qr_token = res["qrcode"]
        # The QR the user must scan: encode the liteapp URL into a PNG.
        content = res.get("qrcode_img_content") or qr_token
        try:
            import io

            import qrcode as _qr
            from qrcode.image.pil import PilImage

            img = _qr.make(content, image_factory=PilImage, box_size=7, border=2)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            data_uri = "data:image/png;base64," + base64.b64encode(buf.getvalue()).decode("ascii")
        except Exception as exc:
            logger.warning("qr render failed: %s", exc)
            data_uri = ""
        self._ilink_pending_qr = qr_token
        return {
            "ok": True,
            "qrcode": qr_token,
            "qr_data_uri": data_uri,
            "qrcode_img_content": content,
        }

    async def poll_ilink_qr(self, qrcode: str) -> Dict[str, Any]:
        """Step 2: poll scan status. On 'confirmed', persist credentials and
        start the long-poll loop."""
        client = ILinkClient()
        res = await client.get_qrcode_status(qrcode)
        if not res.get("ok"):
            return res
        st = res.get("status")
        if st != "confirmed":
            return {"ok": True, "status": st}
        creds = {
            "bot_token": res.get("bot_token"),
            "ilink_bot_id": res.get("ilink_bot_id"),
            "ilink_user_id": res.get("ilink_user_id"),
            "baseurl": res.get("baseurl"),
            "bound_at": time.time(),
            "enabled": True,
        }
        async with self._lock:
            self._channels["ilink"] = creds
            self._ilink_buf = ""
            self._ilink_session_expired = False
            self._save()
        await self.start_ilink_polling()
        logger.info("iLink bound: %s", res.get("ilink_bot_id"))
        return {"ok": True, "status": "confirmed", **self.status()}

    # ----------------------------------------------------- iLink receive
    def _ilink_client(self) -> Optional[ILinkClient]:
        cfg = self._channels.get("ilink")
        if not cfg or not cfg.get("bot_token"):
            return None
        return ILinkClient(bot_token=cfg["bot_token"], baseurl=cfg.get("baseurl"))

    async def start_ilink_polling(self) -> None:
        await self.stop_ilink_polling()
        if not self._ilink_client():
            return
        self._ilink_poll_task = asyncio.create_task(self._ilink_poll_loop(), name="ilink-poll")
        logger.info("iLink long-poll started")

    async def stop_ilink_polling(self) -> None:
        task = self._ilink_poll_task
        self._ilink_poll_task = None
        if task:
            task.cancel()
            try:
                await task
            except (asyncio.CancelledError, Exception):
                pass

    async def _ilink_poll_loop(self) -> None:
        while True:
            client = self._ilink_client()
            if client is None or self._ilink_session_expired:
                break
            try:
                res = await client.get_updates(self._ilink_buf)
                if res.get("session_expired"):
                    self._ilink_session_expired = True
                    logger.warning("iLink session expired — re-scan required")
                    break
                if res.get("ok"):
                    self._ilink_buf = res.get("buf", self._ilink_buf)
                    for m in res.get("msgs", []):
                        await self._ingest_ilink_msg(m)
                    async with self._lock:
                        self._save()
            except Exception:
                logger.exception("iLink poll error")
            await asyncio.sleep(2)

    async def _ingest_ilink_msg(self, m: Dict[str, Any]) -> None:
        try:
            if m.get("message_type") != 1:  # 1 = USER message
                return
            mid = str(m.get("message_id") or m.get("seq") or "")
            if not mid or any(it.get("message_id") == mid for it in self._inbox):
                return
            text = _extract_ilink_text(m.get("item_list") or [])
            if not text:
                return
            item = {
                "id": secrets.token_hex(8),
                "message_id": mid,
                "channel": "ilink",
                "from": m.get("from_user_id", "wechat"),
                "to": m.get("to_user_id", ""),
                "text": text[:2000],
                "context_token": m.get("context_token", ""),
                "created_at": time.time(),
                "replied": False,
                "reply_text": None,
            }
            self._inbox.append(item)
            self._inbox = self._inbox[-_MAX_INBOX:]
            logger.info("iLink inbox +1 from %s", item["from"])
        except Exception:
            logger.exception("iLink ingest failed")

    # -------------------------------------------------------- iLink send
    async def inbox_list(self) -> List[Dict[str, Any]]:
        return [self._inbox_public(it) for it in list(self._inbox)[::-1]]

    def _inbox_public(self, it: Dict[str, Any]) -> Dict[str, Any]:
        channel = it.get("channel", "ilink")
        label = CHANNEL_DEFS.get(channel, {}).get("label", channel)
        return {
            "id": it["id"],
            "channel": channel,
            "channel_label": label,
            "from": _mask(it.get("from")),
            "text": it.get("text", ""),
            "created_at": it.get("created_at", 0),
            "replied": it.get("replied", False),
            "reply_text": it.get("reply_text"),
        }

    async def inbox_clear(self) -> Dict[str, Any]:
        async with self._lock:
            self._inbox = []
            self._save()
        return {"ok": True, "inbox_count": 0}

    async def send_ilink_reply(self, inbox_id: str, text: str) -> Dict[str, Any]:
        if not text.strip():
            return {"ok": False, "error": "回复内容为空"}
        client = self._ilink_client()
        if client is None:
            return {"ok": False, "error": "iLink 未绑定", "session_expired": True}
        item = next((it for it in self._inbox if it["id"] == inbox_id), None)
        if item is None:
            return {"ok": False, "error": "消息不存在或已清除"}
        res = await client.send_message(
            to_user_id=item["from"],
            context_token=item.get("context_token", ""),
            text=text,
        )
        if res.get("session_expired"):
            self._ilink_session_expired = True
            return {"ok": False, "session_expired": True, "error": "微信会话已过期，请重新扫码绑定"}
        if not res.get("ok"):
            return {"ok": False, "error": res.get("error", "发送失败")}
        item["replied"] = True
        item["reply_text"] = text.strip()[:2000]
        async with self._lock:
            self._save()
        return {"ok": True, "replied": True}

    async def auto_reply_latest(self) -> Dict[str, Any]:
        """(Optional hook) — reserved for agent auto-reply on new messages."""

    # ----------------------------------------------- bot channels (wecom/feishu)
    def _make_bot(self, cid: str, cfg: Dict[str, Any]) -> Any:
        if cid == "wecom":
            return WeComBot(cfg.get("bot_id", ""), cfg.get("secret", ""))
        if cid == "feishu":
            return FeishuBot(cfg.get("app_id", ""), cfg.get("app_secret", ""))
        raise ValueError(f"no bot impl for {cid}")

    def start_bot(self, cid: str) -> None:
        cfg = self._channels.get(cid)
        if not cfg:
            return
        self.stop_bot(cid)
        try:
            bot = self._make_bot(cid, cfg)
        except Exception as exc:
            logger.error("bot %s init failed: %s", cid, exc)
            return
        self._bots[cid] = bot
        thread = threading.Thread(
            target=bot.run,
            args=(lambda raw: self._on_bot_msg(cid, raw),),
            name=f"gateway-{cid}",
            daemon=True,
        )
        thread.start()
        self._bot_threads[cid] = thread
        logger.info("gateway bot %s thread started", cid)

    def stop_bot(self, cid: str) -> None:
        bot = self._bots.pop(cid, None)
        if bot:
            try:
                bot.stop()
            except Exception:
                pass
        self._bot_threads.pop(cid, None)

    def stop_all_bots(self) -> None:
        for cid in list(self._bots.keys()):
            self.stop_bot(cid)

    def _on_bot_msg(self, cid: str, raw: Dict[str, Any]) -> None:
        """Callback from a bot thread: parse + append to inbox (thread-safe)."""
        parsed = parse_wecom_msg(raw) if cid == "wecom" else parse_feishu_msg(raw)
        if not parsed:
            return
        try:
            item = {
                "id": secrets.token_hex(8),
                "message_id": parsed.get("msgid", ""),
                "channel": cid,
                "from": parsed.get("from", cid),
                "text": parsed.get("text", "")[:2000],
                "reply_ctx": parsed.get("reply_ctx", {}),
                "created_at": time.time(),
                "replied": False,
                "reply_text": None,
            }
            self._inbox.append(item)
            self._inbox = self._inbox[-_MAX_INBOX:]
            logger.info("gateway inbox +1 via %s", cid)
        except Exception:
            logger.exception("bot msg ingest failed")

    async def send_bot_reply(self, inbox_id: str, text: str) -> Dict[str, Any]:
        if not text.strip():
            return {"ok": False, "error": "回复内容为空"}
        item = next((it for it in self._inbox if it["id"] == inbox_id), None)
        if item is None:
            return {"ok": False, "error": "消息不存在或已清除"}
        cid = item.get("channel", "")
        bot = self._bots.get(cid)
        if bot is None:
            return {"ok": False, "error": f"{cid} 通道未连接"}
        ok, err = await asyncio.to_thread(bot.reply, item.get("reply_ctx", {}), text)
        if not ok:
            return {"ok": False, "error": err or "发送失败"}
        item["replied"] = True
        item["reply_text"] = text.strip()[:2000]
        async with self._lock:
            self._save()
        return {"ok": True, "replied": True}

    # ----------------------------------------------- wecom QR scan bind
    async def start_wecom_scan(self) -> Dict[str, Any]:
        """Official QR-code bot creation: request a session + render QR."""
        from entelechy.gateway.bot_wecom import gen_scan

        return await asyncio.to_thread(gen_scan)

    async def poll_wecom_scan(self, scode: str) -> Dict[str, Any]:
        """Poll scan status; on success persist bot creds and start the bot."""
        from entelechy.gateway.bot_wecom import poll_scan

        res = await asyncio.to_thread(poll_scan, scode)
        if res.get("status") != "success":
            return res
        creds = {
            "bot_id": res["bot_id"],
            "secret": res["secret"],
            "bound_at": time.time(),
            "enabled": True,
        }
        async with self._lock:
            self._channels["wecom"] = creds
            self._save()
        self.start_bot("wecom")
        logger.info("WeCom bot bound via QR: %s", res["bot_id"][:6])
        return {"ok": True, "status": "success", **self.status()}


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def _extract_ilink_text(item_list: List[Dict[str, Any]]) -> str:
    parts: List[str] = []
    for it in item_list:
        if not isinstance(it, dict):
            continue
        t = it.get("type")
        if t == 1 and isinstance(it.get("text_item"), dict):
            parts.append(it["text_item"].get("text", ""))
        elif t == 2:
            parts.append("[图片]")
        elif t == 3:
            parts.append("[语音]")
        elif t == 4:
            parts.append("[文件]")
        elif t == 5:
            parts.append("[视频]")
    return "\n".join(p for p in parts if p)


def _http_request(
    url: str,
    payload: Any = None,
    params: Optional[Dict[str, str]] = None,
    headers: Optional[Dict[str, str]] = None,
    timeout: float = 10.0,
) -> tuple[int, Any]:
    if params:
        url = url + ("&" if "?" in url else "?") + urllib.parse.urlencode(params)
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        headers={
            "Content-Type": "application/json",
            "User-Agent": "Entelechy/1.0 (+https://github.com/entelechy)",
            **(headers or {}),
        },
        method="POST" if data is not None else "GET",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", "replace") or "{}"
            try:
                return resp.status, json.loads(raw)
            except json.JSONDecodeError:
                return resp.status, {"_raw": raw[:300]}
    except urllib.error.HTTPError as exc:
        raw = ""
        try:
            raw = exc.read().decode("utf-8", "replace")[:300]
        except Exception:
            pass
        return exc.code, {"error": str(exc), "_raw": raw}
    except Exception as exc:  # network down etc.
        return 0, {"error": str(exc)}


# QQ access_token cache: {appid: {token, expires_at}} — token valid 2h.
_QQ_TOKEN_CACHE: Dict[str, Dict[str, Any]] = {}


def _qq_access_token(appid: str, appsecret: str) -> tuple[Optional[str], Optional[str]]:
    """Exchange AppID+AppSecret for a QQ OpenAPI access_token (api-v2)."""
    if not appid or not appsecret:
        return None, "缺少 AppID 或 AppSecret"
    now = time.time()
    cached = _QQ_TOKEN_CACHE.get(appid)
    if cached and cached.get("expires_at", 0) > now + 300:
        return cached["token"], None
    code, body = _http_request(
        "https://bots.qq.com/app/getAppAccessToken",
        payload={"appId": appid, "clientSecret": appsecret},
        timeout=12.0,
    )
    if code != 200 or not body.get("access_token"):
        return None, body.get("message") or body.get("error") or f"HTTP {code}"
    token = body["access_token"]
    _QQ_TOKEN_CACHE[appid] = {"token": token, "expires_at": now + int(body.get("expires_in", 7200))}
    return token, None


def _send_sync(cid: str, cfg: Dict[str, Any], title: str, message: str) -> tuple[bool, Optional[str]]:
    text = f"{title}\n\n{message}" if title else message
    try:
        if cid == "wecom":
            code, body = _http_request(
                cfg["webhook"],
                payload={"msgtype": "text", "text": {"content": text[:4000]}},
            )
            ok = code == 200 and body.get("errcode") == 0
            return ok, None if ok else (body.get("errmsg") or f"HTTP {code}")

        if cid == "feishu":
            code, body = _http_request(
                cfg["webhook"],
                payload={"msg_type": "text", "content": {"text": text[:4000]}},
            )
            ok = code == 200 and body.get("code") == 0
            return ok, None if ok else (body.get("msg") or body.get("error") or f"HTTP {code}")

        if cid == "dingtalk":
            url = cfg["webhook"]
            secret = cfg.get("secret")
            if secret:
                ts = str(round(time.time() * 1000))
                string_to_sign = f"{ts}\n{secret}"
                hmac_code = hmac.new(secret.encode(), string_to_sign.encode(), hashlib.sha256).digest()
                sign = urllib.parse.quote_plus(base64.b64encode(hmac_code))
                url = url + (("&" if "?" in url else "?") + f"timestamp={ts}&sign={sign}")
            code, body = _http_request(
                url,
                payload={"msgtype": "text", "text": {"content": text[:4000]}},
            )
            ok = code == 200 and body.get("errcode") == 0
            return ok, None if ok else (body.get("errmsg") or f"HTTP {code}")

        if cid == "qq":
            # QQ 官方机器人开放平台（q.qq.com），api-v2：
            # 1) AppID+AppSecret → POST bots.qq.com/app/getAppAccessToken 换 access_token（2h 有效）
            # 2) 带 `Authorization: QQBot {access_token}` 调 api.sgroup.qq.com 发群消息
            group = cfg.get("group_openid", "")
            if not group:
                return False, "未配置目标群 openid（group_openid）——QQ 机器人无法主动推送，需指定接收群"
            token, terr = _qq_access_token(cfg.get("appid", ""), cfg.get("appsecret", ""))
            if terr:
                return False, f"获取 QQ access_token 失败: {terr}"
            code, body = _http_request(
                f"https://api.sgroup.qq.com/v2/groups/{group}/messages",
                payload={"msg_type": 0, "content": text[:3000]},
                headers={"Authorization": f"QQBot {token}"},
                timeout=15.0,
            )
            ok = code == 200
            if ok:
                return True, None
            err = body.get("message") or (f"err_code {body.get('err_code')}" if body.get("err_code") else "") or f"HTTP {code}"
            return False, err.strip() or f"HTTP {code}"

        return False, f"unsupported channel: {cid}"
    except KeyError as exc:
        return False, f"缺少配置字段: {exc}"


_GATEWAY: Optional[GatewayManager] = None


def get_gateway() -> GatewayManager:
    global _GATEWAY
    if _GATEWAY is None:
        _GATEWAY = GatewayManager()
    return _GATEWAY
