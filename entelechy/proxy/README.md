# Entelechy 托管模型代理（P0-1）

目标：用户装好客户端、不填任何 API Key，也能在 5 分钟内跑通第一次对话。
上游 Key、配额、限流都收在服务端，客户端只持有短期设备令牌。

## 快速启动

```bash
export ENTELECHY_PROXY_UPSTREAM_BASE_URL="https://ark.cn-beijing.volces.com/api/v3"
export ENTELECHY_PROXY_UPSTREAM_API_KEY="<平台侧上游 Key>"
export ENTELECHY_PROXY_UPSTREAM_MODEL="doubao-seed-2-1-pro"
export ENTELECHY_PROXY_DEVICE_SECRET="$(openssl rand -hex 32)"

python -m entelechy.proxy          # 监听 127.0.0.1:8787
# 或安装后：entelechy-proxy
```

冒烟测试：

```bash
curl -s localhost:8787/health

curl -s -X POST localhost:8787/v1/devices/register \
  -H 'Content-Type: application/json' \
  -d '{"device_id":"dev-demo-0001","platform":"macOS"}'
# => {"ok":true,"token":"v1.…","expires_at":…,"quota":{…}}

TOKEN='v1.…'
curl -s localhost:8787/v1/quota -H "Authorization: Bearer $TOKEN"

curl -s localhost:8787/v1/chat/completions \
  -H "Authorization: Bearer $TOKEN" \
  -H 'Content-Type: application/json' \
  -d '{"model":"entelechy-auto","messages":[{"role":"user","content":"你好"}]}'
```

## 端点

| 方法 | 路径 | 鉴权 | 说明 |
|---|---|---|---|
| GET | `/health` | 无 | 健康检查、上游是否配置 |
| GET | `/v1/models` | 无 | `entelechy-auto` 与上游模型 |
| POST | `/v1/devices/register` | 无（按 IP 限流） | 登记设备、发放试用额度与令牌 |
| GET | `/v1/quota` | Bearer | 剩余 token / 请求 / 到期时间 |
| POST | `/v1/chat/completions` | Bearer | OpenAI 兼容补全，支持 SSE 流式 |

## 环境变量

| 变量 | 默认 | 说明 |
|---|---|---|
| `ENTELECHY_PROXY_UPSTREAM_BASE_URL` | `https://api.openai.com/v1` | 上游 OpenAI 兼容地址 |
| `ENTELECHY_PROXY_UPSTREAM_API_KEY` | 空 | 为空时 `/chat/completions` 返回 503 |
| `ENTELECHY_PROXY_UPSTREAM_MODEL` | `gpt-5.5` | 客户端请求 `entelechy-auto` 时映射的模型 |
| `ENTELECHY_PROXY_DEVICE_SECRET` | 本地自动生成 | 设备令牌 HMAC 密钥，生产必须显式注入 |
| `ENTELECHY_PROXY_DB` | `~/.config/entelechy/proxy_quota.sqlite3` | 配额库 |
| `ENTELECHY_PROXY_TRIAL_DAYS` | `7` | 试用天数 |
| `ENTELECHY_PROXY_TRIAL_TOKENS` | `1000000` | 试用 token 上限 |
| `ENTELECHY_PROXY_TRIAL_REQUESTS` | `20` | 试用请求上限 |
| `ENTELECHY_PROXY_MAX_TOKENS` | `8192` | 单次 `max_tokens` 上限 |
| `ENTELECHY_PROXY_RPM` | `60` | 每设备每分钟请求数 |
| `ENTELECHY_PROXY_CONCURRENCY` | `2` | 每设备并发上限 |
| `ENTELECHY_PROXY_REGISTER_PER_HOUR` | `10` | 每 IP 每小时登记上限 |
| `ENTELECHY_PROXY_HOST` / `ENTELECHY_PROXY_PORT` | `127.0.0.1` / `8787` | 监听地址 |

客户端侧只需把 `ENTELECHY_PROXY_URL` 指向部署地址（默认 `http://127.0.0.1:8787/v1`），
然后在「设置 → Entelechy 托管（需自部署代理）」点一次启用。

## 设计说明

- **令牌**：`v1.<payload>.<hmac>`，payload 含设备 ID、到期时间、档位；服务端无状态校验，配额仍以 SQLite 为准。
- **额度**：按设备记账，token 与请求数双限额；调用失败也计一次请求，防止无限重试。
- **流式**：边转发边解析 `usage`，不缓存整条回答；上游忽略 `identity` 时按字节估算兜底。
- **安全边界**：只放行补全必需字段（`messages/tools/temperature/...`），拒绝 `n>1`，限制请求体大小与 `max_tokens`；上游 Key 永不下发客户端。
- **多实例**：SQLite 适合单实例/小规模；横向扩容时应换成共享存储（Postgres/Redis），令牌本身已无状态。

## 测试

```bash
.venv/bin/python -m pytest tests/test_llm_proxy.py -q
```

覆盖令牌签发/篡改/过期、配额幂等/限额/过期、注册→查询→非流式/流式转发、401/429。
