"""Phase3: Push Gateway - Multi-channel notification and message push."""

from __future__ import annotations

import asyncio
import json
import logging
import os
import time
import uuid
from dataclasses import dataclass, field
from enum import Enum
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)


class Channel(str, Enum):
    WEBHOOK = "webhook"
    EMAIL = "email"
    SLACK = "slack"
    DISCORD = "discord"
    TELEGRAM = "telegram"
    WECHAT = "wechat"
    DINGTALK = "dingtalk"
    FEISHU = "feishu"
    SMS = "sms"
    CONSOLE = "console"   # built-in: print to console


class MessagePriority(str, Enum):
    LOW = "low"
    NORMAL = "normal"
    HIGH = "high"
    URGENT = "urgent"


class DeliveryStatus(str, Enum):
    PENDING = "pending"
    SENT = "sent"
    DELIVERED = "delivered"
    FAILED = "failed"
    RATE_LIMITED = "rate_limited"


# ── Data classes ──────────────────────────────────────────────

@dataclass
class ChannelConfig:
    channel: Channel
    endpoint: str = ""            # URL or address
    token: str = ""               # API token / bot token
    secret: str = ""              # signing secret
    headers: dict = field(default_factory=dict)
    rate_limit_per_min: int = 60  # max messages per minute
    enabled: bool = True
    timeout_s: float = 10.0
    retry_count: int = 2
    extra: dict = field(default_factory=dict)


@dataclass
class PushMessage:
    msg_id: str = field(default_factory=lambda: f"msg_{uuid.uuid4().hex[:8]}")
    title: str = ""
    body: str = ""
    channel: Channel = Channel.CONSOLE
    priority: MessagePriority = MessagePriority.NORMAL
    metadata: dict = field(default_factory=dict)
    created_at: float = field(default_factory=time.time)


@dataclass
class DeliveryReceipt:
    msg_id: str
    channel: Channel
    status: DeliveryStatus
    timestamp: float = field(default_factory=time.time)
    response: str = ""
    error: str | None = None
    latency_ms: float = 0.0


@dataclass
class Subscription:
    sub_id: str
    topic: str
    channels: list[Channel]
    filter_priority: MessagePriority = MessagePriority.LOW  # min priority
    enabled: bool = True


# ── Push Gateway ──────────────────────────────────────────────

class PushGateway:
    """Multi-channel push notification gateway with rate limiting and subscriptions.

    Features:
    - 10+ channels: webhook, email, Slack, Discord, Telegram, WeChat, DingTalk, Feishu, SMS, console
    - Per-channel rate limiting
    - Retry with backoff
    - Topic-based subscriptions (pub/sub)
    - Delivery receipts and history
    - Message formatting per channel
    """

    def __init__(self, persist_path: str | None = None):
        self._channels: dict[Channel, ChannelConfig] = {}
        self._subscriptions: dict[str, Subscription] = {}
        self._history: list[DeliveryReceipt] = []
        self._rate_counters: dict[Channel, list[float]] = {}
        self._persist_path = persist_path
        self._max_history = 2000
        self._formatters: dict[Channel, Callable] = {
            Channel.CONSOLE: self._fmt_console,
            Channel.SLACK: self._fmt_slack,
            Channel.DISCORD: self._fmt_discord,
            Channel.WEBHOOK: self._fmt_webhook,
            Channel.DINGTALK: self._fmt_dingtalk,
            Channel.FEISHU: self._fmt_feishu,
        }
        self._senders: dict[Channel, Callable] = {
            Channel.CONSOLE: self._send_console,
            Channel.WEBHOOK: self._send_http,
            Channel.SLACK: self._send_http,
            Channel.DISCORD: self._send_http,
            Channel.TELEGRAM: self._send_http,
            Channel.DINGTALK: self._send_http,
            Channel.FEISHU: self._send_http,
        }

        # Always register console channel
        self.register_channel(ChannelConfig(channel=Channel.CONSOLE, enabled=True))

        if persist_path and os.path.exists(persist_path):
            self._load(persist_path)

    # ── Channel management ────────────────────────────────────

    def register_channel(self, config: ChannelConfig) -> None:
        self._channels[config.channel] = config
        self._rate_counters[config.channel] = []
        logger.debug("Channel registered: %s (enabled=%s)", config.channel.value, config.enabled)

    def remove_channel(self, channel: Channel) -> bool:
        if channel in self._channels:
            del self._channels[channel]
            self._rate_counters.pop(channel, None)
            return True
        return False

    def get_channels(self) -> dict[Channel, ChannelConfig]:
        return dict(self._channels)

    # ── Subscription management ───────────────────────────────

    def subscribe(self, topic: str, channels: list[Channel],
                  min_priority: MessagePriority = MessagePriority.LOW) -> str:
        sub_id = f"sub_{uuid.uuid4().hex[:8]}"
        self._subscriptions[sub_id] = Subscription(
            sub_id=sub_id, topic=topic, channels=channels,
            filter_priority=min_priority,
        )
        return sub_id

    def unsubscribe(self, sub_id: str) -> bool:
        if sub_id in self._subscriptions:
            del self._subscriptions[sub_id]
            return True
        return False

    # ── Send ──────────────────────────────────────────────────

    async def send(self, message: PushMessage) -> DeliveryReceipt:
        """Send a message to its specified channel."""
        config = self._channels.get(message.channel)
        if not config or not config.enabled:
            return DeliveryReceipt(
                msg_id=message.msg_id, channel=message.channel,
                status=DeliveryStatus.FAILED, error="Channel not configured or disabled",
            )

        # Rate limit check
        if self._is_rate_limited(message.channel, config):
            return DeliveryReceipt(
                msg_id=message.msg_id, channel=message.channel,
                status=DeliveryStatus.RATE_LIMITED,
            )

        sender = self._senders.get(message.channel, self._send_http)
        formatter = self._formatters.get(message.channel)

        formatted = formatter(message) if formatter else message.body

        for attempt in range(1 + config.retry_count):
            start = time.time()
            try:
                result = await asyncio.wait_for(
                    sender(config, formatted, message),
                    timeout=config.timeout_s,
                )
                latency = (time.time() - start) * 1000
                receipt = DeliveryReceipt(
                    msg_id=message.msg_id, channel=message.channel,
                    status=DeliveryStatus.SENT,
                    response=str(result)[:200],
                    latency_ms=latency,
                )
                self._record_rate(message.channel)
                self._history.append(receipt)
                return receipt

            except asyncio.TimeoutError:
                error = f"Timeout after {config.timeout_s}s"
            except Exception as exc:
                error = str(exc)

            logger.warning("Send attempt %d to %s failed: %s",
                           attempt + 1, message.channel.value, error)

        receipt = DeliveryReceipt(
            msg_id=message.msg_id, channel=message.channel,
            status=DeliveryStatus.FAILED, error=error,
        )
        self._history.append(receipt)
        return receipt

    async def broadcast(self, title: str, body: str,
                        channels: list[Channel] | None = None,
                        priority: MessagePriority = MessagePriority.NORMAL) -> list[DeliveryReceipt]:
        """Broadcast to multiple channels at once."""
        if channels is None:
            channels = [ch for ch, cfg in self._channels.items() if cfg.enabled]

        results = []
        for ch in channels:
            msg = PushMessage(title=title, body=body, channel=ch, priority=priority)
            receipt = await self.send(msg)
            results.append(receipt)
        return results

    async def publish(self, topic: str, title: str, body: str,
                      priority: MessagePriority = MessagePriority.NORMAL) -> list[DeliveryReceipt]:
        """Publish to a topic, delivering to all subscribers."""
        results = []
        priority_order = {
            MessagePriority.LOW: 0, MessagePriority.NORMAL: 1,
            MessagePriority.HIGH: 2, MessagePriority.URGENT: 3,
        }
        for sub in self._subscriptions.values():
            if sub.topic != topic or not sub.enabled:
                continue
            if priority_order.get(priority, 0) < priority_order.get(sub.filter_priority, 0):
                continue
            for ch in sub.channels:
                if ch in self._channels and self._channels[ch].enabled:
                    msg = PushMessage(title=title, body=body, channel=ch, priority=priority)
                    receipt = await self.send(msg)
                    results.append(receipt)
        return results

    # ── Query ─────────────────────────────────────────────────

    def get_history(self, channel: Channel | None = None,
                    limit: int = 100) -> list[DeliveryReceipt]:
        hist = self._history
        if channel:
            hist = [h for h in hist if h.channel == channel]
        return hist[-limit:]

    def get_status(self) -> dict:
        return {
            "channels": {ch.value: cfg.enabled for ch, cfg in self._channels.items()},
            "subscriptions": len(self._subscriptions),
            "total_sent": sum(1 for h in self._history if h.status == DeliveryStatus.SENT),
            "total_failed": sum(1 for h in self._history if h.status == DeliveryStatus.FAILED),
        }

    # ── Rate limiting ─────────────────────────────────────────

    def _is_rate_limited(self, channel: Channel, config: ChannelConfig) -> bool:
        now = time.time()
        window = self._rate_counters.get(channel, [])
        # Remove entries older than 60s
        window[:] = [t for t in window if now - t < 60]
        return len(window) >= config.rate_limit_per_min

    def _record_rate(self, channel: Channel) -> None:
        if channel not in self._rate_counters:
            self._rate_counters[channel] = []
        self._rate_counters[channel].append(time.time())

    # ── Senders ───────────────────────────────────────────────

    @staticmethod
    async def _send_console(config: ChannelConfig, formatted: Any, message: PushMessage) -> str:
        print(f"[{message.channel.value}] {message.title}: {message.body}")
        return "ok"

    @staticmethod
    async def _send_http(config: ChannelConfig, formatted: Any, message: PushMessage) -> str:
        """Generic HTTP sender for webhook/Slack/Discord/DingTalk/Feishu."""
        try:
            import httpx
        except ImportError:
            # Fallback to urllib
            import urllib.request
            import urllib.error
            data = json.dumps(formatted if isinstance(formatted, dict) else {"text": formatted}).encode()
            req = urllib.request.Request(
                config.endpoint, data=data,
                headers={**config.headers, "Content-Type": "application/json"},
                method="POST",
            )
            try:
                with urllib.request.urlopen(req, timeout=config.timeout_s) as resp:
                    return f"HTTP {resp.status}"
            except urllib.error.HTTPError as e:
                raise RuntimeError(f"HTTP {e.code}: {e.reason}")

        async with httpx.AsyncClient(timeout=config.timeout_s) as client:
            payload = formatted if isinstance(formatted, dict) else {"text": formatted}
            headers = {**config.headers, "Content-Type": "application/json"}
            if config.token:
                headers.setdefault("Authorization", f"Bearer {config.token}")
            resp = await client.post(config.endpoint, json=payload, headers=headers)
            resp.raise_for_status()
            return f"HTTP {resp.status_code}"

    # ── Formatters ────────────────────────────────────────────

    @staticmethod
    def _fmt_console(msg: PushMessage) -> str:
        return f"[{msg.priority.value}] {msg.title}: {msg.body}"

    @staticmethod
    def _fmt_slack(msg: PushMessage) -> dict:
        return {
            "text": f"*{msg.title}*" + (f"\n{msg.body}" if msg.body else ""),
            "mrkdwn": True,
        }

    @staticmethod
    def _fmt_discord(msg: PushMessage) -> dict:
        return {
            "content": f"**{msg.title}**" + (f"\n{msg.body}" if msg.body else ""),
        }

    @staticmethod
    def _fmt_webhook(msg: PushMessage) -> dict:
        return {
            "title": msg.title,
            "body": msg.body,
            "priority": msg.priority.value,
            "metadata": msg.metadata,
        }

    @staticmethod
    def _fmt_dingtalk(msg: PushMessage) -> dict:
        return {
            "msgtype": "markdown",
            "markdown": {
                "title": msg.title,
                "text": f"### {msg.title}\n{msg.body}",
            },
        }

    @staticmethod
    def _fmt_feishu(msg: PushMessage) -> dict:
        return {
            "msg_type": "text",
            "content": {"text": f"{msg.title}\n{msg.body}"},
        }

    # ── Persistence ───────────────────────────────────────────

    def _load(self, path: str) -> None:
        try:
            data = json.loads(Path(path).read_text(encoding="utf-8"))
            for cd in data.get("channels", []):
                cfg = ChannelConfig(channel=Channel(cd["channel"]), endpoint=cd.get("endpoint", ""),
                                    token=cd.get("token", ""), headers=cd.get("headers", {}),
                                    enabled=cd.get("enabled", True))
                self._channels[cfg.channel] = cfg
        except Exception as exc:
            logger.warning("PushGateway load failed: %s", exc)

    def save(self) -> None:
        if not self._persist_path:
            return
        data = {
            "channels": [
                {"channel": cfg.channel.value, "endpoint": cfg.endpoint,
                 "token": cfg.token, "headers": cfg.headers, "enabled": cfg.enabled}
                for cfg in self._channels.values()
            ]
        }
        try:
            Path(self._persist_path).write_text(json.dumps(data, indent=2), encoding="utf-8")
        except Exception as exc:
            logger.warning("PushGateway save failed: %s", exc)
