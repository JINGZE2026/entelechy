# Notification Skill

## Level 1 — Trigger Conditions

Use this skill when the user's request involves:
- Sending notifications to specific channels (发送通知, notify, send alert)
- Broadcasting messages to multiple channels (广播, broadcast, 通知所有人)
- Subscribing to topic notifications (订阅, subscribe, 关注话题)
- Publishing to specific topics (发布, publish, 推送)
- Setting up notification channels (配置通知, configure channel, setup alert)
- Multi-platform messaging (Slack, Discord, 钉钉, 飞书, 微信, Telegram, Email)
- Rate-limited notification sending (限速, rate limit, 频率控制)

**Keywords (Chinese):** 通知, 推送, 广播, 订阅, 发布, 钉钉, 飞书, 微信, 邮件, 短信, 告警
**Keywords (English):** notify, push, broadcast, subscribe, publish, Slack, Discord, DingTalk, Feishu, WeChat, email, SMS, alert

## Level 2 — Execution Steps

### Step 1: Check Available Channels
1. `channels = push_gateway.get_channels()` - list configured channels
2. If no channels configured, guide user to register:
   - Webhook, Email, Slack, Discord, Telegram, WeChat, DingTalk, Feishu, SMS, Console

### Step 2: Register Channel (if needed)
```python
push_gateway.register_channel(ChannelConfig(
    channel=Channel.SLACK,
    endpoint="https://hooks.slack.com/...",
    token="xoxb-...",
    rate_limit_per_min=20,
    enabled=True,
))
```

### Step 3: Send Direct Message
```python
push_gateway.send(PushMessage(
    title="Alert",
    body="Service X is down",
    channel=Channel.SLACK,
    priority=MessagePriority.HIGH,
))
```

### Step 4: Broadcast to Multiple Channels
```python
push_gateway.broadcast(
    title="Deploy Complete",
    body="Version 2.1 deployed successfully",
    channels=[Channel.SLACK, Channel.DINGTALK, Channel.EMAIL],
    priority=MessagePriority.NORMAL,
)
```

### Step 5: Topic Subscribe/Publish
```python
# Subscribe to topic
push_gateway.subscribe(topic="deploys", channels=[Channel.SLACK, Channel.DINGTALK])

# Publish to topic (delivers to all subscribers)
push_gateway.publish(topic="deploys", title="New Deploy", body="...", priority=NORMAL)
```

### Step 6: Monitor Delivery
- `push_gateway.get_history(channel, limit)` - Delivery history
- `push_gateway.get_status()` - Channel health and stats
- Check DeliveryReceipt: status (SENT/DELIVERED/FAILED/RATE_LIMITED), latency_ms

## Level 3 — Examples & Edge Cases

### Example 1: Slack Alert
**User:** "发一条Slack告警说服务挂了"
**Execution:**
1. send(PushMessage(title="Service Alert", body="...", channel=SLACK, priority=HIGH))

### Example 2: Multi-channel Broadcast
**User:** "部署完成后通知所有渠道"
**Execution:**
1. broadcast(title="Deploy OK", body="...", channels=[SLACK, DINGTALK, FEISHU, EMAIL])

### Example 3: Topic Subscription
**User:** "所有AI模型相关的消息都发到钉钉"
**Execution:**
1. subscribe(topic="ai_models", channels=[DINGTALK])
2. Later: publish(topic="ai_models", ...) auto-delivers to DingTalk

### Edge Case 1: Channel Not Configured
**Handling:** Ask user for channel config (endpoint, token), register_channel() before sending

### Edge Case 2: Rate Limited
**Handling:** PushGateway auto-delays with sliding window (60s), queued for next window, receipt shows RATE_LIMITED

### Edge Case 3: Delivery Failure
**Handling:** Auto-retry based on channel retry_count, receipt shows FAILED with error, check get_history() for diagnostics

### Edge Case 4: PushGateway Not Available
**Handling:** Fall back to console logging, inform user that push requires PushGateway initialization

## Tools Used
- `push_gateway.register_channel(config)` - Setup channels
- `push_gateway.send(message)` - Direct send
- `push_gateway.broadcast(title, body, channels)` - Multi-channel
- `push_gateway.subscribe/publish()` - Topic pub/sub
- `push_gateway.get_history/get_status()` - Monitor
- Channel enum: WEBHOOK, EMAIL, SLACK, DISCORD, TELEGRAM, WECHAT, DINGTALK, FEISHU, SMS, CONSOLE
