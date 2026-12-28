# Changelog

所有重要变更记录在本文件。格式参考 Keep a Changelog。

## [1.32.1] - 2026-12-28
### 修复模型鉴权失败（401）：路由/轻模型 profile 继承 provider base_url
- **根因**：`LLMConfig` 未显式提供 `base_url` 时保持 `None`；ModelRouter 的 profile（如 `deepseek-chat`）以 `LLMConfig(provider=..., model=...)` 构造，适配器回退到 `https://api.openai.com/v1`，使用 DeepSeek Key 请求 OpenAI 导致 HTTP 401「模型鉴权失败」。同时主配置被改回 `dots` 后，任务仍被路由到 `deepseek-chat` profile，问题必现。
- **修复**：
  - `LLMConfig` 新增 `base_url` 默认填充：未显式指定时按 `PROVIDER_PRESETS[provider]["base_url"]` 解析（`validate_default=True`），显式 `base_url` 保持不变。
  - `build_model_router` 为同 provider 的 profile 继承主配置的 `base_url` 与 `api_key`（跨 provider 时使用各自预设 base_url 与钥匙串 Key）；并调整顺序为先注册 `default` profile 再应用 `routing` 映射，使 `chat -> default` 能正确路由到主模型（deepseek-flash），light_profile 仍用于规划/摘要，同时保留自动降级链。
  - 新增 `tests/test_model_router_provider_urls.py`（3 项）：验证 deepseek/dots 预设 URL 填充、同 provider 自定义代理 URL 继承、`chat -> default` 路由与 fallback 链包含 `deepseek-chat`。
- **验证**：本机恢复主配置为 `deepseek/deepseek-flash`（`https://api.deepseek.com/v1`，Key 保存在钥匙串）并重启后端后，`/health` 显示 `provider=deepseek`、`/config/llm/test` 返回 `ok=true`、真实 `/task/stream` 探针任务（“只回复：pong”）成功输出 `pong`；1.32.1 构建安装后恢复 routing（chat→default，light_profile=deepseek-chat）并复测通过。

## [1.32.0] - 2026-12-28
### P1 全部完成：视觉 QA、PTC 代码模式、全路径工具包、审批 UX、观测预算与延迟优化
- **PPT/DOCX 渲染级视觉 QA**：新增 `entelechy/core/docx_render_audit.py`，对 DOCX 做几何/版式审计（页面与页边距有效性、图片超宽/超高、表格列宽溢出、显式分页符导致空白页风险、空文档、过小字号）并支持 LibreOffice→PDF→PNG / macOS QuickLook 渲染像素审计（`ENTELECHY_DOCX_RENDER=0` 可禁用）；`make_docx` 始终返回 `layout_audit`/`visual_audit` 与可行动 warnings（工具路径 `render_check=True`），`quality_rubric` 新增 DOCX `visual_render` 项，独立验证器 `layout_qa` 覆盖 DOCX。PPT/DOCX 渲染审计增加按路径+mtime+size 的进程内缓存，避免生成与 rubric 重复渲染。
- **PTC / 编程式工具调用（`ptc_run`）**：新增 `entelechy/tools/ptc.py` 与 `builtin_ptc_tools.py`，模型可提交受限 Python 脚本在一次调用中编排多个只读工具（`call(tool, **kwargs)` / `calls` / `print`，结果变量 `result`）。AST 白名单禁用 imports/open/eval/exec/compile/dunder/属性赋值/非白名单调用，内置步数预算、整体超时、最大调用数（默认 20）与结果/日志/stdout 截断；内层调用仅允许只读白名单工具并经过 executor 预检（拒绝写/进程/需确认工具，不弹审批）；`ptc_run` 加入 core profile 与 data/ppt/document/paper/research/general 任务包及工作流指导。
- **Harness v2 工具包扩展到全部执行路径**：CLI `NativeAgent`、`run_native_task`、原生子代理（当父上下文明 v2 时继承 task_type/pack 并尊重白名单）、后台任务 `NativeBackgroundAgent`、自动化 `NativeAgentAdapter` 与 `run_native_task_once` 均启用按任务工具包与工作流指导；新增 `tests/test_v2_pack_paths.py` 8 项离线测试。
- **审批 UX 升级（预览 / 批量 / IM 摘要提醒）**：新增 `core/approval_preview.py`，为待审批调用生成有界、脱敏的结构化预览（文件写入 unified diff、补丁、命令、外部地址、风险等级/原因与安全参数摘要；仅在工作区内读取旧文件做 diff）；`/approvals/pending` 与 SSE 授权事件携带 `preview`；新增本地限定的 `POST /approvals/batch`（最多 50 项、逐项结果、部分成功、重复/不存在分类错误、批处理 ID 写入审计事件并在每个受影响 run 上仅恢复调度一次）。前端审批卡显示风险徽标/摘要/彩色 diff，支持勾选、全选、批量允许/拒绝，并新增 `IM 提醒` 按钮；`POST /approvals/{id}/notify` 仅通过已绑定的非对话推送通道发送不含参数/密钥的摘要提醒，不提供远程批准（保持本地审批安全边界）；`ENTELECHY_APPROVAL_IM_NOTIFY=1` 可开启新待审批自动提醒。
- **可观测性仪表盘与预算护栏**：`CostTracker` 汇总/持久化修复为真正增量追加并支持缓存 token 字段（默认持久化到配置目录 `cost_usage.jsonl`，可用 `ENTELECHY_COST_PERSIST_PATH` 覆盖/关闭），`summary()` 新增缓存命中/未命中与命中率；新增 `core/observability_center.py` 与 `GET /observability/summary`（今日/累计成本与 token、缓存命中率、按模型/会话、预算状态、运行状态与最近运行、记分卡）；前端新增 `ObservabilitySummary` 卡片嵌入轨迹检查器（KPI、预算进度条、按模型、最近运行、预算编辑与刷新）。新增 `core/budget_guard.py`，配置新增 `daily_cost_usd` / `daily_token_limit` / `budget_action` (`warn`|`block`) / `budget_warn_ratio`，支持 `GET/POST /config/budget`（本地限定并持久化），runner `_budget_error` 在单 run 预算之外执行每日费用/Token 硬限制（block 时以 `budget_exceeded` 收敛并说明原因）。
- **研究与文档延迟优化**：`deep_research` 子问题并发从固定 3 提升到覆盖全部 facets（上限 4），搜索调用接入 TTL 缓存；`web_search` 多查询先合并去重 URL 再统一抓取并做同 URL in-flight 去重（避免重复页面抓取）；`reference_verify` 同步 HTTP 查询移入线程使并发核验真正重叠；`deep_research` 复用 `make_docx` 返回的 `reference_check` 避免重复参考文献核验；`process_document` 的同步解析与 `web_fetch` 的 DNS 校验移入线程池；PPT/DOCX 渲染审计结果缓存避免重复渲染。（均为机制性优化，未宣称未实测的固定提速百分比。）
- **测试**：新增 `tests/test_docx_render_audit.py`（21 项）、`tests/test_ptc_tools.py`（37 项）、`tests/test_v2_pack_paths.py`（8 项）、`tests/test_p1_latency.py`（8 项）、`tests/test_p1_approvals.py`（5 项）、`tests/test_p1_observability.py`（4 项）与前端 `ObservabilitySummary.test.tsx`（1 项）、`ActivityStream.test.tsx` 扩展（1 项）；更新工具数量/验证器检查集合/轨迹测试 mock 等健壮断言。后端全量 **2354 passed / 2 skipped**；前端 **37 文件 / 160 passed**；typecheck、lint、build、架构/测试质量/CSS/a11y 门禁与 bandit 通过。

## [1.31.3] - 2026-12-28
### P0 收口：提示缓存友好、DeepSeek 真实计费、审批减噪与工具错误可行动
- **缓存友好上下文（append-only 前缀）**：计划/契约/风格与预算上限固定在缓存前缀（`task_planner.plan_static_context` + `runner_metering.static_budget_context`），移除每轮变化的尾部动态 system 消息；里程碑状态随 `plan_update` 工具结果持久化到 transcript，预算告急/过半提醒仅在越线后附加到新工具结果末尾（`budget_alert_suffix`），使第 N 轮请求保持为第 N+1 轮请求的前缀。`plan_update` schema 仅在计划存在时暴露，计划创建后整轮稳定。
- **缓存与成本可观测**：`TokenMeter` 新增 `cache_hit_tokens`/`cache_miss_tokens`/`cache_stats`，支持 DeepSeek `prompt_cache_hit_tokens`/`prompt_cache_miss_tokens` 与 OpenAI `prompt_tokens_details.cached_tokens`，并按命中/未命中/输出分别计费；`run.progress` 事件新增 `cache_hit_tokens`/`cache_miss_tokens`/`cache_hit_rate`；`capability_bench` 与 `scorecard_report` 汇总缓存命中率（Markdown 报告包含 `Cache hit rate` 行）。
- **DeepSeek Flash 官方定价**：`cost_tracker` 加入 `deepseek-flash`/`deepseek-v4-flash` 的官方峰谷价（缓存命中/未命中输入与输出，UTC 周一至周五 01:00–04:00、06:00–10:00 为峰时），`record`/`record_from_usage` 支持缓存 token 输入并计算缓存感知成本；runner 在策略单价为 0 时自动按模型价目表计费，`cost_usd` 不再为 0（模型名未知时回退默认价目表）。
- **审批减噪（保留外部内容安全边界）**：本地工作区内置工具（如 `file_read`/`file_write`/`analyze_spreadsheet`/生成类工具）成功结果不再触发 `untrusted_content` 标记；外部/浏览器/MCP/记忆检索以及非内置自定义工具、失败结果仍会污染并触发确认；恢复运行（审批/暂停后）不再因“存在任意 tool 消息”一律污染，而是按 `tool_invocations` 重算（`core/tool_trust.py`），本地工具链恢复后不再重复弹审批。
- **工具错误可行动与 web_fetch 修复**：`SafeAsyncTransport` 对 `httpx.URL` 使用 `copy_with(host=pinned)` 保留路径/查询串、原 `Host` 头与 SNI（修复 `web_fetch` 报 `'URL' object has no attribute 'target'`）；`read_file` 对目录/不存在/越权路径返回清晰中文提示且不打印堆栈；`analyze_spreadsheet` 对工作区外文件返回相对路径提示。
- **真实模型冒烟（DeepSeek Flash，单任务）**：`data_inventory_report` 1.0 通过，50.7s，8 轮 / 8 次工具调用，81,693 tokens；**缓存命中率 86.1%**（61,824 / 71,792 prompt tokens），**成本 $0.015243**（此前为 0），**审批干预 0 次**；说明缓存命中率、计费与审批减噪在真实链路生效（30 任务合并基线为 1.31.2 历史结果，成本/缓存字段待后续整体重跑补齐，不在本版本伪称已重跑）。
- **测试**：新增 `tests/test_p0_harness.py`（前缀稳定性/缓存统计/峰谷定价/runner 计费/taint 边界/本地与外部工具集成/progress 缓存字段）、`tests/test_v1260_hardening.py` 增加 httpx 连接钉住回归、`tests/test_quality_bench_v2.py` 增加文件工具错误信息测试；更新代码代理测试为本地工具链不再冗余审批；后端全量 2271 passed / 2 skipped、前端 158 passed，门禁与本地发布验证通过。

## [1.31.2] - 2026-12-28
### 30 任务基线补全（30/30）与 PPT 布局修复
- DeepSeek 充值后复测 5 个失败任务 + `data_weekly_trend` 全部 1.0；合并完整 30 任务基线：**30/30 通过，平均分 1.0，dev/holdout 均 100%**，p50 85.2s / p95 224.3s，平均 53.4k tokens（结果保存 `benchmarks/results/quality_deepseek-v2-full30-final_20261228.*`）。
- 修复 `make_pptx` `compare` 布局在 `compare` 为 dict（`{"rows":[...]}` 或 `{"feature","a","b"}`）时 `KeyError: slice` 崩溃；新增回归测试。
- 文档 `docs/HARNESS_V2.md` 更新最终基线与成本说明。

## [1.31.1] - 2026-12-28
### Harness v2 基线补全：并发评测、错误处理与评分公平性
- **30 任务全量基线**：DeepSeek Flash + v2 实测 30 任务（20 dev / 10 holdout）：25/30 通过（83.3%），平均分 0.945，p50 84.5s / p95 224.3s；4 个失败为 DeepSeek 余额耗尽 HTTP 402（已确认余额 ¥0.49），1 个为评分器数字匹配问题。
- **并发评测**：`quality_eval.py --concurrency N` 支持并发执行；修复 `capability_bench` 全局 `FIXTURE_DIR` 并发竞态，改为按任务传入 fixture_dir。
- **错误处理**：LLM Adapter 对 HTTP 401/402/403 立即失败并给出明确中文提示（余额不足/鉴权失败），不再白白重试 4 次。
- **评分公平性**：`must_mention` 数字匹配忽略千分位逗号/空格；`_numbers` 支持“万/亿元”单位换算；`tests/test_quality_bench_v2.py` 覆盖。
- 结果：后端 2260+ 测试通过；4 个 402 失败任务待充值后重跑补全（其中 3 个产物检查实际为 1.0）。

## [1.31.0] - 2026-12-28
### Harness v2 第一批：DeepSeek Flash 接入、按任务工具包、工作流指导与 usage 修复
- **模型接入与路由**：本地接入 `deepseek-flash`（DeepSeek-V4.1-Flash，1,048,576 上下文 / 393,216 最大输出），API key 存本机钥匙串（不写仓库/配置）；主模型 `max_tokens` 提升至 32768；`deepseek-flash`/`deepseek-chat` 加入上下文窗口表（修复被误判为 8K 窗口截断的问题）；配置 `deepseek-chat` 作为规划/摘要轻模型 profile。
- **按任务动态工具包（Harness v2）**：新增 `entelechy/tools/task_packs.py`，按 data/ppt/document/paper/research/coding/app/general 仅暴露 6–12 个核心工具并压缩 schema（约 15.4k → 1.3k–2.2k tokens），保留 MCP/插件/自定义工具；`api_server` 主运行路径、`capability_bench.py` 与 `quality_eval` 自动启用，并追加领域工作流指导（PPT 版式/字数、数据对账、论文引用、编码测试闭环）。
- **流式 usage 修复**：`ReactStreamChunk.usage` 与 `AdapterModelGateway.complete_stream` 透传 usage，benchmark 正确记录 token；新增 `tests/test_harness_v2.py`。
- **真实模型冒烟**：DeepSeek Flash + v2 在 data/coding/ppt/document/data-holdout/research 6 个任务全部 1.0 通过；例如 data_sales 107.2s（旧 dots 基线 252.6s/0.833）、coding 46.1s、ppt 100.3s（12 页含 chart/table）、doc 128.1s、inventory holdout 35.8s、research 160.9s。详见 `docs/HARNESS_V2.md`。
- 说明：完整 30 任务基线、PPT 渲染级视觉 QA 与 PTC 代码模式留待下一批。

## [1.30.1] - 2026-12-28
### CI 三平台发布修复
- 修复 `AutomationsPanel` 模板折叠测试在 Linux CI 并发/异步渲染下的不稳定断言：点击后使用 `waitFor` 重新查询 toggle 与模板网格，等待 React 状态落定。
- 通过 `v1.30.0` 实测确认：Agent Eval Gate（`--mock` 离线桩）、后端 3.9–3.12 全量测试、前端 typecheck/test/lint/build 与 PyPI 构建均通过；Linux 桌面发布仅因此前端测试失败，修复后重新验证三平台安装包与签名更新产物。

## [1.30.0] - 2026-12-28
### 执行对标行动方案（P0/P1 第一批）：定位、30 任务评测基线、可观测闭环与可靠性
- **定位与 Hero Workflow（行动 1）**：新增 `docs/POSITIONING.md`（首批 ICP、核心楔子、Anti-scope、商业化假设与验证指标）；新增 `scripts/demo_hero_workflows.py` 与 3 个 15 分钟可验收工作流（本地经营数据复盘、本地代码修复测试闭环、本地资料研究与方案），映射到真实 benchmark 任务并支持 `--execute` 调用评测。
- **跨域评测基线扩容（E1/行动 3）**：5 个 quality suite 由 11 任务扩展至 **30 任务**（document/data/coding/research/ppt 各 6），其中 **10 个 holdout（33%）**；新增会议记录、发布说明、库存数据、离线研究资料等 fixtures；新增 `ground_truth_key` 检查与嵌套 fixture 复制支持；新增 `benchmarks/quality_eval.py`（全量/子集/split 运行、输出 scorecard 与 Markdown 报告）；`quality_eval --dry-run` 接入 CI 与发布门禁。
- **评测记分卡与成本/延迟/失败分类（E4/行动 4）**：新增 `benchmarks/scorecard_report.py`，汇总总通过率、按 domain 与 dev/holdout split 的通过率/平均分/p50/p95 耗时/成本/token/审批次数，统一失败分类（timeout、budget_limit、policy_approval、model_gateway、tool_execution、runtime_error、quality_gap、unknown），并输出失败任务与最慢任务 Top5；`capability_bench.py` 记录 split 与 failure_category。
- **可靠性加固（E3/行动 5）**：后台任务结果写回增加幂等守卫（同一 task 只写回一次）；新增 `tests/test_reliability_fault_injection.py` 覆盖超时自动重试与单次写回、暂停/恢复、依赖失败快速失败。
- **跨平台安全矩阵（E5）**：新增 `scripts/security_matrix.py`，探测 SSRF 字面量拦截（本机/整数/十六进制/元数据/私网/Unix 文件）、沙箱 backend/integrity 与核心安全测试套件；修复 CI 发现的 Linux bwrap 问题：`/tmp` tmpfs 覆盖后未重新只读绑定插件目录（`extra_read_paths`），现按路径追加 `--ro-bind` 并补回归测试。
- **CI 稳定与离线评测**：`entelechy eval` 新增 `--mock` 离线确定性桩（CI Agent Eval Gate 不再访问外部模型 API）；修复 `AutomationsPanel` 模板折叠测试在跨平台/并发下的不稳定断言。
- **说明**：本版本完成实验基础设施与 P0/P1 代码落地；30 任务真实模型全量基线（E1）、设计伙伴访谈/POC（E2）、全平台红队矩阵实跑（E5）需模型额度与真实用户参与，尚未产生对外数字。v1.29.0 公网 CI 实测暴露的 Linux bwrap/CI 问题已在本版本修复，后续以 `v1.30.0` 标签重新验证三平台产物与更新通道。

## [1.29.0] - 2026-12-27
### Phase 4：MCP 交互授权、插件沙箱、编排可视化、自动更新与隐私遥测
- **MCP 交互式 OAuth 2.1（PKCE）**：
  - 新增 `entelechy/tools/mcp_oauth.py`：S256 PKCE、state 绑定 10 分钟待处理流、授权码交换、refresh_token 自动续期、token 存储 `~/.config/entelechy/mcp_oauth_tokens.json`（权限 `0600`）；`MCPManager` 连接/调用前自动注入并刷新 Bearer 头。
  - 新增 `entelechy/api_mcp_oauth_routes.py`：`GET /mcp/servers/{name}/oauth/status`、`POST .../oauth/start|callback|refresh`，以及浏览器重定向目标 `GET /mcp/oauth/callback`（自动用 state 定位服务器、交换 token 并返回本地确认页）；全部变更端点仅限本机回环。
  - 前端能力配置 MCP 服务器卡片新增 OAuth 状态徽标、发起授权（外部浏览器打开）、授权链接展示、刷新授权状态与刷新令牌；配套中英文案与样式。
- **本地插件沙箱子进程化**：
  - 新增 `entelechy/core/plugin_worker.py`（纯标准库独立 worker，隔离 stdout，JSON 协议）与 `entelechy/core/plugin_sandbox.py`（最小环境变量白名单、工作区 cwd、超时、Seatbelt/bwrap OS 沙箱、按 `network:access` 权限放行网络）。
  - `PluginManager` 默认以沙箱 worker 加载插件（manifest `sandbox: false` 或环境变量 `ENTELECHY_PLUGIN_SANDBOX=0` 可显式关闭），保持 `ToolSpec` 契约（source、output_schema、path_fields、scopes）；PyInstaller spec 将 worker 作为数据文件打入冻结 sidecar，并支持冻结运行时路径解析。
- **子代理编排可视化**：
  - `BackgroundTask` 新增 `parent_task_id` / `root_task_id`，持久化到队列 payload 与 SQLite store，重启后保留；`spawn()` 校验父任务存在并自动推导根任务；`register_spawn_tool` 通过 `agent.background_task_id` 自动串联父子任务。
  - 任务中心按树形缩进渲染子任务，展示层级/子任务数/前置依赖，展开详情显示父任务与依赖；搜索时保留匹配节点的祖先链，并对循环引用做防御。
- **Tauri 自动更新通道**：
  - 接入 `tauri-plugin-updater`：Rust 新增 `check_native_update` / `install_native_update`（验签下载、安装并重启），`tauri.conf.json` 配置 GitHub `latest.json` 端点与 Minisign 公钥；设置→关于新增“立即更新”，原生通道不可用时回退到 GitHub Release 查询（仓库地址修正为 `JINGZE2026/entelechy`）。
  - `scripts/release.sh` 自动使用本地 `~/.config/entelechy/updater.key` 签名更新产物；GitHub 发布工作流启用 `includeUpdaterJson` 并上传 `.sig` 更新产物；签名私钥仅保存在本机与 Actions Secret（未入库）。新增 `docs/UPDATER.md`。
- **隐私门控崩溃/匿名质量遥测**：
  - 新增 `entelechy/core/telemetry.py` 与 `entelechy/api_telemetry_routes.py`：默认关闭、无网络上传、仅本地 `telemetry_events.jsonl`（`0600`，环形上限 200 条）；显式开启后生成匿名 UUID；崩溃/质量事件在入库前脱敏主目录、邮箱、Authorization/Token/API Key 等敏感内容；关闭开关立即清空缓冲并重置匿名标识。
  - API 未捕获异常处理器接入遥测钩子；前端 `ErrorBoundary` 仅在用户显式开启后上报脱敏崩溃；设置→服务与高级新增“隐私与诊断”卡片：开关、匿名标识、本地缓冲计数、最近事件、刷新与清空。`/telemetry/` 变更端点纳入本机回环白名单。
- **Windows / Linux 桌面 GA**：
  - 新增 `docs/PLATFORMS.md`（Windows NSIS/MSI、Linux `.deb` 支持矩阵、运行依赖、沙箱差异、已知限制与本地构建命令），发布工作流/README 同步说明；更新产物覆盖 macOS/Windows/Linux 并在 Draft Release 中附带更新说明。
- 测试与门禁：后端全量 **2238 passed / 2 skipped**；前端 **36 文件 / 158 项通过**（typecheck / lint / build 全绿）；新增 `tests/test_mcp_oauth.py`、`tests/test_plugin_sandbox.py`、`tests/test_task_orchestration.py`、`tests/test_telemetry.py` 及前端 `TaskCenterPanel` / `SettingsPanel` / `useUpdateCheck` / `McpActionCard` OAuth / `ErrorBoundary` 测试；`architecture_guard`、`test_quality_audit`、CSS bundle、`a11y_audit`、`eval_gate`、`bandit -lll` 全部通过，`cargo check` 通过。

## [1.28.0] - 2026-12-27
### Phase 3：任务质量推广、测试门禁升级与记忆产品化
- **四类任务 golden 套件**：新增 `benchmarks/document_quality_suite.json`、`data_quality_suite.json`、`coding_quality_suite.json`、`research_quality_suite.json` 及 `benchmarks/fixtures/quality_v1/` fixtures（项目 brief、销售数据 ground truth、可修复 coding_calc 小仓库）；连同既有 PPT 套件共 5 suites / 11 tasks。
- **质量套件门禁**：新增 `benchmarks/quality_suites.py`（域覆盖、任务 ID 全局唯一、checks 键合法性、fixtures 存在性校验），`benchmarks/eval_gate.py --check-quality-suites` 接入 CI agent-eval 与 `scripts/release.sh`；`benchmarks/capability_bench.py` 支持 `fixtures_dir`/目录 fixtures，并新增 document（docx 章节/字数/表格）与 coding（required_files、pytest 退出码、python probe）确定性评分。
- **测试/安全门禁**：修复全部 19 个 bandit high 发现（非安全哈希显式 `usedforsecurity=False`、tar 解压 `filter="data"` 与校验、pycryptodome 误报 nosec），CI 新增 blocking `bandit -r entelechy/ -lll`；覆盖率 `fail_under` 由 65 提升到 66（实测 66.70%）。
- **记忆产品化**：
  - `MemoryConfig.explicit_retention_days`（默认 90 天）；`ExplicitMemoryStore.purge_expired()` 彻底清理超过保留期的 tombstone 与过期记忆及版本记录。
  - 新端点：`DELETE /memory/explicit/{id}?hard=true`、`GET /memory/retention/policy`、`POST /memory/retention/cleanup`、`GET/POST /memory/projects/access`。
  - 前端新增 `ExplicitMemoryPane` 并接入记忆中心二级标签（经验记忆 / 显式记忆）：列表筛选、新增/编辑、删除与不可恢复的彻底删除二次确认、保留策略与立即清理、项目访问授权开关；配套 i18n 双语文案、CSS 与 API client。
- 测试：后端全量 **2224 passed / 2 skipped**（覆盖率 66.70%）；前端 **32 文件 / 150 项通过**；新增 `tests/test_quality_suites.py`、`tests/test_memory_product.py`、`client/src/components/ExplicitMemoryPane.test.tsx`。

## [1.27.1] - 2026-12-27
### Phase 2 收尾：legacy 深层调用方完成迁移
- 新增 `entelechy/core/native_agent.py`（NativeAgent）：以 RunStore + Executor + NativeAgentRunner 实现 CLI / Web UI / 子代理 / 网关所需的兼容接口（`run`、`run_with_tools`、`chat_stream`、`run_stream`、`_needs_tools`、planner、permissions、sandbox、tracer、gateway_registry、会话历史与检查点字段）。
- `main.py` CLI、`web_ui.py` Gradio、`core/subagent.py` 全部改用 NativeAgent / NativeAgentRunner，不再构造 `ReActAgent`。
- 新增 `entelechy/core/native_task.py` 单任务适配器，`swarm/orchestrator.py`、`core/agent_pool.py`、`core/container_agent.py`、`eval/memory_tasks.py` 迁移到 native kernel。
- 删除 `entelechy/legacy/compat.py` 兼容门面；`architecture_guard.py` 收紧为仅允许顶层公开导出引用 `legacy.agent`（`legacy_importers=2`、`compat_importers=0`），并新增 compat import ratchet。
- 测试：全量后端 **2218 passed / 2 skipped**；新增 NativeAgent 接口面与 native task 行为回归，`test_gap_5_6` 的 SubAgent 测试迁移到 NativeAgent。

## [1.27.0] - 2026-12-27
### Phase 2：架构偿还（巨型模块拆分、契约补齐、CSS 合并与测试瘦身）
- **`api_server.py` 按域拆分**：6009 行 → 2287 行，路由按域抽到 13 个 `api_*_routes.py` 模块（memory/evolution、sessions/history、config/LLM、fs/terminal、capabilities、runs/goals、task/permissions/index、browser/media/remote、gateway、code agent、automations/research、session persistence），在 `create_app` 原位置注册以保持 FastAPI 路由顺序；运行时辅助函数/状态在调用时注入，loopback 守卫保持运行时动态解析。
- **`tools/__init__.py` 按域拆分**：3579 行 → 177 行，10 个 `builtin_*_tools.py` 模块保持 116 个注册块顺序；新增 `tools/contract.py` 为全部 87 个内置工具补齐 `output_schema`、按 schema 自动推导 `path_fields`（显式覆盖优先）、`cancelable` 与只读工具并发安全谓词。
- **legacy 依赖收敛第一步**：新增唯一兼容入口 `entelechy/legacy/compat.py`，CLI/web_ui/subagent/container_agent/agent_pool/swarm/eval 不再直接 import `legacy.agent`；`architecture_guard.py` 改为 AST 精确禁止新的直接依赖（仅在 `__init__` 导出与 compat 门面放行）。
- **前端 CSS 合并**：25 层源片段迁至 `client/src/styles/layers/`，新增 `scripts/bundle_styles.py` 按原始 cascade 顺序生成并校验 9 个加载模块（`01-foundation.css` … `09-capability.css`）；`client/src/styles.css` 仅导入 9 个语义包，`--check` 接入 CI 与本地发布门禁；`a11y_audit.py` 与相关测试同步迁移。
- **静态守卫测试瘦身**：移除 24 个已由 CSS 打包校验、架构门禁与前端行为测试覆盖的历史纯静态文件；纯静态守卫文件 33 → 9，静态守卫文件 72 → 48，行为测试文件 143 → 144；新增 `tests/test_architecture_contracts.py` 断言 CSS 打包与门禁。前端 vitest 31 文件 / 147 项全绿。
- 说明：ReActAgent 运行时本体仍通过 `legacy/compat.py` 兼容门面保留，替换为 NativeAgentRunner 的逐调用方迁移留待后续阶段。

## [1.26.0] - 2026-12-27
### Phase 1：运行时统一、安全收尾与数据迁移
- **DNS rebinding 防护（连接固定）**（`security/network_policy.py`）：
  - 新增 `resolve_validated_ip()`、`SafeAsyncTransport` 与 `safe_async_client()`：解析一次域名、校验所有解析结果、将实际连接固定到已验证 IP，同时保留原始域名的 Host 头与 TLS SNI（`sni_hostname` 扩展）。
  - `web_fetch`、浏览器静态回退、`web_extract_structured` 静态回退全部改用 `safe_async_client`，重定向仍由 `safe_http_get` 逐跳校验。
- **原生浏览器逐跳导航守卫**（`client/src-tauri/src/lib.rs`、新增 `entelechy/api_security.py`）：
  - 新增 `GET /security/network-policy/check`，复用后端 `validate_url(resolve_dns=True)` 策略。
  - Rust 侧 `browser` 与 `ws-browser` 两个 WKWebView 挂载 `on_navigation`：初始导航、重定向、JS 跳转都会经过策略检查；回环/内网字面量（含整数/十六进制 IP、localhost、*.local 等）即使后端不可达也会本地拦截，其余情况在后端不可达时 fail-open。
- **IM 网关统一运行时**（新增 `scripts/install_gateway_runtime.sh`、`scripts/release.sh`）：
  - `com.entelechy.daemon` 改由独立 `~/.entelechy/gateway-venv` 运行，不再依赖开发仓库 `.venv`；脚本从当前工作树安装、校验版本一致、原子写入 LaunchAgent plist 并重启网关。
  - `release.sh` 安装阶段自动调用该脚本，使网关运行时随版本发布一起刷新。
  - 修复 `entelechy daemon --list` 列出网关后仍进入 10 秒重启循环的问题，现在一次性检查后直接退出。
- **SQLite 统一 schema 版本与迁移框架**（新增 `entelechy/core/db_migrations.py`）：
  - 按命名空间记录版本（`entelechy_schema_migrations`），迁移按序执行、幂等、失败不推进版本。
  - `SessionManager`（v4）、`EpisodicStore`（v1）、`ExplicitMemoryStore`（v1）接入；旧数据库首次启动自动补齐列并记录版本，历史数据保留。RunStore 沿用自身 `run_store_meta` 机制。
- 新增回归：`tests/test_v1260_hardening.py`（DNS 固定、重定向/重绑定、策略端点）与 `tests/test_db_migrations.py`（迁移顺序、幂等、失败回滚、旧库升级）。
- 说明：签名策略仍为 ad-hoc（Apple Developer ID 付费决策暂缓）；GitHub 远端与 CI 实际执行待 `gh auth login` 后完成。
- **远端仓库与 CI 实跑修复**：创建私有仓库并推送 `main` + `v1.26.0`；CI 测试矩阵固定在 `ubuntu-22.04`（Ubuntu 26.04 无 Python 3.9 安装包）、工作流补建 VSIX 供打包测试、Windows 依赖安装改用 bash；若干测试去除本机路径/本地产物/空闲 Docker 假设，确保干净克隆与多平台 CI 可复现。
- **CI 实测闭环**：覆盖率门槛按实际基线调为 65（后续随测试增长再上调）；Linux 桌面发布构建稳定产出 `.deb`（appimage 构建需联网拉取 linuxdeploy，CI 出现过 503）；修复模板开关前端测试的跨平台隔离问题。
- **Windows 冻结兼容**：`security/resource_limiter.py` 对 POSIX-only 的 `resource` 模块做条件导入并在 Windows 退化为直接执行 + 超时控制，修复 Windows sidecar 启动即崩溃；`pyproject.toml`/`requirements.txt` 补充 `aiohttp`、`matplotlib` 依赖。桌面发布工作流增加 `contents: write` 权限、按平台指定 bundle 目标、Linux 安装 `bubblewrap`、Intel macOS 改用 `macos-15-intel` 并移除未配置的空签名环境变量；Python 3.9 兼容修复 runner 模块级类型别名。

## [1.25.1] - 2026-12-27
### 安全与执行边界收口（剩余审计项）
- **SSRF 全面收紧**（`security/network_policy.py`、`tools/web_fetch.py`、`tools/browser.py`、`tools/web_enhanced.py`、`browser/worker.py`）：
  - `validate_url` 拦截整数/十六进制/八进制/简写 IPv4（`2130706433`、`0x7f000001`、`0177.0.0.1`、`127.1`）。
  - hard harness 与 web 抓取默认执行 DNS 解析校验；新增 `safe_http_get` 禁用自动重定向，逐跳重新校验（含 DNS），阻止公网跳转到回环/内网。
  - 浏览器静态回退、结构化提取回退、Playwright worker 的导航与每个请求（含重定向）均接入网络策略拦截。
- **FULL_AUTO 与不可信内容边界修复**（`core/execution_policy.py`、`core/runner.py`）：
  - FULL_AUTO 不再绕过 hard harness 的 `external_send` / `untrusted_content` 确认；普通工具仍自动执行。
  - 首轮任务只要注入了附件、情景/显式记忆上下文，就初始化为 `untrusted_content=true`，不再等工具调用后才生效。
- **PolicyFile 真正生效**（`core/permissions.py`、`core/execution_policy.py`）：
  - `denied_tools` 优先于 `allowed_tools` 和模式默认规则；`PolicyResolver` 按工具名执行 allow/deny。
  - 损坏 JSON、非对象 JSON 或非法模式时 `load_policy_file` 返回 `False` 并保留旧策略；移除无执行点的 `max_command_timeout` / `network_allowed` 死字段。
- **工具结果预算保持合法 JSON**（`core/result_budget.py`）：递归裁剪嵌套 dict/list/string，`warnings` 等保留键也不会无限膨胀；兜底返回带 `_truncated` 标记的合法 JSON 且严格满足预算。
- **路径与沙箱加固**（`core/path_guard.py`、`core/hard_harness.py`、`tools/computer_use.py`、`core/seatbelt.py`、`core/sandbox.py`）：
  - 不再把 `TMPDIR` 的父目录当作可写临时根。
  - `screen_capture(path=...)` 纳入工作区/临时目录写边界（HardHarness 与工具内双重校验）。
  - Seatbelt 状态改为真实应用约束 profile 并验证越界写被拒绝，不再只看 `sandbox-exec` 是否存在；`Sandbox.probe()` 复用同一探测。
- **任务预算不再静默抬高**（`tools/profiles.py`）：仅补齐缺失的 `max_iterations` / `max_tool_calls` / `auto_plan`，显式配置（包括较低预算或 `auto_plan=false`）原样保留。
- 新增 `tests/test_v1251_hardening.py` 覆盖上述行为。

### 架构与工程质量治理
- **巨型模块拆分第一步**：
  - 新增 `entelechy/api_artifacts.py`，从 `api_server.py` 抽出 artifact 预览/生成/编辑/导出/校验/验收路由（约 330 行）。
  - 新增 `entelechy/legacy/prompts.py`，从 `legacy/agent.py` 抽离人格常量与熵变体 Prompt 生成器（约 200 行），`legacy.agent` 保留兼容导入。
- **新增架构防膨胀门禁** `scripts/architecture_guard.py`：冻结大文件行数上限，禁止新增生产模块导入 legacy `ReActAgent`；CI 与 `scripts/release.sh` 都会运行。
- **新增测试质量门禁** `scripts/test_quality_audit.py`：统计行为测试与“读源码字符串/CSS”静态守卫测试，设置静态守卫数量上限与行为测试下限，防止测试虚胖；CI 与 `scripts/release.sh` 接入。
- **CI / 发布链路修复**：
  - `ci.yml` 增加 `v*` tag 触发，修复 tag 下 `build` 被跳过导致 PyPI 发布断链。
  - `release.yml` 安装完整后端/测试依赖（补齐 pandas/matplotlib/numpy/imageio-ffmpeg 等）并在打包前运行后端 pytest 与前端 vitest；macOS DMG fallback 传递 `TAURI_TARGET`。
  - `package_dmg.sh` 支持按 target triple 定位 `.app`、`ditto` 复制、整包签名/修复并 `codesign --verify --deep --strict`。
  - `build_backend.sh` 校验后端可执行文件签名；`release.sh` 构建后校验/修复 `.app` 签名、生成 DMG、停止进程失败即中止、在 `/Applications` 旁暂存校验后带回滚地原子替换，并在安装后再次验签。
  - `client/package.json` 的 `e2e:smoke` 改指向 `e2e/final_packaged_smoke.py`；`.gitignore` 忽略 `.entelechy/` 与 `extracted_*/`。
  - 修正 README / `client/BUILD_AND_DISTRIBUTE.md` / `AGENTS.md` 中过期的版本示例、单文件 sidecar、`externalBin`、旧测试数量等描述。

## [1.25.0] - 2026-12-26
### Phase 0：执行安全内核止血
- **FULL_AUTO / 项目允许 / AUTO_EDIT 审批语义修复**（`executor.py`、`runner.py`、`permissions.py`）：
  - Runner 不再在 `classify_call` 之后回退检查 `ToolSpec.requires_confirm`；FULL_AUTO 和项目允许的工具不再重复弹审批。
  - AUTO_EDIT 下 workspace 写入自动执行；process、network_write、external_send、desktop 仍要求确认。
  - 项目允许不再覆盖 hard harness 的 external_send / untrusted_content 确认。
- **项目允许改为按 workspace 隔离并持久化**（`workspace_trust.py`、`session_runtime.py`、`api_server.py`）：
  - 新 runtime 会恢复当前 workspace 的允许工具；不再遍历所有项目的 runtime。
- **`run_python_analysis` 沙箱化**（`document_gen.py`、`sandbox.py`、`seatbelt.py`、`sandbox_backend.py`）：
  - 数据分析子进程改走 OS 沙箱（Seatbelt/bwrap），无完整隔离时 fail-closed。
  - 环境变量改为白名单；`input_data` 限制在当前 workspace / generated 目录内；Seatbelt 显式允许读取 generated 工作区。
- **路径边界补强**（`data_viz.py`、`data_sql.py`、`hard_harness.py`）：
  - `make_chart` 的 `filename` / `data_path`、`duckdb_query` 的 `sources` 限制在当前 workspace。
  - `browser_interact` 修正为 `network_write`，PLAN 模式拒绝，AUTO_EDIT 下要求确认。
- **Phase 1 最小可靠性项**（`runner.py`、`approval_service.py`、`shell.py`、`sandbox.py`）：
  - 模型连接错误/408/429/5xx 等瞬时错误按 `model_call_retries` 重试；不可重试错误保持立即失败。
  - 审批请求默认 30 分钟 TTL（可用 `ENTELECHY_APPROVAL_TTL_SECONDS` 覆盖），超时后 fail-closed。
  - 无 OS 沙箱时 `shell_execute` 与 `Sandbox(SUBPROCESS)` 所有命令 fail-closed，不再降级为无隔离执行。
- **任务质量 Phase B 起点：Playbook / TaskBrief**（新增 `entelechy/playbooks/`）：
  - 为 PPT、文档、数据分析、论文、深度研究、开发提供阶段化 playbook。
  - 从用户任务自动推导页数、指定章节、关键数字和源文件，注入 runner prompt；PPT 先作为标杆。
  - TaskBrief 持久化为 `run.task_brief` 事件（含 playbook 类型与约束）；PPT rubric 增加“指定章节/关键数字”检查。
  - 新增 `TaskWorkspace`：brief、质量验证报告、交付 manifest 写入 `<workspace>/.entelechy/tasks/<run_id>/`。
  - `quality_rubric` 新增 `document` 与 `coding` 任务类型：文档检查结构/章节/字数/表格/引用；开发复用 app 冒烟并增加测试运行检查。
- **Phase 1：PolicyResolver 单一策略入口**（新增 `entelechy/core/execution_policy.py`）：
  - 将 effect → ActionType、HardHarness、PermissionManager、FULL_AUTO/AUTO_EDIT 的确认判断收敛到 `PolicyResolver.resolve()`。
  - `Executor.classify_call` 只消费 `PolicyDecision`，不再自己维护分类逻辑。
- **Phase 1：Kernel PolicyPort 与运行时提示词事实**：
  - `KernelServices` 新增可选 `policy_resolver`，`build_kernel_services` 会从 Executor 自动装配；`create_runner` 透传。
  - runner prompt 注入当前权限模式、工作区信任状态、真实 sandbox backend/integrity，避免模型看到与实际执行不一致的约束。
- **Phase 1：one-shot 审批语义修正**：
  - `PermissionManager.check()` 保持纯预检，不再消费 one-shot 规则；Executor 仅在最终 dispatch 前消费，避免预检/复核提前吃掉授权。
- **Phase 1：取消传播与工具契约字段**：
  - Runner 在工具执行期间监听 durable run 的 cancel_requested，并传入 `cancel_event`；`shell_execute` 被取消时终止子进程并返回 `cancelled: true`。
  - Runner 将取消的工具调用标为 `tool_cancelled`，随后把 run 正常收口为 `cancelled`，不再等长命令自然结束。
  - `ToolSpec` 新增 `output_schema`、`path_fields`、`cancelable`、`is_concurrency_safe` 字段，为后续工具契约迁移提供兼容入口。
- **Phase 1：SandboxPort 行为契约与路径字段接线**：
  - `Sandbox` 新增真实 `probe()`（实际应用最小 Seatbelt/bwrap profile）和 `confine(argv, workspace, allow_network)`。
  - `SandboxPort` 与 `KernelServices` 校验要求 probe/confine/isolation_report。
  - 关键工具补 `path_fields`；HardHarness 按 spec 的 path_fields 收集参数，不再只靠全局 key 白名单。
- **Phase 2：上下文压缩配对与辅助模型计量**：
  - `ContextCompressor` 按完整 assistant(tool_calls)+tool 结果单元切分，不再产生孤立 tool 消息；压缩保留 tool 消息配对。
  - 规划（task_planner）与 rubric LLM 评审支持 `on_usage` 回调，Runner 把它们的 token/cost 纳入预算。
- **Phase 2：记忆隔离、FTS 与真实遗忘**：
  - EpisodicStore.search/get_reflections 支持 project 过滤；语义检索结果也按 project 过滤；build_layered_memory 传递当前 project。
  - FTS 查询转义为安全 token 表达式，文件名标点不再触发 syntax error。
  - memory_remember 拒绝跨项目写入；memory_forget 按 id 校验所有权，并新增 `hard=true` 真正 purge 版本记录。
- **Phase 2：Spill 与压缩审计信息**：
  - 大工具结果超过 token budget 时，完整内容写入 `<workspace>/.entelechy/spill/...`（0600、排他创建），模型消息保留截断预览和可读取路径。
  - `run.context_compressed` 事件补充压缩比、保留事实数、shadowed message 数和阈值。
- **Phase 2：PromptAssembler**：
  - 新增 `PromptSection` / `PromptAssembler`：按 order/name 排序、支持 callable section、跳过空 section。
  - runner prompt 拆为 `runner_base`、`runtime_constraints`、`task_playbook` 三个 section，后续可按需扩展。
- **Phase 2：压缩生命周期事件**：
  - `run.compaction_started` → `run.context_compressed`（summary）→ `run.compaction_finished` 持久化，失败/未缩减也有 `ok=false` 记录。
- **Phase 2：TokenMeter 独立抽象**：
  - 新增 `entelechy/core/token_meter.py`，统一记录 input/output/total、cost、estimate_error 与预算错误；Runner 的 `_tokens/_cost_usd/_budget_error` 委托给它。
- **Phase 3：scoped registry / 可继续子代理 / Prompt scopes / QualityGate**：
  - `ToolRegistry.scoped(allowed)` 返回 `ScopedToolRegistry`；子代理 AllowlistExecutor 使用 scoped 视图。
  - `run_subagent` 返回 `handle_id`；`delegate_task(handle_id=..., task=...)` / `continue_subagent` 可继续同一子代理并保留历史。
  - `PromptSection` 支持 `scope`，`PromptAssembler.render(scope=...)` 可按 agent 作用域渲染。
  - 新增独立 `QualityGate` / `RepairLoop`；Runner 改用它们执行 rubric 与修复反馈。
  - 新增 `benchmarks/ppt_quality_suite.json`（3 个 PPT lighthouse 任务）。
- 新增 `tests/test_phase0_safety_kernel.py` 执行级回归测试。
- 新增 `tests/test_phase1_reliability.py` 重试/审批 TTL/无沙箱 fail-closed 回归测试。
- 新增 `tests/test_playbooks.py` Playbook/TaskBrief 回归测试。

## [1.24.2] - 2026-12-25
### 执行顺畅度与 PPT 产出质量修复
- **完全自主仍弹审批**（`executor.py`、`permissions.py`、`api_server.py`、`runner.py`）：
  - 切换权限模式时同步更新所有原生会话运行时（此前只更新旧 Agent 池，界面显示「完全自主」但实际会话仍按旧模式审批）。
  - 「完全自主」下工具确认标记、不可信内容与外部发送确认自动放行；硬性安全拒绝（危险命令、路径守卫、权限拒绝）仍生效。
  - 「本项目总是允许」同步写入原生运行时，并按工具放行后续调用；不再只对旧 Agent 生效。
- **新标签页输入网址新建标签**（`useWorkspaceTabs.ts`、`App.tsx`）：
  - 新增 `openTabInPlace`：在空白新标签页输入网址、或智能体打开网页时原地把当前新标签页转为网页标签；若同 URL 网页标签已存在则聚焦已有标签并移除空白页。
- **PPT 生成更快更现代**（`document_gen.py`、`runner.py`、`runner_prompt.py`）：
  - 中文统一写入 `a:ea` 字体（macOS 用 PingFang SC，其它平台用 Microsoft YaHei），修复仅设置 latin 导致中文回退成宋体的问题。
  - 卡片页用两位序号徽标替代 emoji 图标；引用页自动去除重复引号与破折号（`““…””`、`— ——作者`）。
  - PPT 任务跳过额外规划模型调用；检索提示改为仅在需要数据时检索 1–2 次，通用主题可直接成稿；明确 warnings 仅作参考，避免为轻微版式提示反复整份重写。

## [1.24.1] - 2026-12-25
### 能力中心细节修正：已安装图标改为白底双色矢量磁贴 + 搜索框/标题对齐修复
- **已安装页图标重做**（新增 `capabilityGlyphs.tsx`、`capabilityShared.tsx`、`25-capability.css`）：
  - 撤销 1.24.0 的彩色渐变磁贴，改为对齐 DSH 的白色圆角磁贴（44px、细描边、柔光投影、暗色自适应）+ 手绘双色矢量图标（24 组：工具集/浏览器/电脑/MCP/网关/技能/核心/办公/代码/网页/实验/管理/分层/演示/表格/文档/数据/图片/视频/日历/通知/智能体/模型/对话），色彩克制、辨识度更高。
- **头部对齐与交互**（`25-capability.css`、`SkillsPanel.tsx`）：
  - 修复 `.capability-hub__title` 继承 `align-items: center` 导致的标题与副标题错位，改为左对齐。
  - 「添加插件」去掉下拉箭头与菜单，改为单一黑色主按钮，点击直达技能市场并聚焦搜索；同步更新 `SkillsPanel.test.tsx`。
- **搜索栏修复**（`25-capability.css`）：
  - 13-panels 的 `.view-host input` 规则（含三个 `:not`）权重高于能力中心输入框，导致市场/已安装搜索框内外双框、input 溢出；追加高权重复位规则，统一为单层圆角边框并修正高度。
  - 「热门精选」横滑隐藏原生滚动条；头部聚焦环改为中性浅灰。

## [1.24.0] - 2026-12-25
### 能力中心打磨：已安装页图标质感升级 + 技能市场直连 SkillHub 公共生态（300 个）
- **已安装页图标质感重构**（`capabilityShared.tsx`、`SkillsPanel.tsx`、`CapabilityConfigTab.tsx`、`25-capability.css`）：
  - 新增 `CapabilityIcon` 渐变圆角磁贴：9 组渐变色调（蓝/青/紫/琥珀/翡翠/靛/玫红/青绿/石板灰）+ 白色图标 + 顶部高光与底部内阴影 + 同色柔光投影，42px 磁贴 / 21px 图标，悬停轻微上浮。
  - 新增 `itemVisual()` 语义映射：工具集各 profile 区分图标与色调节奏（核心/办公/代码/网页/电脑/实验/管理/全部），技能按名称语义匹配（演示/表格/文档/视频/图片/数据/代码/网页/研究/排期/通知/审批等），网关渠道按渠道着色，不再整页同色同图标。
- **技能市场**（`CapabilityMarketTab.tsx`、`SkillsPanel.tsx`、`strings.ts`）：
  - 「能力市场」更名为「技能市场」；移除市场内的「发现 / 本地技能 / 消息网关」子标签，只保留 SkillHub 技能发现；头部「添加插件 ▾」中的「连接消息网关」直接跳转消息网关页。
  - 顶部标题/文案改为 SkillHub 公共目录说明，保留圆角搜索、分类 chips、热门精选横滑、三列卡片与骨架屏/暗色适配。
- **公共目录扩容到 300**（`entelechy/market/skillhub_client.py`、`entelechy/capabilities.py`）：
  - 新增 `SKILLHUB_PUBLIC_SEEDS` 与 `merge_public_catalog()`：公开搜索单页上限 60，通过 16 组宽泛关键词并发抓取并按轮询去重合并（实测汇总 847 个唯一技能），接口 `limit` 上限提升到 300，前端默认加载 300 个；分类计数与筛选基于完整目录。
  - 新增轮询去重单测；`SkillsPanel.test.tsx` 更新为技能市场与 300 条加载断言。

## [1.23.0] - 2026-12-25
### 能力中心高端质感重做：对齐 DSH 插件页 + 技能市场直连 SkillHub 公共目录（免 Key）
- **移除入口**（`Sidebar.tsx`）：删除侧边栏「工作台」与「更多 → 轨迹检查」；`Sidebar.test.tsx` 与守卫测试同步更新。
- **后端免 Key 直连 SkillHub 公共目录**（`entelechy/market/skillhub_client.py`、`entelechy/capabilities.py`、`entelechy/skills/marketplace.py`、`entelechy/api_server.py`）：
  - `SkillHubClient.search_public(query, limit)` 走 `https://api.skillhub.cn/api/v1/search`（空 query 返回热门列表，无需登录/Key），解析真实图标、作者/发布者与认证、版本、namespace/canonical、来源、下载量、星标、标签、主页、更新时间等；`/capabilities/market` 新增 `categories` 官方 12 分类映射与扩展远程字段。
  - 内置 `download_skill_zip` + `extract_skill_zip`（安全解压）；`marketplace.install(slug, meta)` 优先按 `namespace + version` 从 `/api/v1/download` 直链下载安装并登记注册表，失败回退 SkillHub CLI；`/skills/market/install` 接收 `namespace/version/name`。
  - `tests/test_capabilities.py` 改为公共目录用例（免 Key 返回真实目录、分类标签、installed 标记、上游失败降级、端点守卫）。
- **能力中心视觉重做（高端极简 · 对齐 DSH）**（`25-capability.css` 全量重写、`CapabilityMarketTab.tsx` 重写、`SkillsPanel.tsx`）：
  - 白底画布、左对齐内容列（max-width 960）；20px 标题 + 13px 说明；浅灰「刷新」+ 黑色分体「添加插件 ▾」（菜单：浏览能力市场 / 连接消息网关）；分段控件标签。
  - 已安装页：扁平列表行 + 白底细描边彩色图标磁贴、`已覆盖/已启用` 等克制徽标、白底两列开放式配置面板（保存按钮禁用灰）、能力清单分组与明细。
  - 能力市场：去掉 API Key 门槛，默认即展示真实 SkillHub 生态——圆角搜索框（防抖/清空/加载）、官方分类计数 chips（可展开）、横向「热门精选」卡片条、三列「为你推荐」卡片（真实图标或浅色 monogram 磁贴、作者头像/认证、`v版本 · ↓下载 · ★星标`、描述、标签、安装/已安装/外链）、骨架屏与暗色适配；本地技能与消息网关页同步为新卡片语言；修复跨 namespace 同 slug 的 React key 冲突。
  - `SkillsPanel.test.tsx` 市场用例更新为免 Key 真实目录、带 namespace/version 安装、分类筛选与本地/网关流程。

## [1.22.0] - 2026-12-25
### 能力中心对标 DSH 插件页重做：扁平行 + 分段标签 + 能力市场卡片流
- **样式层修复**：`25-capability.css` 全量重写并统一加 `html[data-theme][data-theme]` 前缀，压过 06/09/10/13 里遗留的 `html[data-theme] .capability-*` 高权重规则（此前新样式被旧卡片/边框/下划线规则覆盖，页面仍显旧）。
- **头部与导航**（`SkillsPanel.tsx`）：纯白画布、左对齐内容列（max-width 1120）；24px 标题「能力中心」+ 13px 副标题「安装、启用和配置能力 ⓘ」；右上浅灰药丸「刷新」+ 黑色主按钮「添加插件」（点击切到市场并聚焦搜索）；下方灰底分段控件（轨道圆角 12、白色选中块带阴影）：`已安装 | 能力市场` 两个 tab。
- **已安装 tab**：分区「内置能力配置」（工具集 / 浏览器策略，默认折叠的扁平行，展开为浅灰圆角面板两列字段）；分区「扩展与接入」（电脑操控 / MCP 服务器 / 消息网关 / 技能市场，行右侧带状态摘要：未授权/已授权、N 个服务器、已绑定 x/y、N 个技能，点击展开操作区）；随后同页「已安装的能力」：总数 + 已启用/失败徽标、搜索框（Esc 清空）、可按类型筛选的计数 chips（全部/工具集/技能/连接器/本机能力）、分组扁平行（40px 彩色渐变图标磁贴 + 标题/描述 + 类型 + 状态点 + 展开明细）。
- **能力市场 tab**（`CapabilityMarketTab.tsx`）：标题行「能力市场 + 一句话说明」，右侧 SkillHub 连接状态 / 生态外链；下划线子标签 `发现 | 本地技能 | 消息网关`；发现页含 44px 搜索框（防抖 + 清空 + 加载态）、分类计数 chips（全部/各分类）、SkillHub Key 连接面板（未绑定时）或远程技能 3 列卡片网格（monogram 渐变磁贴、作者、描述、分类/下载/星标、标签、安装/已安装/外链）；未绑定 Key 时发现页直接展示内置与本地技能卡片（真实数据）；本地技能页 3 列卡片（来源/版本、分类、提示词脚本标记、触发词、运行、卸载确认）；消息网关页 5 张渠道卡片（分组、绑定徽标、启停状态、测试、去配置）。
- **i18n**：新增约 25 条中英文键（`cap.subtitleLine`、`cap.head.refresh`、`cap.tab.installed`、`cap.cfg.section`、`cap.act.*.summary`、`cap.inv.sectionTitle`、`cap.inv.filter.*`、`cap.market.lead/tab.*/section*/resultsCount/clearSearch/sourceLink/subAria` 等）；`cap.head.install` 改为「添加插件」。
- **测试**：`SkillsPanel.test.tsx` 按新信息架构重写（18 条）：两 tab 切换、配置行展开/保存/冲突/校验/重试、清单分组/类型筛选/搜索 Esc/明细展开、动作行展开后的 MCP/网关/技能/电脑操控流程、市场发现页连接引导/Key 保存与安装/搜索分类/断开、本地技能运行与卸载确认、消息网关测试与去配置。

## [1.21.0] - 2026-12-25
### 能力中心对标插件商店升级：新增「能力市场」+ 视觉重做
- **后端**（`entelechy/capabilities.py` + `api_server.py`）：
  - `GET /capabilities/market?query=&limit=`：返回本地技能（内置/用户/已安装，含版本、触发词、分类）+ SkillHub 社区技能（配置 API Key 后走 `SkillHubClient.search/catalog`，按本地 name/remote_slug 标 `installed`）；未绑定 key 返回 `configured:false` + `note:"skillhub_key_missing"`；SkillHub 异常/超时（8s）降级写入 `note/errors`，不拖垮本地列表。
  - `POST /capabilities/market/key`：`{api_key}` 校验（>512 → 400）并写入 `~/.skillhub/config.json`（0600），非空时实际请求 SkillHub `catalog(limit=1)` 校验返回 `valid/note`；空字符串清除绑定；接口加入 local-only 变更守卫。
- **前端**：
  - `SkillsPanel.tsx` 升级为「能力配置 / 能力列表 / 能力市场」三视图：头部 logo 磁贴 + 大标题 + 副标题、右上「安装技能」主按钮与按视图刷新的刷新按钮；药丸分段 tab；能力列表新增工具集/技能/连接器/本机能力计数 chips。
  - 新增 `CapabilityMarketTab.tsx`：未绑定 key 时展示 SkillHub 连接引导卡（输入 Key / 保存并连接 / 获取 API Key 外链）；已绑定展示连接状态、Key 指纹提示与断开连接；社区技能搜索（420ms 防抖）、分类 chips 筛选、卡片网格（monogram 色块图标、作者·分类、描述、标签、下载/星标、安装/已安装/外链）；本地技能网格（来源、版本、触发词、分类、运行、卸载带确认弹窗）；消息网关渠道卡片（绑定状态、测试、去配置）；加载/错误/重试/空态齐全。
  - `25-capability.css` 全量重设计：40px 彩色图标磁贴（profile 蓝 / browser 青 / computer 紫 / mcp 橙 / gateway 绿 / skill 品红 + 6 档 monogram 色），卡片圆角 16px、标题 20–22px、正文 13–13.5px、输入框 40px 高、配置字段两列网格（textarea 跨列）、动作卡分区标题，亮/暗主题均适配；新增约 60 条中英文 i18n 键。
- **测试**：`tests/test_capabilities.py` 新增 `TestCapabilityMarket` 5 条（缺 key 降级、key 存取与 0600 权限、远程搜索 installed 标记、SkillHub 异常降级、API 200/400/local-only）；`SkillsPanel.test.tsx` 扩充到 17 条（市场引导、Key 保存后远程列表与安装、搜索/分类筛选/断开、运行与卸载确认）。

## [1.20.0] - 2026-12-25
### 能力中心重做（对标 Harness 插件模块）：能力配置 + 能力列表双视图，全部接入真实后端
- **后端**（`entelechy/capabilities.py` 新增 + `api_server.py` 接线）：
  - `GET /capabilities/config`：返回 `revision`、`writable` 与 `tools` / `browser` 两个配置命名空间的字段元数据（label_key/hint_key/options/min/max/step）、当前值、默认值、已覆盖标记。
  - `POST /capabilities/config`：`{namespace, patch, revision}` 校验并写盘（config.json 去除 api_key、0600；浏览器策略复用 `save_browser_policy`）；revision 不一致返回 409 `{code:"conflict", detail:"设置已在其他位置更新。请放弃修改后重试。"}`；非法值 400；写盘失败 500；已加入 local-only 变更守卫。
  - `GET /capabilities/inventory`：聚合真实工具集 profile（core/office/coding/web/computer/experimental/admin/all）、技能、MCP、消息网关、浏览器中继、电脑操控；输出分组（任务能力/全局能力）、启用/条件启用/停用/失败状态、禁用条件、配置与运行状态、工具/触发词明细；单一来源异常只记入 `group.errors`，不影响整体返回。
  - 持久化逻辑抽出 `capabilities.persist_config`，`api_server._persist_config` 改为委托。
- **前端**（`SkillsPanel.tsx` 内部重写为 `CapabilityCenter`，新增 `CapabilityConfigTab.tsx` / `CapabilityActions.tsx` / `capabilityShared.tsx` / `25-capability.css`）：
  - 「能力配置」：可展开卡片、字段暂存草稿、已覆盖徽标、未保存标记、单字段恢复默认 / 整组恢复默认 / 放弃修改 / 保存（保存中/已保存/失败状态），数值范围本地预校验，409 冲突保留草稿并提示重新加载，只读态与加载/空态/重试。
  - 真实动作卡：电脑操控（权限状态 + 请求权限 / 打开系统设置）、MCP 服务器（增删刷新，删除带确认弹窗）、消息网关（渠道绑定状态 + 连接测试 + 去配置）、技能市场（本地技能运行/卸载 + 远程检索/安装）。
  - 「能力列表」：分组卡片 + 搜索（Esc 清空）+ 计数摘要 + 启/停/条件启用/失败标签，展开查看完整模块名、来源、禁用条件、配置状态、运行状态及工具/触发词/路径等明细；加载、空态、无匹配、失败重试齐全。
  - 移除写死的插件 / 伙伴演示数据与分类；新增中英文 i18n 键约 200 条。
- **测试**：新增 `tests/test_capabilities.py`（25 条：配置快照、保存持久化、revision 冲突、非法 patch、浏览器策略、inventory 合并/默认 profile 切换/故障隔离、API 200/409/400、local-only 守卫）；重写 `client/src/components/SkillsPanel.test.tsx`（13 条覆盖配置草稿/保存/冲突/校验/重试、清单分组/展开/搜索/Esc/错误重试、MCP/网关/技能/电脑操控动作卡）。

## [1.19.3] - 2026-12-25
### computer use 修复：computer profile 在运行链路真正生效
- 修复 `_ensure_run_task` 中硬编码允许 profile 集合缺少 `computer`/`experimental` 的问题：抽出 `_apply_run_tool_profile` 并改用 `VALID_PROFILES`；任务按意图选中 `computer` 或显式 `tool_profile="computer"` 时，运行器真正向模型暴露 12 个电脑操作工具（此前回落 `core`，模型看不到这些工具、无法调用）。
- `config.py` 的 `default_profile` 允许 `computer`；`runner_prompt.py` 增加 computer profile 提示（先查权限、截图坐标按逻辑点 1:1）。
- 实测（1.19.2 安装版 + admin profile）：`window_list` 返回 4 个窗口及逻辑点 bounds（无屏幕录制权限时标题为空）；`ui_inspect` 读取 Edge 界面元素树成功（AXApplication/AXWindow 等 6 项，含标题与 bounds）。
- 测试：`test_computer_use.py` 新增 `_apply_run_tool_profile` 守卫（computer 生效、非法 profile 保持 core）。

## [1.19.2] - 2026-12-25
### computer use 授权引导修复：辅助功能登记
- `request_accessibility_permission` 先真实发起一次 AX 请求（`_ax_probe_registration`：系统级 `AXFocusedApplication` 读取），让 macOS 把后端进程 `entelechy-backend` 真正登记进「辅助功能 / 系统与App保护覆盖」授权列表并触发系统提示；仅查询 `AXIsProcessTrusted` 不会登记（此前只勾选 Entelechy 桌面应用无法覆盖后端守护进程）。
- 测试：新增 `_ax_probe_registration` 守卫测试。

## [1.19.1] - 2026-12-25
### computer use 授权引导（屏幕录制 / 辅助功能）
- `computer_use_status(prompt=true)` 与 `POST /computer/request-permissions`：从后端进程触发 macOS「屏幕录制」（`CGRequestScreenCaptureAccess`）与「辅助功能」（`AXIsProcessTrustedWithOptions` + `kAXTrustedCheckOptionPrompt`）系统授权弹窗，自动把后端加入 系统设置 对应授权列表；`open_settings=true` 同时打开两个隐私面板（`open_privacy_settings`）。
- 新增 `request_permissions / request_screen_recording_permission / request_accessibility_permission / open_privacy_settings`；macOS 仍需用户本人在系统弹窗/设置里确认开关（系统限制，无法由程序代勾）。
- 测试：`tests/test_computer_use.py` 新增 5 条授权引导守卫（提示状态、非 macOS、打开设置、status prompt 合并、API 端点）。

## [1.19.0] - 2026-12-25
### computer use 能力升级（逻辑点截图 · 拖拽 · 窗口/界面元素树 · computer profile）· 前端默认项目显示「默认」
- **屏幕捕获升级**（`entelechy/tools/computer_use.py`）：
  - 修复 Retina 坐标错位：截屏后统一缩放到逻辑点分辨率（`width/height` 与 `mouse_click` 坐标 1:1），保留 `pixel_width/pixel_height/scale`；同时返回显示器列表、前台应用与光标位置。
  - 默认落盘 generated 目录并返回 `screenshot_url`（`/generated/...`），支持 `region`（逻辑点 `WxH+X+Y`）。
- **新增能力**：
  - `window_list`：CGWindowListCopyWindowInfo 返回屏幕窗口（应用/标题/pid/逻辑点 bounds），支持按应用过滤与 `include_all`。
  - `ui_inspect`：通过 macOS Accessibility API（ctypes）读取前台/指定 pid 的界面元素树（role/title/value/description/bounds/enabled/focused，按 index 编号，支持 query 过滤与截断标记）。
  - `ui_action`：按 `ui_inspect` 的 index 执行 press / focus / set_value（AXPress / AXFocused / AXValue）。
  - `mouse_drag`：平滑拖拽（按下 → 插值拖拽 → 松开），支持左右键与时长。
  - `keyboard_type` 新增 `method=auto|type|paste`：长文本/非 ASCII 自动走剪贴板粘贴（pbcopy + cmd+v）并恢复原剪贴板；Unicode 输入支持 UTF-16 代理对；`mouse_scroll` 支持横向 `delta_x`；`keyboard_hotkey` 扩充键码（capslock/forwarddelete/f13-f20 等）。
  - `computer_use_status` 扩展：显示器尺寸/缩放、前台应用、光标、`ax_trusted`；新增 `GET /computer/status`（锁屏/后台时显示器列表为空则回退主显示器）。
- **工具面与 profile**：新增 `computer` profile（12 个电脑操作工具，叠加 core，不常驻 core），按任务意图（截屏/鼠标/键盘/点击/系统设置/访达等）自动升级，也可 `tool_profile="computer"` 显式启用；注册表 87 个（+4）。
- **前端**：
  - 步骤流新增 computer 工具人话映射与「操作电脑」分组；新增 `ComputerToolCard` 内联展示电脑截图、窗口列表与界面元素（index/role/title/bounds）。
  - 项目显示统一：后端默认项目 id `default` 在顶栏、侧栏、项目菜单、对话标题、记忆卡片中统一显示为「默认」（英文界面 Default），新增 `projectLabel` 工具函数。
- **测试**：`tests/test_computer_use.py` 新增截图缩放/区域校验、拖拽事件序列、剪贴板粘贴与恢复、窗口过滤、ui_inspect 权限/过滤/index、ui_action 守卫与分发、computer profile 意图选择与 API 状态端点；更新工具计数守卫（83→87）；Vitest 新增 `projectLabel.test.ts`、`ComputerToolCard.test.tsx`，扩充 `activity.test.ts` 与 `Sidebar.test.tsx`（default → 默认 显示守卫）。

## [1.18.0] - 2026-12-25
### P1-4 前端中继：Agent 直接操作桌面 WKWebView「网页」标签
- **前端中继链路**（`entelechy/tools/native_browser.py`、`entelechy/api_server.py`、`client/src/lib/nativeBrowserBridge.ts`）：
  - 后端进程级命令队列 `NativeBrowserRelay`（线程安全队列 + concurrent future，跨事件循环可用）；新增 `GET /browser/native/next?wait=20` 长轮询领取命令、`POST /browser/native/result` 回传结果（仅本机/回环客户端）；`/browser/status` 新增 `native`（`frontend_connected` / `pending`）。
  - 桌面端 `nativeBrowserBridge.ts` 在 App 挂载后持续长轮询：`navigate` → 通过工作区宿主确保/激活网页标签，新建标签复用 `BrowserTab` 自己的 `browser_open` 加载，监听 `browser-loaded` finished 事件等加载完成；`eval` → 调用 Rust 新增命令 `browser_eval` 在 `ws-browser` WKWebView 内执行脚本；`close` → 关闭网页标签；结果统一 `POST /browser/native/result`。
  - `BrowserTab` 激活时向中继注册控制句柄（`navigate` 复用地址栏同一套 `go()`，历史/标题/域名策略一致）；`App.tsx` 注册宿主能力（确保/激活/关闭网页标签）并启动桥接。
  - Rust 新增 `browser_eval`（async 命令 + `eval_with_callback` + `tauri::async_runtime::channel` 回传原始结果文本）。
  - 后端重启恢复：Rust 看门狗在后端恢复时补发 `backend-ready` 并每 15s 发送 `backend-heartbeat`；前端中继监听事件立即唤醒重试，修复锁屏/后台窗口下 WebKit 挂起 JS 定时器导致中继断线后不再重连的问题。
  - 看门狗防误杀：`port_is_alive` 探测超时 300ms→1.2s，且连续两次探测失败才判定后端离线（锁屏/后台 App Nap 延迟线程唤醒时不再误用 `launchctl kickstart -k` 杀死健康后端）。
- **工具优先走原生标签**（`entelechy/tools/browser.py`、`entelechy/tools/web_enhanced.py`）：
  - 回退顺序改为：桌面原生 WKWebView 中继（前端在线时）→ Playwright/Chromium 引擎 → WebBridge → httpx 静态抓取；`browser_navigate / click / fill / extract / close` 与 `browser_interact`（click/fill/scroll/execute_js/snapshot/wait_for_element/submit_form）返回 `engine="native"`；`browser_screenshot` 仍走 Playwright/WebBridge（WKWebView 无截图通道）。
  - 中继报错/超时/离线自动回退，不伪造成功；工具描述更新为「优先桌面内置浏览器标签」。
- **测试**：新增 `tests/test_p1_4_native_relay.py`（队列/存活/超时、API 端点与状态、假桌面前端驱动的全部 browser_* / browser_interact 分支、失败回退静态抓取、中继离线不劫持 Playwright）；Vitest 新增 `src/lib/nativeBrowserBridge.test.ts`（navigate/eval/close/错误处理与双重 JSON 解析）。

## [1.17.0] - 2026-12-25
### P1-4 browser_* 接入真浏览器（Playwright/Chromium）· P2-1 MCP 连接器
- **P1-4 真浏览器工具链**（`entelechy/tools/browser.py`、`entelechy/tools/web_enhanced.py`）：
  - `browser_navigate / click / fill / extract / screenshot / close` 改为优先驱动内置 Playwright/Chromium 引擎（`entelechy/browser/automation.py`），真正渲染页面、执行 JS、保留会话；返回 `engine="playwright"` 与真实 title/url/text/links。
  - `browser_interact` 的 click / fill / scroll / execute_js / snapshot / wait_for_element / submit_form 走同一个真实浏览器会话（`web_interact / web_take_snapshot / web_wait_for_element / web_form_submit` 增加引擎分支）。
  - 回退顺序：Playwright 引擎（可用时）→ WebBridge → httpx 静态抓取，行为不回归；引擎报错时明确返回 `success=false` 不伪造成功。
  - 实测（真实引擎）：`browser_navigate("https://example.com")` → Example Domain / 917 字正文；`browser_interact execute_js` 返回真实 `document.title`；`browser_screenshot` 落盘 `/Users/.../generated/browser_*.png`；`browser_close` 正常收尾。
  - 测试：新增 `tests/test_p1_4_browser_engine.py`（FakeEngine 覆盖 6 个工具 + 合并交互工具 + 引擎失败/不可用回退）；旧回退/WebBridge 用例显式关闭引擎（`test_gap_1_2.py` 模块级 fixture、`test_w30_browser_policy.py`）。
- **P2-1 MCP 连接器**：
  - 新增 `entelechy/tools/mcp_runtime.py`：配置文件 `~/.config/entelechy/mcp_servers.json`（`ENTELECHY_MCP_CONFIG` 可覆盖），进程级 `MCPRuntime` 懒加载、按需连接、调用转发、支持 http/sse/stdio 三种 transport。
  - 模型工具：新增 `mcp_list_tools`（列出服务器与工具）与 `mcp_call_tool`（按 `server + tool + arguments` 调用），进入 core profile；注册表 83 个（P0 81 + MCP 2），core 56。
  - 修复 `MCPManager._discover_tools`：无论是否挂 ToolRegistry 都维护 `tool -> server` 映射，并为自动注册的 ToolSpec 补上真实 handler（原实现缺 `handler` 会抛 TypeError）。
  - API：`GET/POST /mcp/servers`、`DELETE /mcp/servers/{name}`、`POST /mcp/servers/{name}/refresh`、`POST /mcp/call`。
  - 能力中心（`SkillsPanel` 连接器 tab）新增「MCP 服务器」区块：名称/地址输入 + 添加、服务器卡片（连接状态/工具数/移除）、详情弹窗显示工具名；`api.ts` 新增 `getMcpServers / addMcpServer / removeMcpServer / callMcpTool`。
  - 测试：新增 `tests/test_p2_mcp_connectors.py`（配置往返/transport 推断、运行时列表/调用/错误、模型工具、API 端点、本地真实 HTTP JSON-RPC MCP 服务器全链路）；Vitest `SkillsPanel.test.tsx` 新增连接器页 MCP 列表与添加用例。

## [1.16.0] - 2026-12-25
### 工具面收敛（113 → 81）· 搜索引用编号 · 交互式图表
- **P0 工具收敛：内置工具 113 → 81，模型可见 core 60 → 54**（`entelechy/tools/profiles.py` 新增 `RETIRED_TOOLS` / `EXPERIMENTAL_TOOLS`，`registry.register` 对下线工具直接跳过注册，实现保留在 `entelechy/tools/` 供内部/API 直接 import）：
  - 定时任务：下线 `schedule_task / list_tasks / cancel_task / run_scheduled_task`，统一保留持久化 `automation_*` 一套。
  - 通知：下线 `send_alert / gateway_status`，保留 `send_notification`（桌面/邮件/webhook）与 `gateway_send`（IM 推送）。
  - 浏览器：`web_interact / web_form_submit / web_wait_for_element / web_take_snapshot` 四个 WebBridge 工具合并为 `browser_interact`（action=click|fill|scroll|wait|execute_js|snapshot|wait_for_element|submit_form），进入 core 与 web profile。
  - 模型自带小工具下线：`text_summarize / text_extract_entities / text_extract_keywords / text_detect_language / json_query / csv_to_json / yaml_to_json`。
  - 内部接口移出工具表：`remote_*` 7 个（手机配对/推送，改由 REST 调用）。
  - 代码工作台链路下线：`code_session_*` 6 个（入口已下线，无 UI 承载）。
  - 技能管理类下线：`skill_install / skill_uninstall / skill_update`（走能力中心 UI），保留 `skill_list / skill_search / skill_run`。
  - 重依赖/占位工具移入 `experimental` profile（不进入任何默认 profile，仅显式启用）：`image_generate / video_generate / model3d_generate / run_stata_analysis / voice_transcribe`。
  - 清理 `profiles.py` 过期元数据（`json_to_csv / xml_to_json / web_extract_structured / spawn_background_task`）与 `runner.py` 中的下线工具名。
- **P1 搜索引用编号**：`web_search` 每条结果附带 `citation`（`[1]`…`[N]`）与 `index`，并在 `runner_prompt.py` 要求正文引注直接复用该编号，与前端「参考 N 篇资料」一致。
- **P1 交互式图表**：`make_chart` 新增 `output=html`，生成自包含 HTML（内联 SVG + hover 数值提示/高亮，无外部脚本/无需联网），`output=png` 保持原行为。
- **P1 步骤行语义映射补齐**：`activity.ts` 为 `browser_interact`（按 action 细分）、`duckdb_query`、`describe_image`、`paper_outline/paper_build`、`app_scaffold/app_check`、`delegate_task/spawn_job/job_status/task_board`、`automation_*` 增加人话标签（新增 7 条 zh/en i18n）。
- **测试**：新增守卫 `tests/test_p0_tool_consolidation.py`（下线工具不在注册表、实现仍可 import、`browser_interact` 合并入口、experimental 不外泄、搜索引用编号、HTML 图表）；更新 `test_w03`（113→81、profile 断言）与 `test_w75`（tool_count ≥ 80）；Vitest `activity.test.ts` 新增合并工具面人话映射用例。

## [1.15.0] - 2026-12-24
### 顶部标签工作区（对标豆包）：右侧按钮开新标签页 · 标签关闭规则 · 资料库入口
- **步骤行对齐豆包：不再显示「N 字」预览字数**（事件流预览上限 500 字，超过即恒显「500 字」易误导）；读取/抓取类步骤改为语义结果「已读取」，搜索步骤保留「参考 N 篇资料」，移除 `act.meta.chars`，新增守卫 `tests/test_w96_semantic_step_meta.py`。
- **顶部「继续上次任务」横幅移除**：不再显示该横幅及相关状态，恢复任务走侧栏会话与任务页。
- **内置浏览器可用性修复**：给原生 webview 设置完整 Safari UA（`Version/17.6 Safari/605.1.15`），修复百度等站点因默认 WKWebView UA 被判为不支持的客户端而陷入校验死循环 / 空白验证码页的问题；实测百度 / 必应 / 维基百科 / example.com 正常加载，标题写回、后退、离开工作区关闭原生层均正常。
- **右侧抽屉收敛为顶部标签工作区**：移除右侧「成果工作台」抽屉、拖拽调宽与遮罩，聊天区恢复全宽；不再在首个动作/产物到达时自动展开侧栏。会话头部右上角面板按钮（`⌘⇧B` / 命令面板「打开新标签页」）改为进入标签工作区并打开「新标签页」。
- **浏览器式标签栏（`WorkspaceTabBar`）**：前进/后退、原页面标签（进入标签前所在的首页或任务执行页）、产物/资料库/文件/终端/网页标签、`+` 新建、全部标签菜单与侧栏开关；`⌘T` 新建、`⌘W` 关闭当前、`⌘1..9` 切换。
- **关闭规则（已确认）**：
  - 关闭激活标签 → 优先右侧相邻，没有右侧落左侧；关闭非激活标签 → 当前标签不变。
  - 关闭最后一个标签 → 退出标签工作区，回到进标签前的原页面（原来是首页就回首页，原来是任务执行页就回那个任务界面），不再自动补空白页。
  - 关闭运行中的任务标签 → 任务在后台继续，不中断。
  - 已存在空白「新标签页」时，`+` / 面板按钮只聚焦它，不再开第二个。
- **新标签页（`NewTabPage`）**：聚焦的「搜索或输入网址」地址栏（回车交给网页标签，自动区分网址/搜索词）+ 4 个入口：打开项目文件夹、打开资料库文件、新建文件、打开终端。
- **欢迎页按预览重做**：标题改为「今天想完成什么？」，副标题精简为「说明目标，我会拆解步骤、调用工具，把可验收的成果交到你手上。」；移除问候语、场景切换、提示卡、最近继续与底部快捷键行；输入框收进 Hero 正下方居中（宽 920px，隐藏工具栏分隔线），任务会话的输入框仍停靠底部；占位文案对齐为「发消息或创建任务… / 调用技能 @ 引用资料」。新增 `styles/20-welcome.css`（最后加载，仅 `.chat--home` 生效）。
- **三屏全面对齐预览图**（`styles/21-preview-align.css`，最后加载，无 `!important`）：
  - 侧栏：品牌行只留搜索（点开才显示输入框）与收起；导航改为 新工作任务 ⌘N（笔形）/ 工作台 / 定时任务 / 插件 · 技能 / 资料库（置顶）/ 更多（内含记忆中心、文件浏览、代码工作台、消息网关、轨迹检查）；去掉「本地」与最近计数；会话单行标题、激活白卡、待确认盾牌、操作按钮悬停浮现；底部改为账户行「登录 / 注册 · 本地模式 · 隐私优先」+ 设置齿轮。
  - 顶栏：首页隐藏；任务页左侧收起侧栏 + 新任务，居中会话标题 + 「AI 生成可能有误 请核实」，右侧「…」任务/聊天菜单 + 打开新标签页面板按钮。
  - 任务线程：680px 居中；左侧灰色圆角用户气泡；虚线「已处理」行；16.5px 叙述；31px 平面步骤；审批带去掉边框/蓝环，深色胶囊「允许一次」+ 文字按钮「本项目总是允许 / 拒绝」，链接文案改为「查看大纲与参数」。
  - Composer：`+`、项目、权限、更多、麦克风、模型、发送/停止统一收进底部工具行；标签栏右侧改为列表 + 方形展开（收起/展开侧栏），原页面标签用笔形图标。
  - 测试：更新受文案/结构影响的守卫（w47/w79/w80/w82 与 Vitest），新增 `tests/test_w91_preview_align.py`；a11y / 视觉基线脚本同步（首页无顶栏按钮，改用 ⌘⇧B 进入标签工作区），`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS`、全量 pytest 2138 项通过。
- **对标真实豆包工作截图细节收口**（`styles/22-doubao-align.css`，最后加载，无 `!important`）：标签工作区打开时隐藏聊天头（不再双层标题）；执行计划 / 质量自检默认折叠为单行安静行（点击展开原卡片内容）；回到最新改为右下 36px 圆形图标按钮（`title`/`aria-label`「回到最新」）；用户气泡右对齐（`#f4f4f5` / 暗色 token、14px 圆角、15px 字号）；耗时行改为可点开的一行明细（工具调用 N 次 · 阶段 M 个，中英 i18n）；标签栏激活标签加 1px 描边、关闭 × 仅激活/悬停可见；麦克风改为墨色实心圆形按钮（明暗主题一致）；默认不再渲染调试指标条（组件文件保留）；消息区隐藏滚动条；侧栏导航点击不再残留焦点高亮。新增 `tests/test_w92_doubao_align.py`，同步更新 w91 守卫与 PlanCard / QualityCard 的 Vitest 用例。
- **产物与工具以标签打开**：对话内产物卡点击按文件名打开产物预览标签（同文件再次打开只聚焦）；工具卡「在工作台打开」→ 网页标签；侧栏新增「资料库」入口（激活时高亮并带置顶图标）。标签内容复用 `ArtifactsTab` / `FilesTab` / `FileBrowser` / `TerminalTab` / `InspectorBrowser` / `ArtifactPreview`（产物预览铺满标签内容区，不再是弹层）。
- **状态模型（`useWorkspaceTabs`）**：纯状态机管理标签 / 激活 / 前进后退栈；`useWorkbench` 收敛为「引用回对话 + 网页请求」两处联动。
- **样式与可访问性**：新增 `styles/19-workspace-tabs.css`（最后加载，无 `!important`）；标签栏采用按钮组 + `aria-current="page"` 表达激活态（避免并列的关闭按钮触发 axe `aria-required-children`）；e2e 的 axe / 视觉基线脚本改为覆盖新标签工作区（`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS`，基线已刷新）。
- **测试与验证**：新增 `tests/test_w90_workspace_tabs.py` 与 Vitest `useWorkspaceTabs` / `WorkspaceTabBar` / `NewTabPage` 用例；更新受抽屉移除影响的旧守卫（w23/w24/w25/w31/w48/w79/w80/w86/w88/w89）；typecheck、ESLint、vite build、全量 pytest 与 Playwright 实测（无右侧抽屉、面板按钮开新标签页、新标签页 4 入口、资料库标签、新标签去重、关闭激活标签落右侧、关闭最后一个回首页）通过。
- **按钮冲突与侧栏文案修正**：移除任务页顶栏左侧重复的「收起侧栏 / 新任务」按钮（侧栏品牌行已有收起开关、主行即新任务入口）；侧栏顶部（含收起后的图标栏）留出 48px 安全间距，避免 logo 与 macOS 红绿灯窗口按钮贴得太近；收起态隐藏与红绿灯重叠的浮动 windowbar 展开按钮（rail 自带展开按钮）；主行「新工作任务」改回「新建任务」并去掉右侧 ⌘N 徽标；「插件 · 技能」改回「能力中心」。
- **收起侧栏态对齐真实豆包工作**（`styles/23-collapsed.css`，最后加载，无 `!important`）：收起后不再显示窄图标栏，主区域占满全宽、首页 Hero 与输入框保持全宽居中；聊天头 / 标签栏 / 能力面板顶栏仅在收起态左侧留 92px 避让 macOS 红绿灯；首页左上为 32px 幽灵「展开侧栏」按钮、右上为命令面板 / 主题 / 设置三个快捷图标，任务页聊天头左侧与标签栏左侧各保留唯一的 `panelLeft` 展开入口（移除隐藏的 `.windowbar` 残留按钮），展开态（48px 顶部避让、侧栏收起开关、标签栏右侧方形按钮）不变。新增 `tests/test_w93_collapsed_state.py`，同步更新 w91 / w92 守卫与视觉基线。
- **去掉顶端横幅，移除资料库 / 代码工作台 / 文件浏览入口**：`App.tsx` 不再渲染顶部待确认横幅与离线横幅（及相关状态/处理函数与 CSS，离线状态仅由顶栏连接指示呈现；待确认仍走对话内联审批卡与侧栏待确认标记）；侧栏移除「资料库」导航项与置顶高亮、「更多」里移除「文件浏览 / 代码工作台」（保留记忆中心 / 消息网关 / 轨迹检查），Rail 同步移除这两个视图，`CodePanel` / `FileBrowser` / `CodeDetailPane` 与 `ArtifactsTab` 标签分支下线；新标签页只保留「打开项目文件夹 / 新建文件 / 打开终端」三个入口；「新建文件」改为在项目文件夹创建空 `未命名.md`（重名递增 `未命名-2.md`…，走 `/fs/write`）后以产物标签打开；`useWorkspaceTabs` 移除 `library` / `editor` 标签类型。新增 `tests/test_w94_remove_entries.py`，更新 w18/w22/w23/w25/w26/w79/w86/w88/w89/w90/w91/w93 守卫与 Vitest；`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS`、全量 pytest 通过。
- **工作区内置浏览器（对标 Trae / 豆包工作，`styles/24-browser.css` 最后加载、无 `!important`）**：网页标签改用专用 `BrowserTab`（旧 `InspectorBrowser` / `StatusPanel` 仅作 legacy 保留，不再挂载）：44px 工具条（后退 / 前进 / 刷新加载旋转 / 圆角地址胶囊：锁/地球图标 + 可编辑地址 + Enter 导航 + Esc 失焦 / 在系统浏览器打开）+ 加载进度线 + 铺满的原生 webview 画布；非桌面端不渲染假 iframe，显示居中空态「内置浏览器仅在桌面应用中可用」+「在系统浏览器打开」。Rust 新增 `browser_open`（`ws-browser` 专用 label，已存在即复用并重定位/导航的 upsert，创建时直接加载目标 URL、`.data_directory(app_data_dir/browser-profile)` 持久化 cookies/登录态）、`browser_set_bounds`、`browser_navigate`、`browser_close`（幂等）、`browser_nav` 优先作用于 `ws-browser`，并通过 `browser-loaded` 事件回传 `{ url, title, phase }`（`started`/`finished`，标题由 `document.title` 与 `on_document_title_changed` 补齐）。`useWorkspaceTabs` 新增 `updateTab(id, patch)`，页面加载后把真实标题 / 重定向后的 URL 同步回标签栏；地址 / 前进后退历史按标签保存在模块级 Map，切换网页标签保持 webview 存活并只导航，切到其它标签或关闭工作区即关闭原生层；`api.ts` 导出共享的 `normalizeUrl` / `checkDomain` / `loadPrefs`。新增 `client/src/components/BrowserTab.test.tsx` 与 `tests/test_w95_builtin_browser.py`，更新 w90/w91/w92/w93 守卫。

## [1.14.0] - 2026-12-24
### 对标 Trae 收口：审批不重复 · 顶部/聊天比例 · Composer 收敛 · 过程简洁 · 成果台重心
- **审批横幅去重**：当前会话已渲染内联待确认卡时，顶部不再重复显示全局横幅（`bannerApprovals` 过滤 `inlinePendingIds`）；横幅仅在首页 / 其他视图 / 其他会话兜底出现，`去确认` 与 `允许一次` 保持可用；侧栏全量待确认徽标与首页隐藏 resume-goal 逻辑不变。
- **过程更简洁**：
  - 审批组不再渲染「等待确认 0/1」组头，直接展示审批卡；≤2 步的简单动作不再套组头（≥3 步保留可折叠分组头与进度）。`ActivityStream.test` 同步验证 3 步分组折叠。
  - 审批卡移除常驻的「选择本项目总是允许…」说明行（保留按钮 `title` tooltip），并压缩内边距/按钮高度，减少占高。
  - 发送任务时不再注入与真实动作脱节的固定计划话术（去掉 `initialNarrative` 注入），叙述只来自真实 plan 事件/当前动作；修复“写入报告却显示检索资料”的违和。
- **顶部与聊天比例**：
  - 会话头压为 44px 单行：隐藏 `default / 新建任务` 的项目前缀与 `目标：` 副行，仅保留会话标题；完整项目+会话信息保留在 `title` tooltip 与侧栏/Composer。
  - 成果台默认宽度 420 → 360，`≤1180px` 时最大 330、`≤1040px` 时最大 300，聊天主场更宽。
- **Composer 收敛**：工具栏只保留「项目 / 权限模式 / 更多 / 模型」；「先澄清 / 模式预设 / 技能与连接器」收进「更多」菜单且功能保留；chip 高度 26px、透明无边框默认态，减少视觉噪音。
- **成果台对标 Trae**：
  - 默认页签由「任务监控」改为「产物」，页签顺序调整为 `产物 → 任务监控 → 网页 → 文件夹 → 变更 → 终端`；有产物时可直达预览/引用/下载。
  - 「任务监控」首屏只保留当前任务卡 + 统计；权限边界、运行观测、能力概览、记忆配置整体折叠为「权限、观测与能力详情」（`insp-fold--advanced`），权限/沙箱/调试信息仍可一键展开。
  - 新增 `styles/18-trae-align.css`（最后加载，无 `!important`）承载紧凑头、审批卡、Composer、成果台细节。
- **测试与验证**：新增 `tests/test_w89_trae_align.py`（5 项守卫）；更新 `test_w80` / `test_w86` 与 Vitest（`ActivityStream` 平铺/3 步分组、`useWorkbench` 默认 artifacts）；全量 pytest、Vitest 25 文件 89 用例、typecheck、ESLint、benchmark 门禁、vite build、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS`（基线已按新版布局刷新）、`FINAL_PACKAGED_SMOKE_PASS` 通过；Playwright 实测：当前会话横幅 0 次重复、审批卡/无 hint、头部高 44、成果台宽 360、默认页签「产物」、待确认态 axe 0 违规。

## [1.13.0] - 2026-12-24
### P2 细节一致性（对标 Trae）：运行中排队 · 快捷键/命令面板补齐 · 离线错误态 · 窄屏与暗色打磨
- **运行中继续输入 / 排队**：
  - 运行中输入框不再禁用；按 Enter 或新增的「排队发送」环形按钮即可把后续消息加入队列（`chat.queuedToast` 提示），当前任务结束（`busy=false`）后按顺序自动发送下一条。
  - 输入区上方显示 `已排队 N 条 · 当前任务结束后自动发送` 状态条，逐条展示排队内容并可点 × 取消（`role="status"`、按钮带 aria-label）；运行中 placeholder 切换为排队提示，支持中英 i18n。
- **快捷键与命令面板补齐**：新增 `⌘, / Ctrl+,` 打开设置；命令面板新增「切换侧栏（⌘B）」「切换成果工作台（⌘⇧B）」并为「设置」标注 `⌘,`；已有 `⌘K` 命令面板、`⌘N` 新建任务、`⌘B`/`⌘⇧B` 保持不变。
- **离线/错误态**：后端健康检查失败（`conn === "offline"`）时主区域顶部显示全局 `role="alert"` 离线横幅「无法连接本地服务，部分功能暂不可用」+ 「重试连接」按钮，点击立即重连并刷新状态，不再只有静默失败。
- **窄屏与暗色边角（`styles/17-detail.css`，最终层）**：
  - 排队条/排队按钮/离线横幅样式；`≤900px` 收紧消息与输入区边距、工作台页签横向滚动不挤压标题；`≤720px` 排队条/横幅/工具栏自动换行、审批按钮高度统一。
  - 暗色下审批横幅与待确认徽标使用 color-mix 提亮层级，排队条/空态对比度保持可读；空态文案统一留白。
- **测试与验证**：新增 `tests/test_w88_p2_detail.py`（5 项静态守卫：队列状态机与输入区、快捷键/命令面板、离线错误态、17 层样式、中英 i18n）；全量 pytest、Vitest 25 文件 89 用例、typecheck、ESLint、benchmark 门禁、vite build、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS`、`FINAL_PACKAGED_SMOKE_PASS` 通过；Playwright mock 验证窄屏首页与离线横幅 axe 0 违规、等待确认态横幅/强调卡/首页隐藏 resume-goal 行为不回归。

## [1.12.0] - 2026-12-24
### P1 实时感（对标 Trae）：token 流式输出 · 工具实时计时 · 侧栏运行态
- **后端 token 流式链路**：
  - `AdapterModelGateway.complete_stream` 走 `adapter.chat(stream_react=True)`，逐 chunk 累积文本并通过 `on_delta` 实时回调；适配器不支持流式时自动回退 `complete`；空流（思考模型未产出）回退非流式路径以触发预算升级重试。
  - `FallbackModelGateway.complete_stream` 支持主→备流式降级；首个 token 已输出后不再切备用模型，避免两段文本拼接。
  - `NativeAgentRunner._model` 优先调用流式网关；增量文本按约 120ms / 36 字批量写入 `answer.delta` RunEvent（同时触发 `on_event`），避免每 token 一次 SQLite 写入；首个 token 前失败自动回退非流式路径，保留既有重试/超时/租约保护。
  - `LegacyEventAdapter` 将 `answer.delta` 累积为累计 `answer` SSE；每轮 `model.response` 清空草稿缓冲，`run.succeeded` 以最终完整答案覆盖。前端既有 `answer` 处理与 `.caret` 直接生效：长回答逐字出现，不再等整轮结束才整段弹出。
- **工具实时计时**：`ActivityStream` 为进行中的工具行新增 `RunningTimer`（按 action 时间戳每秒刷新「进行中 Ns」），配合既有 `msg__live` 当前动作行（「正在执行：生成演示文稿…」）与组头 spinner，长耗时步骤可见地"活着"。
- **侧栏运行态**：后端新增 `GET /runs/active`（返回 running/waiting_approval/paused/queued；声明在 `/runs/{run_id}` 之前避免路由吞并）；前端 3s 轮询与待审批同频，侧栏会话项显示「执行中」脉冲徽标（有待确认时优先显示待确认）。顺带修复非 Tauri/浏览器模式下 `backendReady` 恒为 false 导致轮询 / 权限 / checkpoint 等 effect 不启动的问题。
- **样式与无障碍**：新增最终层 `styles/16-realtime.css`（工具行计时、执行中徽标脉冲、流式 caret、活动区留白，无 `!important`）；Playwright mock 验证 light/dark 下侧栏执行中徽标与待确认横幅均正常且 axe 0 违规；`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS` 通过。
- **测试**：新增 `tests/test_w87_p1_realtime.py`（6 项：流式 delta 转发与工具调用归一化、非流式回退、空流回退、备用链路不拼接、legacy 缓冲累积/重置、前后端接线守卫）；全量 pytest **2117 passed / 2 skipped**，Vitest 25 文件 89 用例、typecheck、ESLint、benchmark 门禁、vite build、`FINAL_PACKAGED_SMOKE_PASS` 通过。

## [1.11.0] - 2026-12-24
### P0 任务流与审批闭环（对标 Trae：让"等待确认"随时可见、一键推进）
- **问题背景**：一次 12 页 PPT 任务耗时 97 分钟，其中约 88 分钟在等用户授权（第 1 次等 13 分钟、第 2 次等 60 分钟、第 5 次等 15 分钟），且 `make_pptx` 被重复调用/重复授权 5 次。根因：待审批只在切换会话时刷新、审批卡埋在长执行流底部、首页只显示“上次任务未完成 / 继续上次任务”误导状态、非阻塞校验提示仍诱导模型重试。
- **全局待确认中心（`App.tsx`、`Sidebar.tsx`、`styles/15-taskflow.css`）**：
  - 待审批全局轮询（3s）+ 窗口重新可见时立即刷新，不再依赖切换会话；任意视图（首页/对话/能力中心等）顶部常驻**等待确认横幅**：`有 N 个操作等待你确认 · 工具 · 任务 · 确认后任务会自动继续`，提供 **允许一次**（主按钮）与 **去确认**（直达会话并定位审批卡）。
  - 侧栏会话项新增 **待确认** 徽标与高亮状态点；有待确认时隐藏“继续上次任务”横幅，避免错误恢复/重复起任务。
  - 审批决策逻辑抽为统一 `handleApprovePermission`，内联审批卡与横幅“允许一次”复用；`goToApproval` 直达目标会话并平滑滚动到对应审批卡（尊重 reduced-motion）。
- **审批卡交互升级（`ActivityStream.tsx`、`15-taskflow.css`）**：
  - 待确认卡加钴蓝左边条 + 3px ring 强调，出现/恢复为待确认时自动滚入视野居中；「允许一次」改 ink 主按钮，「本项目总是允许」补充说明“选择后本项目内同一工具不再逐次询问”，拒绝保持幽灵按钮。
  - 历史已批准/已拒绝卡片收敛为浅灰安静摘要（隐藏影响说明行，仍可展开参数），不再和当前待确认卡抢注意力。
- **校验警告止损（`entelechy/tools/artifact_tools.py`）**：非阻塞校验（`verdict == "warning"`）文案改为“校验提示（非阻塞，可直接交付，无需重复生成）”，不再诱导模型反复重跑并重复触发授权；真正 `fail` 仍提示修正/核查。配合 1.10.1 的页码/目录序号/表格图表数字豁免，避免误报循环。
- **测试与验证**：新增 `tests/test_w86_taskflow_p0.py`（6 项静态守卫：全局轮询与横幅、侧栏徽标、审批卡定位/提示、15 层样式、中英 i18n、非阻塞 warning 文案）；Playwright mock 验证等待确认态在 light/dark 下横幅、强调卡、提示与首页隐藏 resume-goal 均生效且 axe 0 违规；全量 pytest、benchmark 门禁、typecheck、Vitest、ESLint、vite build、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS` 通过。

## [1.10.1] - 2026-12-24
### 修复 PPTX 数字校验误报（页码 / 目录序号 / 图表表格数据）
- **问题**：`make_pptx` 生成的 PPTX 带 `2 / 11` 页脚、目录页序号与原生表格/图表数据；独立校验把它们当作正文数字去和检索来源比对，导致每轮都报 `number_mismatch`，模型不断重试并反复触发 `make_pptx` 授权，任务看似"没有反应"。
- **修复（`entelechy/artifacts/verifier.py`）**：
  - PPTX 提取区分 `narrative_texts`（正文 + 备注，排除页码/目录序号）与 `table_texts`（表格/可视化数据）；
  - 页码/页脚（`2 / 11`、`第 2 页`、`Page 3 of 11`、SlideNumber 占位符）与目录页（标题为目录/Agenda/Contents/Outline）中的独立序号从数字校验中剔除；
  - 来源一致性比对只用正文文本，PPTX 表格/图表数值不再触发 `number_mismatch`，但仍保留在 `doc_numbers` 中用于 `expected_numbers` 命中检查，并在 `ignored_visual_numbers` 中透明记录；
  - 正文数字不一致（真正的事实错误）仍按 `strict_numbers` 报 `number_mismatch`；DOCX/PDF/文本校验逻辑不变。
- **实测**：对已生成的《新疆财经大学招生PPT.pptx》（12 页）重跑新逻辑，`unmatched` 由 `10, 11, 5, 6, 7, 8` 等降为 `[]`，表格数字 `388/396/404/418/428` 记入忽略项。
- **测试**：新增 `tests/test_w85_verifier_pptx_numbers.py`（4 项：页码/表格不误报、表格命中 expected_numbers、目录序号忽略、正文数字不一致仍失败）；关联 verifier 测试（w12/w40/w43/w85）全部通过。

## [1.10.0] - 2026-12-24
### Phase 1 · Pure White Precision 设计底座
- **权威 token 层（`styles/11-precision.css`，最后加载）**：浅色改为纯白画布 `#FFFFFF` + 冷灰阶（`#111827 / #4B5563 / #6B7280`）+ 1px `#E9EBEF` 细描边 + 单一钴蓝强调 `#2563EB`；深色由暖棕纸面改为中性石墨（`#0F1115 / #171A20 / #7AA2FF`）；统一 5 档圆角（8/10/12/16/20）、三级轻阴影与 120/180/240ms 动效节奏。金色仅保留在品牌 Logo 资源中，不再用于界面装饰。
- **字体随包内置**：`@fontsource-variable/inter` 与 `@fontsource-variable/jetbrains-mono` 的 Latin 可变字体子集落盘至 `client/public/fonts/`，`index.html` 预加载；中文走 `PingFang SC / Microsoft YaHei UI / Noto Sans SC` 回退栈。
- **基础组件统一（primitives）**：以既有类名映射新规范——`.btn` / `.btn.primary` / `.btn.danger`、`.iconbtn`、`.chip`、`.seg`、`.kbd`、`.menu`、`.composer__inner`、`.approval-inline`（白底 + 3px 钴蓝/成功/错误状态竖条）；hover/active/focus/disabled 统一五态，composer 使用白底细线 + `shadow-sm` + 钴蓝 focus 环。
- **旧暖纸装饰退场**：Hero 标题改为无衬线（`--font-serif` 回落无衬线）、强调改为辅助灰；会话激活点/置顶标记/设置提示条/认证错误/定时任务提示/审批卡由金色改为钴蓝或语义色；用户气泡统一为 `surface-2` 浅灰胶囊。
- **原版 Logo 垂直居中**：重制横版字标 `logo-lockup-mark.png` / `logo-lockup-mark-dark.png`，将 "Entelechy" 字标下移 12px 与金色旋涡图标视觉中心对齐，并随包发布。
- **测试与基线**：新增 `tests/test_w81_phase1_precision.py`（5 项：token/字体/组件映射/暖纸清理/Logo 尺寸）；更新 w79/w56 的旧色值断言；Vitest **25 文件 89 用例**、typecheck、ESLint 0/0、vite build、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`（chat-light/chat-dark/terminal-light 均 0 违规）、`VISUAL_BASELINE_PASS`（视觉基线已按有意主题变更更新）。

### Phase 2 · 高频界面改造（`styles/12-screens.css` 累计层）
- **侧栏（`Sidebar.tsx`、`12-screens.css`）**：Logo 文字标 108×28，主题/设置/收起收进品牌区右侧 28px 图标按钮；「新建任务」由深色色块改为白底细描边卡片（hover 浅灰）；导航项 34px 高、激活态 `surface-3` 实底；搜索框改为无边框浅灰胶囊 + 钴蓝聚焦环；空态由虚线占位改为浅灰圆角卡片；底栏移除状态/版本冗余块，只保留「知识库」入口与紧凑用户卡（版本信息移入 title）。
- **顶栏与首页（`12-screens.css`）**：对话顶栏 52px，工作区图标 28px 方片；首页 Logo 52px、标题 `clamp(26–32px)`/600、副标题 14px；场景胶囊更轻；推荐提示词恢复为 **2×2 卡片网格**（max 640px，34px 图标片 + 标题 + 描述，hover 轻阴影上浮 1px，右上角箭头 hover 显现；窄屏回落单列）。
- **消息区**：内容列宽统一 `--measure`（760px）；助手头像 24px；耗时行改为 12px 文字 + 细分割线；用户气泡修正为浅灰底 + 深色文字 + 16px 圆角（覆盖旧层双属性蓝色规则）；助手正文 15px / 1.75 行高。
- **执行流与审批**：活动组标题 13px/600，步骤行 13.5px、圆角 8px、hover 浅灰；元信息 12.5px 辅助灰；展开详情改浅灰底 + 细描边；审批卡内边距与按钮收敛为 28px 高 `.chip`，末位「拒绝」为幽灵按钮。
- **Composer（输入区）**：外框与消息同宽，16px 圆角；输入 15px；附件/麦克风 32px 图标按钮；发送/继续/停止统一为 32px 圆形 ink 按钮；工具栏顶部细分割线；底部 chip 去边框幽灵化，模型 chip 无边框 + 绿色状态点；元信息/快捷键提示 12px。
- **成果工作台（`StatusPanel` 样式）**：头部 52px、隐藏 WORKBENCH eyebrow、标题 13.5px/600；页签改为**横向下划线文字页签**（隐藏图标，激活 2px 钴蓝下划线）；任务监控摘要改浅灰无边框圆角卡 + 白底统计瓦片；折叠区/分区改白底细描边圆角卡；KV 与统计瓦片对齐 12.5px 辅助灰。
- **无障碍修复**：执行流步骤行按钮移除与可见文本不一致的 `aria-label`，改由可见标签直接作为可访问名称，消除 axe `label-content-name-mismatch`；对话页（light/dark × 审批折叠/展开）axe **0 违规**。
- **测试与基线**：新增 `tests/test_w82_phase2_surfaces.py`（6 项静态守卫）；Vitest **25 文件 89 用例**、typecheck、ESLint 0/0、vite build、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS`（基线已更新）；后端全量 **2083 passed / 2 skipped**。

### Phase 3 · 次级面板统一（`styles/13-panels.css` 累计层）
- **共享面板骨架**：所有次级面板头部收敛为 56px 白底细线（标题 14px/600、图标辅助灰、副标题 12.5px）；面板内按钮统一 32px/圆角 10px，主操作一律 ink（`--primary-btn`），危险操作改幽灵红；输入框/搜索框统一 34px 细线白底 + 钴蓝聚焦环；空态统一浅灰圆角卡片（去虚线框）；语义色只用于文字与浅色底。
- **能力中心（SkillsPanel）**：一级页签改为**下划线文字页签**（图标弱化、激活 2px 钴蓝下划线）；分类胶囊去蓝底改中性灰；技能/插件/连接器卡片统一 12px 圆角、36px 中性图标片、hover 仅加深描边不位移；内置/用户徽标去彩色边框；详情与新建伙伴弹窗统一 16px 圆角 + 浅灰图标片 + 中性 eyebrow。
- **定时任务（AutomationsPanel）**：头部 56px、统计条收敛为单一白底细线卡（数值 20px/600 ink）；任务卡 12px 圆角、去悬浮位移、类型图标中性化、操作区顶部细分割线；停用卡改为浅灰底（不再整卡降透明度，修复文字对比度）；修复任务列表超长时统计条被 flex 压缩重叠；新建弹窗统一 56px 头部、设置行细线分组、软警告提示条。
- **记忆中心（EvolutionPanel）**：四张统计卡改白底细线无彩色左边框、数值 ink；流程条 `经验 › 反思 › 技能` 改内联浅灰胶囊；`.evo-tabs` 改为下划线文字页签；搜索框/筛选分段/导出按钮统一；经验/反思/技能/记忆卡片统一 12px 圆角，记忆卡文字操作（编辑/归档/删除）恢复横向可点并按危险色区分；相关性分数改辅助灰。
- **代码工作台（CodePanel）**：左侧工作树改浅灰底 + 透明条目，选中项为白卡细线（去蓝色底）；详情区标题 17px/600、分区标题 12px；状态胶囊/交付确认卡/空 diff 块统一中性；测试输出 `.code-output` 固定为深色代码块（#0f1115 底 + #e5e7eb 字），修复浅色主题下灰字黑底对比度问题；`.wb-meta` 去透明度。
- **消息网关（GatewayPanel）**：头部 56px，连接数徽标改中性胶囊；左侧导航浅灰底、频道品牌渐变图标全部中性化（surface-2 方片），选中项白卡细线；主区 kicker 改辅助灰常规字号，hero/卡片统一 12px 圆角细线；主按钮去渐变统一 ink；解绑等 `.chip` 收敛为 28px；收件箱改对话气泡（收到 surface-2 深字、发出钴蓝 + 对应主题对比色），已回复条目不再整卡降透明度；通知日志条目细线分隔。
- **设置（SettingsPanel）**：弹窗 640px、16px 圆角、头部 15px/600、页签下划线化；卡片 12px 圆角 16/18 内边距（去渐变与阴影）；输入/下拉 34px；保存主按钮 ink、清除 key 幽灵红；为 Provider/模型下拉补齐 `aria-label`，消除 axe `select-name`。
- **任务中心 / 轨迹检查**：页面标题由 28px 收敛为 20px/600，头部下细线（与 PanelShell 对齐）；统计筛选瓦片改白底细线 + 激活态浅灰底 + 钴蓝细边（数值不再变蓝）；搜索框浅灰无边框 + 聚焦环；任务行/展开详情/进度条/状态胶囊统一；轨迹主按钮改 ink，空态改浅灰圆角卡，轮次卡/工具行/记分卡统一中性，状态胶囊按成功/失败语义着色。
- **无障碍**：新增定时任务弹窗 3 处表单 `aria-label` 与设置 2 处下拉 `aria-label`；8 个次级面板主视图 + 能力详情/伙伴页、定时新建/模板、记忆四个页签、设置服务页、任务展开态在 light/dark 下 **axe 0 违规**。
- **关于旧 CSS 层**：本阶段通过 `styles/13-panels.css` 完成收口，01–10 旧层暂作为未被覆盖组件的兜底保留；彻底删除旧层（预计在 Phase 4 做全量视觉回归后执行）仍然待办，未在本阶段强行移除。
- **测试与基线**：新增 `tests/test_w83_phase3_panels.py`（7 项静态守卫，含 flex 压缩、对比度与 `!important` 预算回归）；typecheck、ESLint、Vitest、vite build、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS` 全部通过；后端全量 **2096 passed / 2 skipped**（含 w46 `!important` 预算守卫）。

### Phase 4 · 全站收口、旧层清理与 1.10.0 发布（`styles/14-polish.css` 最终层）
- **最终收口层 `styles/14-polish.css`**（import 顺序最后，不新增任何 `!important`）：
  - **全局细节**：`::selection` 与运行中呼吸点统一钴蓝（去掉旧暖棕 `#a67c3d`）；滚动条改为 10px 冷灰细条（Firefox `scrollbar-width` + WebKit 双实现）；全局 `:focus-visible` 钴蓝描边，输入框聚焦仍走 3px ring；`.kbd` 统一 20px 键帽；统计计数/耗时/进度统一 `tabular-nums`。
  - **命令面板（⌘K）**：弹层去玻璃拟态改纯白 16px 圆角 + `shadow-pop`；选中项由蓝色底改中性浅灰底 + 细描边（图标白底，选中时钴蓝），修复浅色主题选中项描述文字 axe 对比度违规；页脚键帽统一；弹层动效改 `popIn` 160ms。
  - **确认弹窗**：400px / 16px 圆角 / 细描边 / `shadow-pop`；危险按钮改为软红底 + 红字（深色主题对比度安全）；遮罩与设置/面板弹层一致（10px 背景模糊）。
  - **Toast / 菜单 / 启动页**：Toast 改白底细线圆角卡 + 语义色图标片；`.menu` 统一细线 12px 圆角与 `popIn`；启动页去径向渐变与浮动，Logo 72px、标题 22px/600、进度条 2px 钴蓝。
  - **弹层动效统一**：能力详情、新建伙伴、定时任务弹窗、记忆编辑、设置弹窗统一 160ms `popIn`；卡片 hover 过渡统一走 120ms `--ease`。
  - **窄屏兜底**：≤720px 命令面板全宽留 10px 边距、页脚换行、页签副标题隐藏。
- **旧 CSS 层退役进展（如实说明）**：
  - 清理已确认失效的暖纸规则：删除 `10-paper.css` 金色选区（`rgba(201,165,92,.24)`）与暖棕 `.msg__live-dot`（改 `var(--accent)`）；删除 `05-views.css` 中已被 `09-workbench` 强制 `display:none` 的 `body::before/after` 暖色渐变死规则；`styles.css` 顶部注释明确 01–10 为历史兜底层、11–14 为累计覆盖层，不再向旧层追加规则。
  - **未整体删除 01–10**：这些文件仍承载基础 reset、Markdown、各类浮层与未迁移组件的布局，且多条既有测试（w20/w48/w55/w56/w79 等）直接断言旧层内容；强行删除会引入大范围回归。当前策略是「冻结 + 新视觉全部由 11–14 覆盖」，整体移除旧层需单独做逐屏视觉回归与测试改写的专项，不在本次发布中冒险执行。
- **无障碍**：命令面板、确认弹窗、文件浏览、启动页在 light/dark 下 axe 0 违规；连同 Phase 2/3 已审计的首页、对话（含审批展开）、工作台、8 个次级面板及弹层，全部审计面 axe 0 违规。
- **测试与发布门禁**：新增 `tests/test_w84_phase4_polish.py`（5 项：层顺序与 `!important` 预算、命令面板选中态/动效、确认与 Toast、启动页/滚动条/选区、旧暖色规则退役）；全量 pytest **2101 passed / 2 skipped**、benchmark 门禁、typecheck、Vitest **25 文件 89 用例**、ESLint 0/0、vite build、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS` 全部通过；版本同步至 **1.10.0** 并完成冻结侧车 + Tauri 应用打包安装（`scripts/release.sh --version 1.10.0`）。

## [1.9.0] - 2026-12-23
### 执行流重做：叙述 + 可折叠活动组 + 人话工具摘要 + 内联审批 + 调试折叠
- **开场叙述（`lib/activity.ts`、`App.tsx`、`ChatPanel.tsx`）**：
  - 任务发送即按意图生成一句计划叙述（PPT/文档、研究、代码、数据、通用），不再长时间静默；`plan_created` 到达后用里程碑改写为具体计划句（「我会先…，再…，最后…」）。
  - 消息头部副标题改为显示当前目标「目标：帮我制作一个…」，替代固定副标题；PlanCard 默认收起为一行进度头（`执行计划 · 里程碑 1/2`），点击展开。
- **安静活动列表（`components/ActivityStream.tsx`、`lib/activity.ts`、`10-paper.css`）**：
  - 工具步骤从「一卡一步」改为「单行一动作」：图标 + 人话动词短语 + 结果量（`搜索「…」 · 参考 6 篇资料`、`读取网页 host/path · 失败：目标站点 404（可换来源）`、`生成演示文稿 招生计划.pptx · 12 页` 等），默认去边框、去底色、单行省略。
  - 按阶段/工具类别分组（理解任务 / 检索与阅读资料 / 生成文档 / 等待确认 / 规划步骤 …），组头显示 `done/total`、spinner/失败标记与折叠开关；组内行可点击展开参数与结果（pretty JSON）；代码/浏览器/媒体/文档等富卡片收进展开层。
  - `观察` 原始 JSON 默认不再裸露：正常 observation 并入对应步骤；孤立 observation 变为「查看返回结果」单行，展开才显示原文；思考过程折叠为「思考过程」一行。
  - 重复调用（同工具同参数）标注 `重试 2`，不再看起来像死循环；实时状态行显示当前动作（`正在搜索「…」…`）。
- **内联审批（`ActivityStream.tsx`、`App.tsx`、`types.ts`）**：
  - 审批按时间顺序进入活动流（`Step.kind="approval"` + `authorizations` 多审批累积），替代此前顶部横幅 + 内联卡双份；顶部队列仅保留「来自其他会话的待审批」。
  - 审批卡默认一行：状态 + 动作（`读取网页 www.xjufe.edu.cn`）+ 具体影响（`将访问外部网站 …`/`将修改本地文件 …`/`将执行本机命令 …`），可展开查看参数；按钮：`允许一次` / `本项目总是允许`（调用 `/permissions/approve` scope=project）/ `拒绝`；批准结果与后端决策同步，工作台计数不再出现「已批准 0」矛盾。
- **运行中控制与状态一致性（`App.tsx`、`ChatPanel.tsx`）**：
  - `chatRunning = busy || 运行停驻`（等待审批/暂停/预算耗尽/末尾 action 未收尾），执行与等待审批期间输入框右侧保持「停止」；停止按钮调用 `/runs/{id}/cancel` 真正取消后端 Run（失败时回退为断开 SSE）。
- **工作台与调试信息收敛（`StatusPanel.tsx`、`RunMetricsBar.tsx`）**：
  - 任务监控首屏：当前任务目标 + 状态 + 统计；「运行配置」（Provider/Model/Base URL/Max Tokens/温度）、Run ID 与「最近决策」审计统一收进默认折叠的「详情与调试」。
  - 底部运行指标条默认折叠为「调试信息」小按钮，展开后才显示轮次/上下文/耗时；费用为 0 或缺失时显示「费用 未配置」而非 `$0.0000`。
  - 修复消息时间戳对比度（去掉 0.7 透明度），执行流在 light/dark 下 axe 均 0 违规。
- **测试**：新增 `tests/test_w80_activity_stream.py`（8 项：叙述/活动模型、可折叠列表、内联审批、App 接线、调试折叠、CSS、i18n 中英对齐）；新增 Vitest `lib/activity.test.ts`（5）与 `components/ActivityStream.test.tsx`（4）；调整 `PlanCard.test.tsx` 为默认收起 + 点击展开；更新 w16/w24 静态断言（ActivityStream 原生按钮、内联审批文案）。后端全量 **2078 passed / 2 skipped**；前端 Vitest **25 文件 89 用例**、typecheck、ESLint 0/0、vite build、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`、执行流页面 axe 0 违规（light/dark，含审批卡与展开态）、`VISUAL_BASELINE_PASS`（基线已按有意视觉变更更新）。
- **已知边界（如实说明）**：活动分组按阶段与工具类别聚合，尚未关联 `plan.milestones` 做语义分组；审批暂不支持「编辑参数 / 拒绝并附原因」（后端决策接口仅 allowed_once/denied）；`client/e2e/w09_ui_smoke.py` 仍引用 1.6 时代已移除的 `.execution-summary__state` 与旧 `.authorization-card--pending` 选择器（不在发布门禁链路）；ChatPanel 仍有少量未迁移文案。

## [1.8.0] - 2026-12-23
### 前端体验审查 15 项修复（P0 引导与反馈 / P1 信息架构与产品化 / P2 一致性、主题与 i18n）
- **P0-1 未配置 API Key 引导（`App.tsx`、`ChatPanel.tsx`、`api.ts`、`strings.ts`）**：
  - 输入框上方新增非侵入提示条「尚未配置模型 API Key → 去设置 / 暂时忽略」；发送前拦截未配置状态并自动打开设置（`chat.noKeyToast`）。
  - `/config/llm` 仅当返回布尔 `has_api_key` 时更新配置态（避免部分/旧响应误判）；模型 chip 在未配置时显示警告色与「未配置」。
  - HTTP 401/403 归类为 `ApiError.kind="auth"`，错误文案给出可操作指引；网络/超时错误携带当前服务地址。
- **P0-2 发送后即时反馈（`App.tsx`、`ChatPanel.tsx`）**：
  - 发送/续跑立即写入 `phase: "understanding"` 并显示 spinner + 实时阶段文案（理解/规划/执行/验证/交付），不再长时间空白；停止按钮与暂停/恢复保持可用。
  - 失败回合新增结构化 `Turn.failure`（auth/network/timeout/other），渲染为错误卡片：认证错误提供「去设置 + 重试」，网络错误展示当前地址并提供「重试」，重试不会重复插入用户消息（`retryLast` + `skipUserTurn`）。
- **P0-3 API base 自适应（`api.ts`、`client/e2e/*`）**：
  - `getApiBase()` 顺序：`localStorage.entelechy_api` 显式覆盖 → 非开发端口（非 5173/1420）的 http(s) 页面使用 `window.location.origin`（后端托管于 18755 时自动化/记忆首屏不再 `Failed to fetch`）→ 开发默认 `localhost:8000`；Tauri 仍由 Shell 注入 sidecar 地址。
  - e2e mock 脚本显式写入 `entelechy_api=http://localhost:8000`，保持离线门禁确定性。
- **P1-4 命名与导航统一（`Sidebar.tsx`、`strings.ts`、`App.tsx`）**：
  - 统一主术语：新建任务 / 任务中心 / 定时任务 / 能力中心 / 记忆中心；命令面板复用同一套 rail 文案，`app.cmd.new`、快捷键说明同步为「新建任务」。
  - 侧栏新增一级「任务中心」入口；「更多」新增「轨迹检查」（桌面侧栏可达），保留文件/代码/网关。
- **P1-5 能力中心（`SkillsPanel.tsx`、`06-panels.css`、`10-paper.css`）**：
  - 卡片改为「主体 `<button class="capability-card__hit">` + 独立操作按钮」，移除 `role="button"` 包裹内嵌按钮；实测能力页与详情弹窗 axe 违规从 21 处 `nested-interactive` 降为 0（light/dark 均 0）。
  - 详情弹窗补齐来源/版本/作者/分类/本地路径/启用状态开关/权限与能力/示例触发词；内置 16 个技能提供中英双语标题与描述（`cap.skill.*`）。
  - 计数与 tab 边界修正：「本地技能 N」与「我的技能 N」按当前 scope 计算，不再出现「我的技能 0」却列出用户技能；支持 Esc 关闭、遮罩关闭与焦点陷阱。
- **P1-6 记忆中心/自进化面板（`EvolutionPanel.tsx`、`api_server.py`、`api.ts`）**：
  - 经验/反思/技能列表按 20 条分页（「加载更多」+「显示 shown / total」）、长文本折叠展开、关键词搜索、成功/失败筛选；记忆 tab 支持已归档开关、每页 10 条、当前结果计数。
  - 208 徽标补充 `title` 与 `aria-label`（「共 N 条经验记录」）；经验/记忆支持弹窗编辑（替代 `window.prompt`）、归档、删除确认；反思支持编辑/删除；技能支持编辑摘要/归档；四类数据均支持导出 JSON。
  - 后端新增 `PATCH/DELETE /evolution/reflections/{id}`、`PATCH/DELETE /evolution/skills/{name}`（删除为移入 `_archive/`），`/memory/search` 返回 `archived` 标记。
- **P1-7 定时任务产品化（`AutomationsPanel.tsx`）**：
  - 有任务时列表优先展示（统计条 + 我的定时任务），模板收进「展开/收起模板」；空态展示引导文案 + 模板。
  - 每行补充真实执行模型、本机时区、通知渠道、失败原因（`auto-card-error`）、启停（`role="switch"`）、立即运行、运行历史（最近 5 次说明）与删除二次确认。
  - 新建弹窗移除虚假的 auto/fast/quality 模型选择，改为展示实际配置模型；补充时区、运行环境、通知渠道与「暂不支持自定义 Cron」说明；支持 Esc 关闭 + 焦点陷阱。
- **P1-8 权限与安全感知（`ChatPanel.tsx`、`StatusPanel.tsx`、`App.tsx`、`ConfirmDialog.tsx`）**：
  - 权限模式重命名并补充风险说明：逐次确认 / 自动执行可逆操作 / 完全自主 / 仅规划；选择「完全自主」弹出风险确认对话框（Esc/遮罩/焦点陷阱），当前模式为完全自主时显示风险提示。
  - 新增 `GET /sandbox/status` 与 `GET/POST /workspace/trust` 前端接线：工作台「权限边界」展示沙箱可用/降级/不可用、默认联网、工作区信任状态与信任/取消信任按钮；权限菜单底部同步展示沙箱与工作区状态。
- **P1-9 工作台与会话管理（`App.tsx`、`Sidebar.tsx`）**：
  - 任务运行中首个 `action` 或 `deliverables` 到达时自动打开成果工作台（每次运行仅自动打开一次，用户手动关闭后不反复打扰）。
  - 侧栏空态紧凑化（`side-empty` 缩小内边距/字号）；会话支持本地置顶、归档（`entelechy_pinned_sessions_v1` / `entelechy_archived_sessions_v1`）、取消归档、删除，搜索覆盖标题与预览，置顶优先排序。
- **P1-10 可观测入口（`Sidebar.tsx`、`StatusPanel.tsx`）**：侧栏「更多」新增「轨迹检查」；工作台「运行观测」新增「打开轨迹检查器」按钮。
- **P2-11 Esc/遮罩/焦点陷阱统一（`lib/focus.ts`、各面板）**：
  - 新增共享 `useEscape`；侧栏「更多」/项目菜单/会话菜单/新建项目弹窗、输入框全部下拉与澄清卡、能力详情/新建伙伴、定时任务弹窗、记忆编辑弹窗统一支持 Esc 关闭；新增共享 `ConfirmDialog`（Esc + 遮罩 + 焦点陷阱）。
- **P2-12 深色主题与首页（`10-paper.css`）**：
  - 深色 token 从近纯黑+冷金改为「暖色夜纸」分层（`--bg:#17140f`、`--surface-0:#1e1a14`、羊皮纸墨色强调 `--accent:#e3d2ae`），并统一旧版冷灰/蓝灰覆盖层，使深浅两套主题同属纸面工坊家族。
  - 首页 hero 紧凑化：品牌标 60→48px、标题 `clamp(26px,2.8vw,34px)`、副标题与间距收紧、最近继续上移。
- **P2-13 模型选择器（`lib/models.ts`、`ChatPanel.tsx`、`TopBar.tsx`、`SettingsPanel.tsx`）**：
  - `/config/models` 的 `has_key` 透传至选择器：分组显示「已配置 Key / 未配置 Key」，不可用模型置灰并标注「去配置」，点击直接打开设置；当前模型未配置时 chip 警告。
  - 模型项展示能力标签（快速 / 推理 / 长上下文 / 通用，按模型 id 启发式，不伪造上下文窗口数值）；设置页 provider 选项同步标注未配置。
- **P2-14 i18n 收尾（`AutomationsPanel` / `SkillsPanel` / `CodePanel` / `GatewayPanel` 及 `code/*`、`gateway/*` 子模块）**：
  - 四大面板与 6 个子模块全部迁移 `strings.ts`（新增 `cap.*`、`auto.*`、`code.*`、`gw.*` 等中英键），面板代码中不再硬编码中文 UI 文案（仅保留对后端错误串 `过期` 的数据判断）；时间格式统一走 `localeTag()`。
- **P2-15 本机定位（`Sidebar.tsx`、`strings.ts`）**：左下角由「已登录 · 个人空间 / 超哥」改为「本机工作区 / 本地配置 · 数据不出设备」，与「本地存储 · 数据不出设备」一致；首页问候不再硬编码人名。
- **测试**：新增 `tests/test_w79_ui_audit_fixes.py` 14 项（P0-P2 静态契约 + 记忆归档标记/反思编辑删除/技能摘要编辑归档端点）；新增 Vitest `api.base.test.ts`（4）、`SkillsPanel.test.tsx`（2，含无嵌套交互与 Esc 关闭）、`Sidebar.test.tsx`（2）、`AutomationsPanel.test.tsx`（3）、`EvolutionPanel.test.tsx`（2）；同步更新既有静态断言（w18/w19/w21/w23/w24/w26/w47/w57）与 `strings.test.ts`；后端全量 **2070 passed / 2 skipped**。
- **前端门禁**：Vitest **23 文件 79 用例**、typecheck、ESLint 0/0、vite build、`scripts/a11y_audit.py` PASS、`A11Y_AXE_PASS`（三界面 0 违规）、能力页/详情弹窗额外 axe 检查 0 违规（light/dark）、`VISUAL_BASELINE_PASS`（基线已按有意视觉变更更新）。
- **已知边界（如实说明）**：`client/e2e/w09_ui_smoke.py` 仍引用 1.6 之前已移除的 `.execution-summary__state`（1.7 起即已过期，不在发布门禁链路中）；ChatPanel/StatusPanel 等仍残留少量未迁移的硬编码文案（本批按审查范围完成 4 大面板与子模块）；技能「启用开关」对内置/用户技能为只读状态，仅已安装市场技能可切换（受后端能力限制）；深色主题与 hero 视觉变更已更新视觉基线。

## [1.7.0] - 2026-12-23
### 平台化收敛（P2）：legacy 隔离与主链路收敛 + 评测回归门禁 + 工具 schema 校验 + API 拆分 + 前端 i18n/会话窗口
- **P2-8 legacy 收敛（`entelechy/legacy/agent.py`、`core/session_runtime.py`、`api_server.py`、`swarm/parallel.py`、`research/deep_research.py`）**：
  - 删除 `entelechy/core/agent.py`（3,456 行），原 legacy `ReActAgent` 实现迁至独立兼容层 `entelechy/legacy/agent.py`（`entelechy/legacy/__init__.py` 导出），仓库与测试全部引用改为 `entelechy.legacy.agent`；`entelechy/__init__.py` 保留公开导出兼容。
  - 后台任务切原生内核：新增 `NativeBackgroundAgent`（`run_native_task_once` 同模块）：在 `NativeAgentRunner` 上运行，把 `run.phase`/`tool.started`/`tool.completed`/`run.plan_*`/`run.quality_report` 翻译为 `BackgroundTaskManager` 消费的 legacy JSON 行（phase/action/observation/plan/quality/answer/error），并暴露 `CheckpointManager` 所需的会话/缓存状态属性；`api_server._background_agent_factory` 改为返回该适配器，不再实例化 legacy `ReActAgent`。
  - API 端点切原生：`POST /remote/execute` 改用 `run_native_task_once`；`GET /trace` 返回最新原生 run 的 inspector（无 run 时回退 trace_history）；`GET/POST /checkpoint`、`/checkpoint/save`、`/checkpoint/restore` 改用 RunStore 原生 checkpoint（列表/标记/按 seq fork 恢复）；删除 `_get_agent_for_session` 与 api_server 对 legacy agent 的模块级导入。
  - `ParallelSwarm._run_one` 改用原生内核（独立 scratch 工作区 + 独立 RunStore + `AgentRuntimePolicy`），`/swarm/retry` 的 manifest 重试继续可用；`research/deep_research.py` 移除未使用的 legacy 导入。
  - 剩余 legacy 边界（如实说明）：交互式 CLI `main.py`、`core/subagent.py`、`core/container_agent.py`、`core/agent_pool.py`、`web_ui.py` 仍引用隔离的 `entelechy.legacy.agent`（非桌面/API 主链路）；后续 CLI 迁移完成后可整体移除 legacy 包。
- **P2-9 评测回归门禁（`benchmarks/eval_gate.py`、`scripts/release.sh`）**：
  - 新增记分卡完整性校验（meta.label、overall∈[0,1]、tasks 非空且 id 唯一、任务分∈[0,1]）与版本间回归对比：默认取版本序最后两张记分卡，overall 降幅 >0.05 失败、单任务降幅 >0.2 失败、候选缺失基线任务失败；支持显式 `--baseline/--candidate`、`--min-overall`、`--json`，退出码 0/1。
  - `release.sh` 在 pytest 之后新增「Benchmark scorecard regression gate」步骤，实机发布前强制校验；当前仓库记分卡校验 `EVAL_GATE_PASS baseline=1.2.0 candidate=1.3.0 count=4`（overall +0.127）。
- **P2-10 技术债与体验（`entelechy/tools/schema_validation.py`、`entelechy/api/observability.py`、前端）**：
  - 工具参数 schema 校验：新增轻量 JSON Schema 子集校验（type/required/properties/enum/items/additionalProperties/minLength/maxLength/minimum/maximum，正确区分 bool 与 int），在 `Executor._execute_checked` 中于权限/审批/执行之前校验并返回可恢复的明确错误；不引入新依赖。
  - api_server 拆分：新增 `entelechy/api/observability.py`（`register_observability_routes`），承接 `/runs/{id}/inspector`、`/benchmarks/scorecards`、`/plugins`、`/plugins/install`、`/skills/curate`、`/checkpoint*`、`/trace` 共 9 个端点；`api_server.py` 6,134→5,949 行（-185），`create_app` 通过路由注册函数挂载。
  - 前端 i18n 剩余面板：`TaskCenterPanel`、`EvolutionPanel`、`FileBrowser` 全量迁移 `strings.ts`（新增 `tasks.*`/`evo.*`/`fb.*` 中英键，`useLocale` 驱动、`localeTag` 格式化时间、任务状态/动作/空态/提示/记忆检索等全部走 key）。
  - 会话窗口渲染：`ChatPanel` 对超长会话按 60 条窗口渲染（仅渲染最新窗口，隐藏数 >0 时显示「加载更早消息」按钮，每次 +60），新增纯函数 `client/src/lib/turnWindow.ts` 与 `turnWindow.test.ts` 3 项。
- **测试**：新增 `tests/test_w76_eval_gate.py` 5 项（仓库记分卡加载与门禁通过、结构非法拒绝、overall/任务回归与缺失任务、显式文件与 min_overall、CLI JSON 与退出码）、`tests/test_w77_schema_validation.py` 3 项（类型/必填/枚举/嵌套/边界与格式化截断、Executor 在执行前拒绝非法参数且不调用 handler）、`tests/test_w78_legacy_convergence.py` 4 项（core/agent.py 已移除且生产模块无 legacy 导入、NativeBackgroundAgent 事件流、`run_native_task_once` 走原生 RunStore、原生 checkpoint/trace API）；`tests/test_vscode_integration.py` 的 folder 语义测试改验证 `_get_native_runtime`；后端全量 **2056 passed / 2 skipped**（2058 collected）。
- **前端门禁**：Vitest **18 文件 66 用例**、typecheck、ESLint 0/0、vite build、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`（三界面 0 违规）、`VISUAL_BASELINE_PASS`（diff 0.0001）。
- **验证说明**：本批为平台化收敛与门禁/技术债，未改动模型策略，未重跑五基准（引用 `benchmarks/scorecards/v1.3.0.json`，overall 0.927）；`eval_gate` 已对现有 4 张记分卡执行回归校验并写入 release 流水线。未伪造基准数字。
- **已知边界（如实说明）**：i18n 仍剩余 `AutomationsPanel`/`SkillsPanel`/`CodePanel`/`GatewayPanel` 四个大面板（本批完成 TaskCenter/Evolution/FileBrowser）；会话窗口为定长切片窗口而非可变高度虚拟列表；`api_server.py` 仍保留大量 legacy 路由未拆；legacy `main.py` CLI 与容器/子代理兼容类仍依赖 `entelechy.legacy.agent`。
- **发布**：`scripts/release.sh --version 1.7.0` 成功（FINAL_PACKAGED_SMOKE_PASS、RELEASE_OK），App/后端/VSIX 均 1.7.0；`/health` 返回 degraded/needs_setup（本机 provider=kimi 无密钥，属配置态；database healthy）。

## [1.6.0] - 2026-12-23
### 能力纵深（P1）：原生子代理/后台作业/共享任务板 + 插件与协议边界 + 记忆自进化接线 + 轨迹检查器/开发者面板
- **P1-4 子代理与后台任务（`entelechy/core/native_subagent.py`、`native_jobs.py`、`task_board.py`、`tools/__init__.py`、`tools/profiles.py`）**：
  - 原生子代理 `run_subagent(parent_runner, task, name, tools, max_iterations, max_tool_calls)`：在独立 session/run 中通过原生内核执行（`<parent>:sub:<name>:<hex>`），只回传结构化结论（发现/证据或产物路径/未决问题）；`AllowlistExecutor`/`AllowlistRegistry` 按白名单裁剪工具，越权调用在 executor 层直接拒绝并返回 `ExecutionResult`；父 run 追加 `run.subagent` 事件记录父子关系。
  - 原生并行团队 `run_parallel_subagents(...)`：按角色（researcher/analyst/writer/critic 或自定义 roles）并发扇出原生子代理并合并结论；`parallel_solve` 工具在原生 runner 上下文中改走 native 引擎（返回 `engine: "native"`），脱离 runner 的旧调用仍回退 `ParallelSwarm`；`POST /swarm/run` 端点也切换到原生引擎（返回 `engine: "native"`）。
  - 后台作业 `NativeJobManager`（与 RunStore 同库 SQLite 表 `native_jobs`）：`submit/get/list/wait/cancel/shutdown`，进程重启时把遗留 queued/running 标记为 interrupted，结果持久化（status/result/error/iterations）；工具 `spawn_job`、`job_status`。
  - 共享任务板 `SharedTaskBoard`（表 `agent_task_board`，状态 pending/in_progress/blocked/done/cancelled，`add/get/list/update/claim/complete`）+ 工具 `task_board`（add/list/claim/complete/update），支持父子代理协作的 Kanban 语义。
  - 定时能力沿用 1.5.0 已切到 `NativeAgentAdapter` 的自动化引擎（`tests/test_w71_kernel_cutover.py` 覆盖）；新增四个工具（内置工具 109→113），`delegate_task`/`spawn_job` 副作用域为 `delegation`、`task_board` 为 `state_write`、`job_status` 只读。
- **P1-5 插件与协议边界（`entelechy/core/plugin_system.py`、`tools/mcp_manager.py`、`protocol/acp_server.py`、`sdk.py`、`core/skill_manager.py`、`api_server.py`）**：
  - 插件 manifest（`plugin.json`）：`engines.entelechy` 语义化版本约束（`>=`/`>`/`<=`/`<`/`=`/`^`/逗号组合/`*`，支持 2/3 段版本）、`version_satisfies`、`PluginManager.discover/install_from_directory/set_enabled/load_into`；不兼容插件安装直接拒绝（`PluginError`），已存在的不兼容插件在 discover 中标记 `compatible: false` 且加载时跳过并记入 errors；插件工具以 `source="plugin:<name>"` 注册，单插件加载失败隔离；API `GET /plugins`、`POST /plugins/install`。
  - MCP OAuth 与按需加载：`MCPServerConfig.from_oauth(name, url, token/token_env, extra_headers)` 缺失 token 时 fail-closed 抛错，生成 `Authorization: Bearer ...`；`add_server(config, lazy=True)` 延迟工具发现，`invoke_tool` 首次调用未命中时按需发现再路由。
  - ACP server（`entelechy/protocol/acp_server.py`）：JSON-RPC 2.0 最小协议（`initialize`/`session/new`/`session/prompt`/`session/cancel`，错误码 -32601/-32602/-32002/-32000，通知无响应，stdio 循环与 `python -m entelechy.protocol.acp_server --url ...` 入口），可桥接任意 runner_fn 或默认走本地 HTTP `/task`。
  - 轻量 SDK（`entelechy/sdk.py`）：`EntelechyClient` 封装 `health/version/run_task/chat/inspector/scorecards`（可注入 httpx client，便于测试与本地脚本集成）。
  - 技能格式对齐 agentskills.io（`SkillManager`）：`SKILL.md` 解析 `license`、`allowed-tools`（并入 `tools_required`）、`compatibility`；新增 `export_agentskills(name, target_dir)` 与 `install_agentskills(source_dir)`（强制 name+description，往返保真）。
- **P1-6 记忆与自进化主循环接线（`entelechy/memory/user_files.py`、`core/memory_bootstrap.py`、`core/runner.py`、`core/skill_curator.py`、`api_server.py`）**：
  - 人类可读长期记忆 `UserMemoryFiles`（`MEMORY.md` / `USER.md`）：`append_memory/append_user`（`- ` 前缀、去重、按字符上限淘汰最旧行、原子写）、`replace_*`、`render()`、`curate(max_lines)`、`stats()`；默认根 `ENTELECHY_MEMORY_DIR` 或 `~/.entelechy/memory`。
  - `build_layered_memory` 注入 MEMORY.md/USER.md 段（仅当显式传入 `memory_dir`，避免测试/隔离运行读写宿主家目录），返回 `user_memory_chars`；`api_server._build_runner_for_run` 显式传入 `memory_dir` 与 `skill_dir`。
  - Runner 新增 `AgentRuntimePolicy.enable_learning_loop`（默认开启）与 `_post_run_learning`：成功收尾后记录 episode（EpisodicStore）→ 对 `auto_capabilities` 中存在的技能调用 `SkillMemory.record_usage` → 质量未通过/存在缺口时把失败教训写入 MEMORY.md → 追加 `run.learning` 事件（含 episode_id/skills/memory_note）。
  - 技能策展 `curate_skills` / `restore_skill`：归档超期未用或低成功率技能到 `<skill_dir>/_archive/` 并写 `.archive_provenance.json`（记录归档时间/原因/使用次数/成功率/来源），跳过 pinned/protected，支持 dry_run 与可逆恢复；API `POST /skills/curate`。保留既有 `PromotionGate` 人工证据门禁作为 Entelechy 的差异点（未绕过、未放宽）。
- **P1-7 轨迹检查器与开发者面板（`entelechy/core/trace_inspector.py`、`api_server.py`、`client/src/components/TracePanel.tsx` 等）**：
  - `build_run_inspector(store, run_id, include_messages, max_result_chars, tools_schema)`：纯事件溯源重建每轮 `model.response` 的 prompt（`derive_messages_from_events(upto_seq=...)`，消息数/角色统计/最近 12 条预览）、挂接工具调用（状态/成功标记/参数与结果预览/耗时 ms/重试次数）、汇总统计（轮次/工具数/错误数/总耗时/事件计数/质量门禁/执行报告）与可选工具 schema 快照（工具数/名称/序列化字符数）。
  - `load_scorecards()` 读取 `benchmarks/scorecards/*.json` 汇总记分卡中心；API `GET /runs/{run_id}/inspector`、`GET /benchmarks/scorecards`。
  - 前端新增 `TracePanel`（Rail 新增「轨迹检查」入口）：手动输入 run_id 或选择当前会话最近运行，展示统计卡片、Schema 快照、逐轮 Prompt 消息、工具调用耗时/参数/结果与基准记分卡；`api.ts` 增加 `getRunInspector`/`getScorecards` 类型与请求函数，`strings.ts` 新增 `rail.trace.*` 与 `trace.*` 中英键，`09-workbench.css` 新增轨迹面板样式（字号均 ≥12px 以通过无障碍静态审计），配 `TracePanel.test.tsx`。
- **测试**：新增 `tests/test_w72_native_agents.py` 9 项（子代理隔离上下文与父事件、AllowlistExecutor 越权拦截、越权调用不进基础 executor、delegate_task handler、parallel_solve 原生扇出、/swarm/run 原生引擎端点、NativeJobManager 生命周期/持久化/取消、spawn_job/job_status、共享任务板与工具）、`tests/test_w73_protocol_plugins.py` 9 项（版本约束、插件安装/发现/加载/禁用/重复安装、不兼容拒绝与标记、MCP OAuth fail-closed、lazy 按需发现、ACP 协议流、SDK 对 API、agentskills 往返与缺 description 拒绝）、`tests/test_w74_memory_curator.py` 4 项（MEMORY/USER 追加去重截断策展、分层记忆注入、runner 学习闭环与失败教训、技能策展归档/跳过 pinned/恢复/dry_run/低成功率）、`tests/test_w75_trace_inspector.py` 3 项（检查器轮次/工具/耗时/schema、记分卡加载、API inspector/scorecards/plugins/curate）；`tests/test_w03_tool_profiles_harness.py` 工具数 109→113；`tests/test_w04_runner.py` 终态事件断言兼容尾部 `run.learning`；后端全量 **2044 passed / 2 skipped**（2046 collected）。
- **前端门禁**：Vitest **17 文件 63 用例**、typecheck、ESLint 0/0、vite build、`A11Y_AXE_PASS`（0 违规）、`VISUAL_BASELINE_PASS`（diff 0.0001）、`scripts/a11y_audit.py` PASS。
- **验证说明**：本批为能力纵深与可观测/协议层新增，未改动既有基准策略，未重跑五基准（上一版记分卡仍为 `benchmarks/scorecards/v1.3.0.json`，overall 0.927）；所有新增能力均以确定性契约/端到端测试验证，未伪造基准数字。
- **已知边界（如实说明）**：legacy `ContainerAgentPool` 与 `SwarmV2` 类仍未接入原生主路径（原生侧以独立 session/run + `AllowlistExecutor` + `NativeJobManager` 提供隔离与并发；`parallel_solve` 与 `/swarm/run` 已切 native 引擎，`/swarm/retry` 仍依赖 legacy manifest 重试）；MCP OAuth 仅支持静态 Bearer header（不含交互式 OAuth 授权/刷新流程）；ACP 实现最小协议子集（initialize/session.new/session.prompt/session.cancel）；插件为本地信任目录加载（无独立沙箱）。
- **发布**：`scripts/release.sh --version 1.6.0` 成功（FINAL_PACKAGED_SMOKE_PASS、RELEASE_OK），App/后端/VSIX 均 1.6.0；`/health` 返回 degraded/needs_setup（本机 provider=kimi 无密钥，属配置态；database healthy）。

## [1.5.0] - 2026-12-23
### 架构地基（P0）：内核 seam 化 + 会话事件溯源 + 沙箱 fail-closed + legacy 主链路切流
- **P0-1 内核 seam 化与依赖倒置（`entelechy/core/kernel.py`、[session_runtime.py](entelechy/core/session_runtime.py)）**：
  - 新增六个可替换契约（`ModelGatewayPort` / `ToolExecutorPort` / `SessionStorePort` / `SandboxPort` / `ApprovalPort` / `AgentLoopPort`）与唯一组装点 `KernelServices`（`validate()`、`isolation_report()`）、`build_kernel_services()`、`create_runner()`、`NativeAgentLoop`；`NativeAgentRunner.kernel` 记录所属服务束，新增实现只需满足协议即可替换（不照搬微内核/插件树）。
  - 新增 `NativeSessionRuntime`（config/llm/executor/registry/model_router/permissions/sandbox）、`build_native_runtime()`、`build_model_router()`、`native_chat_reply()`、`NativeAgentAdapter`（自动化一次性 `run()` 适配）。
  - `api_server._build_runner_for_run` 改为「原生运行时 + kernel 组装」，不再默认创建 legacy `ReActAgent`（若存在已缓存的 legacy agent 或测试桩仍兼容回退）；`/chat` 与 `/task` 默认路径切到原生（`/chat` 走 `native_chat_reply`，`/task` 走 kernel runner），自动化引擎改用 `NativeAgentAdapter`。
- **P0-1 legacy 收敛（原 W16「切流→观察→删除」走到切流+观察）**：主桌面链路（`/task/stream`）、`/chat`、`/task`、定时自动化已切流原生内核，默认路径不再实例化 `core/agent.py`；观察期保留的 legacy 依赖仅：后台任务（依赖 `run_stream` 与 legacy checkpoint 内部结构，使用独立 `_background_agent_factory`）、子代理/Swarm/深度研究/容器代理/agent pool/web_ui。删除 `core/agent.py`（3,456 行）放到观察期结束后下一批执行。
- **P0-2 会话事件溯源（`entelechy/core/session_events.py`、`run_store.py`、`runner.py`、`api_server.py`）**：
  - 每条 `run_messages` 写入在同一事务内追加 `message.appended` 事件（含 role/content/tool_call_id/tool_calls/created_at，统一脱敏）；新增 `derive_messages_from_events()` 纯事件折叠（支持 `run.rewound` 回退边界与 `upto_seq`）；`RunStore.derive_messages()` 以事件为唯一真源（旧 run 自动回退 `run_messages` 投影）；Runner `_messages()` 改为从事件派生（失败自动回退）。
  - 新增 `checkpoint_run()` / `list_checkpoints()`（`run.checkpoint` 事件，seq 即回滚地址）、`rewind_run()`（只追加 `run.rewound` 事件 + 从事件重建 `run_messages` 投影，拒绝活跃 run，事件永不删除）、`fork_run()`（回放 `at_seq` 前事件生成 paused 新 run，跳过终态事件并写 `run.forked`）、`rebuild_messages_projection()`。
  - API：`GET /runs/{id}/checkpoints`、`POST /runs/{id}/checkpoint`、`POST /runs/{id}/rewind`、`POST /runs/{id}/fork`。
- **P0-3 沙箱 fail-closed 与隔离完整性报告（`entelechy/core/sandbox_backend.py`、`seatbelt.py`、`sandbox.py`、`tools/shell.py`、`tools/code_execute.py`）**：
  - 新增统一后端解析 `resolve_sandbox_backend()` / `wrap_command()`：macOS Seatbelt → Linux bubblewrap → 受限子进程；完整性 `full`（seatbelt/bwrap/docker）/`partial`（restricted_subprocess）/`none`（显式关闭）。
  - Seatbelt 读收紧：拒绝读取 `~/.ssh`、`~/.aws`、`~/.gnupg`、`~/.kube`、`~/.docker`、`~/.config`、`~/.entelechy`（仅放行 `science-venv` 与 `mplconfig` 读取）、`~/Library/Keychains`、`~/Library/Application Support`、`~/.netrc`、`~/.git-credentials`、shell history、`~/.npmrc` 等敏感路径；写仍限定 workspace + system tmp；网络默认拒绝。
  - `Sandbox`：`SandboxResult.isolation` 与 `isolation_report()`；subprocess 模式自动套用 Seatbelt/bwrap（网络默认禁，matplotlib 缓存落到 tmp）；Docker 的 `WHITELIST` 网络策略改为 fail-closed（`--network=none`，不再放行全部）。
  - `shell_execute`：返回 `isolation`/`isolation_integrity`，高危命令在无 OS 后端时 fail-closed；`code_execute`：返回 `isolation`/`isolation_integrity`，Docker 不可用时在 Seatbelt/bwrap 保护下运行；网络默认拒绝。
- **测试**：新增 `tests/test_w69_event_sourcing.py` 8 项（消息事件唯一真源、checkpoint/rewind 只追加与投影重建、活跃 run 拒绝、fork 分支、旧 run 回退、Runner 派生+回退、事件折叠边界、API 端点）、`tests/test_w70_security_redteam.py` 15 项（后端解析/完整性、Seatbelt 读收紧、写越界拦截、网络拒绝、高危 fail-closed、blocked 命令、降级低危放行、code_execute 逃逸拦截与隔离报告、SSRF、脱敏文本/值/存储、路径守卫）、`tests/test_w71_kernel_cutover.py` 8 项（协议校验/坏组件拒绝、kernel 组装与运行、NativeAgentLoop、native_chat、/chat 与 /task 不再建 ReActAgent、`_build_runner_for_run` kernel 化、自动化 NativeAgentAdapter）；`tests/test_w02_run_store.py` 并发事件数断言更新（message.appended 事件）；后端全量 **2019 passed / 2 skipped**（2021 collected）。
- **验证说明**：本批为架构与安全重构，未重跑五基准（能力策略未变，基准工具链离线契约测试全部通过；上一版基准见 `benchmarks/scorecards/v1.3.0.json`，overall 0.927）。前端无改动，沿用 1.4.0 门禁（Vitest 16 文件 58 用例、typecheck、ESLint 0/0、build、A11Y_AXE_PASS、VISUAL_BASELINE_PASS）。
- **发布**：`scripts/release.sh --version 1.5.0` 成功（FINAL_PACKAGED_SMOKE_PASS、RELEASE_OK），App/后端/VSIX 均 1.5.0；`/health` 返回 degraded/needs_setup（本机 provider=kimi 无密钥，属配置态；database healthy）。

## [1.4.0] - 2026-12-23
### 第4批领域纵深（C8–C12）：数据 kernel、论文流水线、应用开发闭环、PPT 渲染 QA、研究提速
- **C8 数据 kernel**：新增 `entelechy/tools/data_sql.py` 的 `duckdb_query` 工具（DuckDB 优先、缺失自动回退 SQLite 引擎；只允许单条只读 SELECT/WITH；CSV/TSV/JSON/Excel 自动注册为表（按文件名）或 `sources` 映射；返回 columns/rows/row_count/truncated/tables/engine）与 `entelechy/tools/data_viz.py` 的 `make_chart` 声明式图表（bar/barh/line/pie/scatter/hist/area，x/y/agg/group_by/top_n/标题/文件名，CJK 字体自动配置，改参数再调即得编辑后的新图，PNG 落盘工作区）；`run_python_analysis` 内核状态改为 `try/finally` 持久化（即使代码中途报错也保留变量/DataFrame），新增 `kernel_reset` 工具清空会话内核；表格预览沿用 W12 `artifacts/preview.py` + `ArtifactPreview` 的 table 预览。
- **C9 论文流水线**：新增 `entelechy/core/paper_pipeline.py` + 工具 `paper_outline`（从任务文本解析/生成章节大纲：字数预算、引注目标、摘要要点、可用来源、写作纪律）与 `paper_build`（title/abstract/keywords/authors/sections（段落/要点/表格 headers+rows+caption）/references → 规范排版 docx：中文字体与字号、标题层级、表格网格、编号参考文献；返回 stats（字数/章节/参考文献/表格）与 citation_audit（缺失引注 [n]、未引用文献、重复/不一致警告））；paper 契约更新为「检索 ≤15 次 → paper_outline → 分节撰写 → paper_build 按其 warnings 修复」，与 C3 paper rubric 闭环。
- **C10 应用开发闭环**：新增 `entelechy/tools/app_dev.py` + 工具 `app_scaffold`（html 单文件应用（可选 localStorage 持久化）/python-cli/flask-api 可运行骨架，含入口与测试）、`app_check`（白名单自检：py_compile、pytest、node --check、HTML 结构与内联脚本语法，返回 checks/errors/fix_hints）、`apply_patch`（unified diff hunk 级接受：可指定 1-based `hunks` 子集、路径限定工作区内、任一 hunk 不匹配则整体不写入）；app 契约补充脚手架/精确补丁/自检纪律；core profile 工具 schema 预算 10000→12000（内置工具 101→109）。
- **C11 PPT 渲染 QA 与模板库**：C3 ppt rubric 新增 `visual_render` 项（`audit_pptx_render` 几何 + 渲染像素审计：error 级问题判失败并带问题描述，无可用渲染器时跳过，可被 rubric 修复闭环定向修复）；模板库扩充：PPTX 新增 `pitch`（金）/`forest`（森林绿，新主题）/`coral`（珊瑚橙，新主题），DOCX 新增 `paper`（学术论文）/`proposal`（项目方案），共 9 个 PPTX + 5 个 DOCX 内置模板。
- **C12 研究提速**：新增 `entelechy/tools/search_cache.py`（web_search/web_fetch 进程内 TTL 缓存，`ENTELECHY_SEARCH_CACHE` / `ENTELECHY_SEARCH_CACHE_TTL` 控制，默认 1800s / 256 条，命中返回 `cached: true`，错误不缓存，统计 hits/misses/stores/evictions）并接入工具处理器；新增 `entelechy/research/report_styles.py`（academic/executive/consulting/brief/default 五种报告风格，按任务措辞识别并注入 research/paper 执行上下文）；新增 `entelechy/core/cost_estimate.py` 与 `GET /cost/estimate`（按任务类型与文本长度确定性预估轮次/工具/输入输出 tokens/费用）。
- **测试**：新增 `tests/test_w64_data_kernel.py` 9 项（SQL 聚合/只读拦截/截断与错误/显式映射/图表生成与编辑/分组 TopN/非法参数/内核报错保留状态与 reset/工具注册元数据）、`tests/test_w65_paper_pipeline.py` 8 项（章节解析/大纲预算/引用审计/docx 结构与 rubric 全过/缺失引注警告/参数校验/工具注册/handler 端到端）、`tests/test_w66_app_dev.py` 9 项（html/python-cli/flask 脚手架+自检、语法错误提示、HTML 结构提示、diff 解析、hunk 子集应用、原子性与越界拦截、注册）、`tests/test_w67_domain_polish.py` 10 项（渲染项通过/失败/跳过、模板扩充与配色、风格识别与注入、缓存命中/错误不缓存/开关、成本预估与接口）；`tests/test_w03` 内置工具数 101→109；后端全量 **1988 passed / 2 skipped**（1,990 collected）。
- **验证**：1.4.0 与 1.3.0 共用同一代码基线（git `8778c11`；1.4.0 仅版本/文档变更），五基准见 `benchmarks/scorecards/v1.3.0.json`（overall 0.927：paper_rag 首次 succeeded 11/11、research_rag 4/5 有交付物、ppt_review 6/6 耗时 -67%）。新增领域能力确定性冒烟（真实执行，非模拟）：`duckdb_query`（SQLite 回退）对 `benchmarks/fixtures/capability_v1/sales.csv` 聚合返回 `[['华东',5534712.0],['华北',3983433.52],['华南',3410569.02]]`；`make_chart` 生成 20,856 字节 PNG；`paper_build` 组装 docx 4,308 字/4 节/2 参考文献/1 表格且 citation_audit 一致；`app_scaffold(python-cli)` + `app_check`（py_compile×2 + pytest）`ok=true`；模板库 9 PPTX + 5 DOCX；检索缓存二次调用 `cached=true`（hits=1）。
- **发布**：`scripts/release.sh --version 1.4.0` 成功（FINAL_PACKAGED_SMOKE_PASS、RELEASE_OK），App/后端/VSIX 均 1.4.0；`/health` 返回 degraded/needs_setup（本机 provider=kimi 无密钥，属配置态；database healthy）。

## [1.3.0] - 2026-12-23
### 使用顺畅：C5 只读工具并行 + C6 主路径模型降级/轻任务路由 + C7 Goal 断点续跑 + 收尾护栏
- **C5 只读工具并行（`entelechy/core/runner.py`）**：新增 `_PARALLEL_READONLY_TOOLS` 白名单（web_search/web_fetch/web_extract_structured/file_read/read_file/file_list/get_file_info/get_directory_tree/analyze_spreadsheet/process_document/git_*/memory_search/skill_*/json_query/csv_to_json/yaml_to_json 等）；同一批模型调用内连续只读调用并发执行（默认 4 路，`parallel_readonly_limit` 可配，`enable_parallel_readonly` 开关），结果按批次原始顺序汇总，RunStore 事件由单一写入锁保证序号单调；写工具（file_write/shell_execute/browser_navigate/code_execute/生成类）与需审批项保持串行并切断并发组。
- **C6 主路径模型降级与轻任务路由（`entelechy/core/model_gateway.py`、`entelechy/api_server.py`、`entelechy/config.py`）**：新增 `FallbackModelGateway`：主模型失败（非长度截断）自动按顺序降级到其他健康 profile，返回响应标注 `fallback_from`/`fallback_model`，Runner 落库 `run.model_fallback` 事件并写入 `model.response.model_info` 与 `run.progress`；`routing.auto_fallback`（默认 True）与 `routing.light_profile` 配置；任务规划 `generate_plan` 与上下文摘要 `_summarize_complete` 通过 `light_complete` 路由到便宜模型（失败回落主链路）；长度截断错误不触发降级，保留 Runner 分块恢复语义。
- **C7 Goal 持久化断点续跑（`entelechy/core/goal_store.py`、`api_server.py`、前端）**：与 RunStore 同库新增 `agent_goals` 表（目标/任务/类型/状态/里程碑/进度/工作区/续跑次数）；Runner 在 run 启动、计划创建、进度汇报、暂停、等待审批、成功、失败/预算超限时同步 goal；`RunStore.resume_run` 支持 `budget_exceeded` 回到队列续跑同一 run；新增 `GET /goals`（`resumable_only`）与 `POST /goals/{goal_id}/resume`（暂停/预算超限复用原 run；失败/中断新建「继续上次未完成的任务」run，携带已完成里程碑、未满足验收项与已有交付物；已完成返回 409）；前端启动与完成时查询可续跑 goal，在聊天区展示「上次任务未完成 · 继续上次任务」横幅（`app.resumeGoal.*` 3 键 + `app.toast.goalResumed`），点击恢复会话并跟随 SSE。
- **收尾护栏（解决 1.2.0 基准短板）**：检索/取证硬性配额 `hard_retrieval_quota`（默认自动 `max(4, max_tool_calls//3)`，`retrieval_tool_cap` 可覆写）：超配额或工具预算告急时直接拒绝继续检索（不消耗连续失败预算）并提示转入产出；计划验收门与 rubric 门在轮次/工具余量 ≤2 时不再拦回修复，改为如实交付并附质量报告；resume 后从已落库 `run.plan_gate`/`run.rubric_gate` 事件恢复修复次数，避免审批/暂停后无限重试。
- **测试**：新增 `tests/test_w61_parallel_readonly.py` 5 项（4 路并发耗时、写工具切断并发组、limit=1 串行、白名单判定、配置读取）、`tests/test_w62_model_fallback.py` 11 项（降级切换/成功不降级/全失败/截断不降级/轻任务路由/规划器走 light/适配器包装/Runner trace/摘要走 light/`_select_runner_gateway` 组装）、`tests/test_w63_goal_resume.py` 7 项（完成 goal 持久化、budget_exceeded 可续跑并成功、计划事件派生进度、同 run 更新、API 列表/同 run 续跑/新建续跑 run/已完成 409）、`tests/test_w68_budget_guards.py` 6 项（硬配额拦截并提示产出、关闭配额、自动配额、计划/rubric 门余量护栏、resume 恢复修复次数）；后端全量 **1988 passed / 2 skipped**（1,990 collected）；前端 Vitest 16 文件 58 用例、typecheck、ESLint 0/0、build、`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS`（diff 0.0001）。
- **验证（1.2.0 → 1.3.0 五基准实跑，dots3-note-prev，隔离配置，git `8778c11`）**：overall **0.800 → 0.927**；数据见 `benchmarks/scorecards/v1.3.0.json`：

| 任务 | 1.2.0 | 1.3.0 |
|---|---|---|
| research_rag | budget_exceeded 0/1（0.0），987.3s，58 次工具（无交付物） | budget_exceeded 4/5（0.8），1281.8s，42 次工具（产出 4,854 字报告/27 引注/20 章节，仅来源链接 4<5） |
| data_sales | succeeded 6/6（1.0），233.6s，15 次工具 | succeeded 5/6（0.833），252.6s，21 次工具（总营收数字未命中） |
| app_todo | succeeded 6/6（1.0），166.9s，11 次工具 | budget_exceeded（max_iterations 30/30）6/6（1.0），528.8s，30 次工具 |
| paper_rag | budget_exceeded（30/30）11/11（1.0），1532.3s，37 次工具 | **succeeded 11/11（1.0）**，1099.0s，24 次工具（首次正常收尾） |
| ppt_review | succeeded 6/6（1.0），596.4s，32 次工具 | succeeded 6/6（1.0），197.6s，17 次工具（耗时 -67%） |

  如实说明：paper_rag 首次从预算耗尽变为正常收尾且 11/11；research_rag 恢复交付物（0/1→4/5，硬性配额生效）；ppt_review 耗时下降 67%；overall 0.800→0.927。未达标项：research_rag 仍 30/30 轮耗尽且来源链接仅 4 条（要求 5）、data_sales 总营收未命中、app_todo 因多轮审批/修复仍 30/30 耗尽；G15 的「研究时延 ↓30%」未达成（research_rag 耗时 987s→1282s），模型降级与断点续跑以契约测试验证（未做真实断供注入实跑）。
- **发布**：`scripts/release.sh --version 1.3.0` 成功（FINAL_PACKAGED_SMOKE_PASS、RELEASE_OK），App/后端/VSIX 均 1.3.0；`/health` 返回 degraded/needs_setup（本机 provider=kimi 无密钥，属配置态；database healthy）。
- **说明**：1.3.0 代码基线已包含第 4 批领域纵深模块（C8–C12），其功能与验收见 1.4.0 条目。

## [1.2.0] - 2026-12-23
### 产出质量：C3 分域质量 rubric 验证-修复闭环 + C4 里程碑进度与执行报告
- **C3 分域质量 rubric（`entelechy/core/quality_rubric.py`）**：新增 `RubricItem`/`RubricReport`/`evaluate_rubric`（六域 research/data/app/paper/ppt/general 确定性检查；LLM 评审 `llm_quality_review` 可选辅助，`rubric_llm_review` 默认关闭）：研究（交付物/字数/章节/[n] 引注/来源链接/引用可溯源/时效标注）、数据（报告/图表/数字支撑/统计表述/异常点/可复现分析）、应用（入口/核心逻辑/持久化/冒烟验证/无失败信号）、论文（结构/字数/参考文献/引注一致/数据表格）、PPT（页数范围/图表/版式密度审计/数据落地）、通用（交付文件/回答/无失败信号）。
- **验证→修复→再验证闭环（`entelechy/core/runner.py`）**：交付前评估 rubric；未通过项以结构化反馈（失败项 + 修复建议）注入下一轮模型调用定向修复（`rubric_repair_limit=2`，`enable_quality_rubric` 默认开启）；超限如实带未通过项交付并记录 `run.rubric_gate` 事件；通过后写入 `run.quality_report` 事件与 run 结果 `quality_report`；无计划的通用任务不套 rubric（不打扰纯问答）。
- **质量自检报告（C3.3）**：领域任务交付时在最终回答追加「质量自检报告」（各 rubric 项通过情况、得分、未通过项说明），实现见 `RubricReport.render_text`。
- **C4 执行报告与里程碑体验**：run 结果新增 `execution_report`（目标/任务类型/计划里程碑/交付物真实路径/成功工具计数/检索来源 URL/质量报告/轮次/耗时）；SSE `run.succeeded` 的 done 事件携带 `quality` 与 `execution_report`；`session_replay.project_run` 投影 `quality_report`/`execution_report`；前端新增 `client/src/components/QualityCard.tsx`（rubric 项、评分、交付物、来源链接、工具统计，可折叠）并接入 ChatPanel、App 事件流与回放，`quality.*` 12 个 zh/en 键，配 `QualityCard.test.tsx` 与 replay 测试。
- **测试**：新增 `tests/test_w60_quality_rubric.py` 18 项（六域 rubric 正反例、修复闭环两轮后修复成功、修复上限如实交付、纯问答跳过、SSE 映射与回放投影）；`tests/test_w58_planner.py` 的 C1 用例显式关闭 rubric 门保持聚焦；后端全量 **1946 passed / 2 skipped**；前端 Vitest 16 文件 58 用例、typecheck、ESLint 0/0、vite build、`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS`（diff 0.0001）。
- **验证（1.1.0 → 1.2.0 五基准实跑，dots3-note-prev，隔离配置，git `c1cc349`）**：overall **0.967 → 0.800**；数据见 `benchmarks/scorecards/v1.2.0.json`：

| 任务 | 1.1.0 | 1.2.0 |
|---|---|---|
| research_rag | budget_exceeded 5/5（1.0），1597.3s，58 次工具 | budget_exceeded 0/1（0.0），987.3s，58 次工具（未落盘交付物） |
| data_sales | succeeded 6/6（1.0），308.4s，23 次工具 | succeeded 6/6（1.0），233.6s，15 次工具 |
| app_todo | budget_exceeded（max_iterations 30/30）6/6（1.0），611.4s，30 次工具 | succeeded 6/6（1.0），166.9s，11 次工具 |
| paper_rag | budget_exceeded（max_iterations 30/30）11/11（1.0），1372.7s，60 次工具 | budget_exceeded（max_iterations 30/30）11/11（1.0），1532.3s，37 次工具（3 份 docx 版本） |
| ppt_review | succeeded 5/6（0.833），105.3s，6 次工具（21 页超 slide_range） | succeeded 6/6（1.0），596.4s，32 次工具（18 页达标） |

  如实说明：app_todo 与 ppt_review 从预算耗尽/页数超标变为正常收尾且检查全过（ppt 5/6→6/6）；data_sales 保持满分且耗时下降 24%。但 research_rag 本次实跑把 58 次工具全部花在检索上、未落盘任何交付物（0/1），paper_rag 仍在 30 轮预算耗尽（重复生成 3 份 docx）——说明检索配额与收尾约束仍是软提示，rubric 修复反馈未能阻止预算耗尽。该短板转入 1.3.0：检索工具硬性配额（超出后拒绝并提示转入产出）+ 收尾阶段强制约束。
- **发布**：`scripts/release.sh --version 1.2.0` 成功（FINAL_PACKAGED_SMOKE_PASS、RELEASE_OK），App/后端/VSIX 均 1.2.0；`/health` 返回 degraded/needs_setup（本机 provider=kimi 无密钥，属配置态；database healthy）。

## [1.1.0] - 2026-12-22
### Agent-Harness 能力跃升：C1 意图拆解与计划执行 + C2 长任务 token 预算
- **C1 意图拆解（`entelechy/core/task_planner.py`）**：新增 `Plan`/`Milestone` 结构、`generate_plan`（低温度 0.2、max_tokens 2048、不带工具，解析失败重试 1 次）、`parse_plan`、`plan_gaps`、`plan_execution_context`、`render_plan_markdown`/`render_plan_status` 与 `PLAN_UPDATE_TOOL_SCHEMA`。规划提示注入【工作区】【工具画像】【预算】【可用工具】【用户任务】，要求 3–7 个可验收里程碑、工具名必须取自真实工具清单（禁止自造 `scholar_search` 之类）、检索/取证类调用 ≤ 总预算 1/3、先落盘初稿再补充。
- **领域契约（`entelechy/core/planner_contracts.py`）**：research / data / app / paper / ppt / general 六类执行契约与摘要；research、paper 契约限定 web_search/web_fetch 合计 ≤15 次、deep_research ≤1 次，要求取证足够后立即按用户格式落盘报告/正文初稿。
- **Runner 计划闭环（`entelechy/core/runner.py`）**：核心任务自动规划并注入计划系统消息与真实 `run.phase` 阶段事件；`plan_update` 内部工具由 Runner 拦截落库（不走 executor），产出 `run.plan_created`/`run.plan_progress` 事件；收尾验收门检查 `plan_gaps`，未达标注入修复提示（至多 2 次）后如实上报未完成项；`plan_summary` 写入 run 结果并支持跨 run 恢复进度。规划器自造工具名记为 `unknown_tool` 不消耗连续失败预算；每轮按真实事件注入剩余工具/轮次/检索预算。
- **C2 长任务 token 预算（`entelechy/core/result_budget.py`）**：`budget_tool_result` 对单条工具结果按 token 预算截断（tiktoken 真实计量，保留头尾与截断标记）；上下文压缩阈值支持按模型窗口动态计算（`context_window × 0.55`，显式 `context_compress_at_tokens` 配置优先）；跨 run 交付物摘要注入后续任务上下文。
- **前端计划可视化**：新增 `client/src/components/PlanCard.tsx`（目标/里程碑/验收/交付物/进度/状态），App 与 ChatPanel 接入、replay 回放支持、`plan.*` 21 个 zh-CN/en-US i18n 键，配 `PlanCard.test.tsx`、`replay.test.ts`。
- **五领域能力基准**：新增 `benchmarks/capability_suite_v1.json`（research_rag / data_sales / app_todo / paper_rag / ppt_review 五任务确定性检查）与 `benchmarks/capability_bench.py` 运行器；1.0.3 基线记分卡 `benchmarks/scorecards/v1.0.3.json`（overall 0.733）。
- **测试**：新增 `tests/test_w58_planner.py` 34 项、`tests/test_w59_token_budget.py` 14 项（含规划提示注入真实工具与预算、预算说明进入执行契约、未知工具不消耗失败预算）；后端全量 **1905 passed / 2 skipped**；前端 Vitest 15 文件 54 用例、typecheck、ESLint 0 errors / 0 warnings、vite build、`A11Y_AXE_PASS`（三界面 0 违规）、`VISUAL_BASELINE_PASS`（diff 0.0002）。
- **验证（1.0.3 → 1.1.0 五基准实跑，dots3-note-prev，隔离配置 `ENTELECHY_CONFIG_DIR`）**：overall **0.733 → 0.967**；数据见 `benchmarks/scorecards/v1.1.0.json`（git `1b92f4e`）：

| 任务 | 1.0.3 基线 | 1.1.0 |
|---|---|---|
| research_rag | budget_exceeded 0/1（0.0），1228.4s，60 次工具 | budget_exceeded 5/5（1.0），1597.3s，58 次工具（已产出 12KB 报告） |
| data_sales | succeeded 5/6（0.833），238.2s，10 次工具 | succeeded 6/6（1.0），308.4s，23 次工具 |
| app_todo | succeeded 6/6（1.0），37.2s，1 次工具 | budget_exceeded（max_iterations 30/30）6/6（1.0），611.4s，30 次工具 |
| paper_rag | failed 11/11（1.0），945.8s，49 次工具 | budget_exceeded（max_iterations 30/30）11/11（1.0），1372.7s，60 次工具 |
| ppt_review | succeeded 5/6（0.833），104.0s，9 次工具 | succeeded 5/6（0.833），105.3s，6 次工具（21 页超 slide_range） |

  如实说明：内容分在 research_rag（0.0→1.0）与 data_sales（0.833→1.0）提升；但 research_rag / app_todo / paper_rag 三项以 `budget_exceeded` 收尾（检查项满分但未输出最终回答，耗时上升），说明检索与验证节制的软约束尚未完全生效，留待 1.2.0 以硬性配额与收尾阶段约束解决。
- **发布**：`scripts/release.sh --version 1.1.0` 成功（FINAL_PACKAGED_SMOKE_PASS、RELEASE_OK），App/后端/VSIX 均 1.1.0，`/version` 返回 `{"app":"entelechy","version":"1.1.0","api":"1.1.0"}`；`/health` 当前返回 `degraded/needs_setup`（本机 `~/.config/entelechy/config.json` 为 provider=kimi 且未配置密钥，属配置态而非发布缺陷；database healthy）。

## [1.0.3] - 2026-12-22
### i18n 第四批：成果工作台（StatusPanel）全量迁移
- **StatusPanel 文案全面双语化**：`client/src/components/StatusPanel.tsx` 迁移到 `strings.ts`，新增 **95 个** `status.*` 键（zh-CN/en-US 类型保齐，zh 文案逐字不变）：工作台标题/实时/收起、六个页签（任务监控/产物/网页/文件夹/变更/终端）、离线态、当前任务摘要（执行中/空闲/阶段）、运行配置与温度、权限边界（执行模式 4 档/已拦截/已批准/策略规则/最近决策/审计动作）、运行观测（历史/最近任务/耗时/工具调用/异常 span/运行历史与 span 详情）、能力概览、记忆与进化、工具清单/进化技能/Token 与费用折叠区。
- **键路映射与区域化**：`WORKBENCH_TABS` 改为 `labelKey` 渲染时解析；阶段 13 项与权限动作 8 项改为 `StringKey` 映射表 + `t()`；运行历史时间改为 `toLocaleTimeString(localeTag(), …)` 随语言切换；组件内 `useLocale()` 驱动即时重渲染。仅保留后端工具分类名（`CAT_ICON`）作为查找键。
- **测试**：新增 `tests/test_w57_status_i18n.py` 5 项（i18n helper/键引用、无硬编码 UI 文案仅剩分类键、页签键与字典、阶段/动作键映射、95 键中英完整）；`tests/test_w23`/`test_w24` 的 StatusPanel 文案断言改为「组件 key 引用 + 字典值」双查。
- **验证**：Vitest 14 文件 49 用例、typecheck、ESLint 0 errors / 0 warnings、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`（三界面 0 违规）、`VISUAL_BASELINE_PASS`（diff 0.0000）；后端全量 pytest 通过；`release.sh --version 1.0.3` 成功并安装。

## [1.0.2] - 2026-12-22
### 质量门禁收尾（axe 自动化 / i18n 批次 / lint 清零 / 仓库卫生）
- **axe 可访问性自动化门禁**：新增 `client/e2e/a11y_axe.py`（Playwright + `axe-core` WCAG 2.0/2.1 A+AA，复用 `MockBackend` 与静态构建产物，覆盖浅色聊天、深色聊天、浅色终端工作台三个界面；`serious/critical` 违规以 `A11Y_AXE_FAIL` 失败，通过输出 `A11Y_AXE_PASS`）；`client/package.json` 新增 devDependency `axe-core` 与 `a11y:axe` 脚本；CI `client` job 在 build 后执行 axe 审计。
- **首轮 axe 违规修复**：`10-paper.css` 调整暗色主按钮 `kbd` 对比度（`--primary-btn-muted` `#6f5d38` → `#3d3117`，对比度 2.73 → >5:1）与 `.side-empty__s` 透明度（0.85 → 1，4.14 → >4.5:1）；`Sidebar.tsx` 移除「自动化 / 能力」两枚按钮与可见文案不一致的 `aria-label`（保留 `title`），修复 `label-content-name-mismatch`。三界面 axe 审计 0 违规。
- **前端 i18n 第三批**：`RunMetricsBar`、`ResearchOutlineModal`、`ResearchCard` 全量迁移到 `strings.ts`（新增 41 个 zh-CN/en-US 键，zh 文案逐字不变）；`tests/test_w44`/`test_w45` 断言改为「组件 key 引用 + 字典值」双查。
- **ESLint 警告清零（6→0）**：`App.tsx` `giveUp` 改 `const`、`RESEARCH_RE` 提升到模块作用域并移除 `send` 多余的 `runResearch` 依赖；`ChatPanel.tsx` 移除未使用的 `getApiBase` 导入；`EvolutionPanel.tsx` 用 `memoryQueryRef` 避免切页搜索依赖漂移；`InspectorBrowser.tsx` 补全 `toast` 依赖并用 `activeIdForNav/activeUrlForNav` 固定导航副作用。
- **视觉基线刷新**：`client/e2e/visual-baseline/{chat-light,workbench-dark,terminal-light}.png` 重新生成，匹配 0.9.37 纸面工坊当前界面（原基线停留在 0.9.36，diff 约 9.5%–20.9%）；复验三项 diff 0.0000。
- **仓库与安全卫生**：`benchmarks/judge_gate_experiment.py` 移除硬编码 DeepSeek 密钥，改为读取环境变量 `DEEPSEEK_API_KEY`（缺失时明确报错）；`.gitignore` 忽略 `client/src-tauri/backend.bak*/`（约 2.4GB 历史后端备份）、`benchmarks/task_suite/out*`、`benchmarks/industry/cache/`、`*.bak`；全部工作区历史源码按域分成 8 个基线提交落到 `main`。
- **基线与验证**：后端全量 pytest **1846 passed / 2 skipped**（此前记录的 8 项 shell/seatbelt/git 沙箱失败在当前环境未复现，无需修复）；前端 Vitest 14 文件 49 用例、typecheck、ESLint 0 errors / 0 warnings、`A11Y_AUDIT_PASS`、`A11Y_AXE_PASS`、`VISUAL_BASELINE_PASS`；新增 `tests/test_w56_quality_gate.py` 6 项。

## [1.0.1] - 2026-12-22
### 发布完整性修复（内嵌前端版本对齐 / 命令面板焦点框 / 暗色品牌字标）
- **打包顺序修复（`scripts/release.sh`）**：将 `npm run build` 从测试分支移出，固定为冻结 sidecar 前的独立步骤，确保 `client/dist` 与 `TARGET_VERSION` 一致后再打包进 sidecar（修复 1.0.0 安装包内嵌 0.9.50 前端：侧栏显示 v0.9.50、C6 `RunMetricsBar` 缺失）；安装校验新增「App 内嵌前端 bundle 必须包含 `"$TARGET_VERSION"`」断言，避免再次误发旧前端。
- **命令面板 / 搜索框焦点框回归**：`10-paper.css` 以 `html[data-theme][data-theme]` 同等特异性抑制 `.palette__search input`、`.search input`、`.capability-hub__search input`、`.task-center__search input` 的方形墨色 outline，焦点由容器 `:focus-within` 光环/底线呈现（修复 0.9.36 收尾移除强制声明后 07 全局 input focus 规则胜出导致的黑色直角框）。
- **暗色主题品牌字标**：新增象牙白字标变体 `client/public/logo-lockup-mark-dark.png`（保留金色旋纹），`Sidebar.tsx` 同时渲染 light/dark 两枚 `<img>`，`10-paper.css` 按 `data-theme` 切换显示；暗色下 “Entelechy” 字标对比度恢复正常。
- **重新发布验证**：`release.sh --version 1.0.1` 成功；App 1.0.0→1.0.1、后端 `/version` 1.0.1、`/health` healthy；内嵌前端 bundle 含 `"1.0.1"` 与 `.run-metrics`（C6 指标底栏恢复）；VS Code 扩展更新为 1.0.1；新增 `tests/test_w55_v101_fixes.py` 3 项；前端 Vitest 14 文件 49 用例、typecheck/lint、`A11Y_AUDIT_PASS`；后端全量 1,846 passed / 2 skipped。

## [1.0.0] - 2026-12-22
### 阶段 C · 差异化与生态（C1–C7，对标顶级开源 Agent 收口）
- **C1 技能 / MCP 按任务自动匹配加载**：新增 `entelechy/core/capability_bootstrap.py`，在 runner 构建时按任务文本匹配本地技能（triggers 强信号 + 名称/描述/触发词 token 重叠打分）并读取 `SKILL.md` 摘录，同时匹配已注册的 MCP 工具；匹配结果作为 `capability_context_text` 注入首轮模型上下文（不占 transcript），并落库 `run.capabilities` 事件；无需模型先主动 `skill_search` 即可用上正确方法论。
- **C2 记忆分层接入 runner + 自编辑记忆**：新增 `entelechy/core/memory_bootstrap.py`，runner 启动时把「显式/语义记忆（ExplicitMemoryStore）+ 情景记忆（EpisodicStore FTS 历史任务 Q→A）+ 经验反思（reflections）」合并成 `memory_context_text` 注入首轮上下文（带长度上限，落库 `run.memory_loaded`）；运行成功后在 API 任务收尾自动 `record_episode` 沉淀为情景记忆（形成读写闭环）；新增三个模型可调用工具 `memory_remember`（preference/correction/project_context）、`memory_search`、`memory_forget`（写入核心画像），提示词补充记忆写入规则。
- **C3 子代理并行编排可视化**：`ParallelSwarm.run` 支持 `on_progress` 回调，按角色上报 `subagent_started/subagent_completed/synthesis`（含 done/total/ok）；runner 为每次工具执行注入 `progress_callback`，把进度落库为 `tool.progress` 并经 Legacy SSE 适配为带 `done/total/detail/subagent` 的 `phase(delegating)` 事件；`parallel_solve` 与 `deep_research`（复用其既有 `on_progress`）都已把真实进度接出来。
- **C4 办公文档解析升级**：`FileProcessor` 新增可选 MarkItDown / Docling 适配层（`ENTELECHY_DOC_PARSER=auto|markitdown|docling|builtin`，默认 auto 依次尝试，缺失/失败自动回退内置解析器，返回 `metadata.parser` 与 `markdown: True`）。
- **C5 重复生成抑制 + 交付物持久化到会话**：runner 对相同参数的生成类调用（make_docx/make_pptx/make_xlsx/make_html/artifact_generate）在本轮内去重——第二次直接返回上次结果并标记 `duplicate_suppressed`（不再重复生成）；成功终态把交付物（ArtifactStore 记录 + 自动抢救文件）写入 run result.deliverables，`run.succeeded` SSE 的 `done` 事件携带交付物名单，`/sessions/{id}/runs` 投影新增 `deliverables`，`/sessions/{id}` 历史消息附带交付物，前端回放/完成时在消息气泡下渲染既有产物卡片；提示词同步「不要重复生成」。
- **C6 成本 / 上下文 / 进度底栏与可观测性**：Legacy SSE 新增 `metrics` 事件：`run.progress`（轮次、输入/输出/总 tokens、费用、耗时）与 `run.context_compressed`（压缩次数/前后消息与 token 估算）分别映射；前端新增 `RunMetricsBar` 组件（底栏实时显示 第 N 轮 · 上下文/生成/合计 tokens · 费用 · 耗时 · 上下文已压缩次数），由 `metrics` 事件驱动并接入 App 流处理与样式。
- **C7 模型路由按任务选模型**：`api_server._select_runner_gateway` 把运行任务按画像/关键词映射为 `TaskType`（coding→code、web/研究分析→reasoning、其余→chat），在 `routing.enabled` 且有命中 profile 时把 runner 网关切到对应模型适配器（失败自动回退默认 LLM），上下文记录 `model_profile` 并落库 `run.model_routed`。
- **测试**：新增 `tests/test_w54_phase_c.py`（16 项，覆盖 C1 技能/MCP 匹配与注入、C2 分层记忆与 remember/search/forget、C3 并行进度与 SSE 映射、C4 MarkItDown/Docling/回退、C5 去重与交付物落库/回放/SSE、C7 路由）；更新 `tests/test_w03_tool_profiles_harness.py` 内置工具数 98→101；全量后端 **1835 passed / 2 skipped / 8 failed**（8 项为既有 shell/seatbelt/git 沙箱环境基线，无新增回归）；前端 `tsc --noEmit` 通过。

## [0.9.50] - 2026-12-22
### 阶段 B（P1 对标追击）收官：B4/B7/B8/B9/B10（路线图 v0.9.48–v0.9.50 合并交付）
- **B4 有状态科学解释器**：`run_python_analysis` 升级为持久内核——同一会话（`session_id` / `run_id`）里定义的变量与 DataFrame 会被 pickle 到 `generated/.kernels/<session>.pkl`，后续调用自动恢复（模块/函数/不可 pickle 对象跳过），返回 `kernel: {enabled, session, state_saved}`；执行前 `prepare_analysis_code` 做 `compile` 语法校验并安全自动修（去 markdown 代码围栏、去 REPL `>>>`/`...` 提示符、智能引号转 ASCII），语法错误直接返回 `syntax_error{line,offset,msg}` 不启动解释器；`WORKSPACE` 变量与 `ENTELECHY_WORKSPACE` 环境变量指向工作区根，`_analysis_env` 过滤父进程 `ENTELECHY_*` 泄漏；提示词与工具描述明确「数据分析默认用 run_python_analysis（不要用 code_execute）且变量跨轮保留」。
- **B7 上下文压缩 + token/成本预算**：runner 回放 transcript 前经 `ContextCompressor` 阈值触发压缩（新增配置 `context_compress_at_tokens` 默认 64000、`context_compress_keep_turns` 默认 4；通过 `_RunnerSummarizer` 桥接 gateway，不需要第二个 LLM 客户端），压缩结果仅用于当次模型调用、不改写会话记录，并落库 `run.context_compressed` 事件（原/压缩消息数与 token 估算）；`AgentConfig` 新增 `max_total_tokens`、`max_cost_usd` 并接入 `AgentRuntimePolicy.from_config`，runner 按每次响应 `usage` 累计 token 与费用（按 `llm.cost_per_1k_input/output` 估算），超预算以 `budget_exceeded` 收敛（`_fail_with_autosave` 仍会先抢救已生成交付物）；每轮模型调用后落库 `run.progress` 事件（iteration / input_tokens / output_tokens / total_tokens / cost_usd / elapsed_s）。
- **B8 PPT 先取证再填数 + 渲染视觉自检**：runner 识别 PPT/演示稿任务（`pptx?` / 幻灯片 / 演示文稿 / 路演 / slide deck，兼容“做成ppt”中文紧邻写法；材料已由用户提供或明确“无需检索”时跳过），在首轮注入一次取证提示（必须先用 web_search/web_fetch/deep_research 检索来源，禁凭记忆编造数字），落库 `run.ppt_research_gate`；新增 `entelechy/core/pptx_render_audit.py`：几何审计（元素越界、零尺寸）+ 像素审计（LibreOffice→PDF→PNG，缺 LibreOffice 时 QuickLook 首图降级；检测渲染后空白页、边缘裁切/溢出风险），`make_pptx` 工具调用默认执行并把 `render_audit` 与问题告警写入返回值（`ENTELECHY_PPT_RENDER=0` 可关）。
- **B9 编程交付前冒烟 gate**：runner 在模型给出最终回答前检查本次 run 的工具调用序列——若写入过代码文件（.py/.js/.ts/.go/.rs/.java/.sh 等 `file_write`，或 shell 重定向写入）且其后没有任何成功的测试/CLI/导入验证（pytest/unittest/npm test/node/python -m/--help 等），注入一次「先跑真实测试与默认参数路径，失败先修复」提示并落库 `run.smoke_gate`，迫使模型在交付前真正冒烟；已有验证调用则不打扰。
- **B10 文献元数据核验 + 去重 + 来源分级**：新增 `entelechy/research/reference_verify.py`——解析参考文献条目（DOI/URL/年份/标题），按 DOI→归一化 URL（去 `www.`/tracking 参数/尾斜杠）→标题三层去重；来源分级 `journal/scholarly/official(5)`、`authoritative_media(4)`、`general(3)`、`unknown(2)`；DOI 条目自动查 Crossref（失败回退 Semantic Scholar），比对年份/标题/DOI 并输出不一致原因；`ENTELECHY_OFFLINE=1` 可离线降级；`make_docx` 的参考文献审计在保持原有 `reference_audit{total,with_url,missing_url}` 兼容的同时新增 `reference_check`（重复数、重复对、元数据核验数、mismatches、tiers），重复/不一致会写入 `warnings`；`deep_research` 来源按归一化 URL 去重并在结果中新增 `reference_audit`。
- **测试**：新增 `tests/test_w53_phase_b2.py`（18 项：内核持久化与语法预检、token/费用预算、压缩事件与进度事件、PPT 取证门与渲染审计、编程冒烟门、文献去重/分级/Crossref 核验/离线降级/docx 文献告警）；阶段 A/B1 既有测试全部通过；全量后端 **1819+ passed / 2 skipped**（8 项 shell/seatbelt/git 沙箱环境基线失败不变）。

## [0.9.47] - 2026-12-22
### 阶段 B（P1 对标追击）第一批：验证闭环默认接线 / 办公产物结构化 / 路径语义 / 浏览器默认 / 代码执行守卫
- **B1 验证闭环默认接线**：新增 `entelechy/core/deliverable_spec.py`，从用户任务原文保守派生 verifier 规格（「N 页/不超过 N 页」→ `min/max_slides`；「带表格/对比表」→ `min_tables`；「包含以下章节：A、B、C」→ `required_sections`；「至少 N 行」「工作表包括：X、Y」→ `min_rows` / `required_sheets`；带单位的具体数字 → `expected_numbers`，百分比按 `12.5%` 保留）。`make_docx/make_pptx/make_xlsx` 的独立验证现在自动合并派生规格与模型显式传入的 `constraints/expected_numbers`（显式优先，`min_*` 取最大值），结果 `verification.applied_constraints / applied_expected_numbers` 可追溯；runner 把用户任务文本放入工具 context（`task_text`），续跑时从 transcript 回退提取。`verifier` 数字提取剔除 URL / DOI / Markdown 链接目标 / `[n]` 引注，且数字一致性只取正文+表格、不取「参考文献」条目（修复参考链接里年份/编号造成的 `number_mismatch` 误报）；参考文献标题新增识别 `参考文献`（此前只认 参考资料/References，导致 `[n]` 全部被判未解析）。runner 新增**验证失败回灌自修**：工具结果 `verified_success=false` 时注入一次失败项提示（同一 artifact 只提示一次），让模型在本轮内修好再交付。
- **B2 `make_docx` 显式表格 + `make_xlsx` 公式/图表/格式**：`sections[].tables = [{headers, rows, caption?}]` 渲染为原生 Word 表格（表头加粗+底色，`caption` 自动编号为「表 N  …」；也接受二维数组与 body 内 markdown 管道表），返回 `table_count`；`make_xlsx` 支持公式单元格（`"=SUM(B2:B10)"` 或 `{"formula": ...}`）、原生可编辑图表（`charts: [{type: bar|hbar|line|pie|doughnut|area, title?, values, categories?, anchor?}]`，`values/categories` 可直接写列名、列字母或 A1 范围）、列数字格式（`col_formats`）、条件格式（`cond_formats`：`color_scale` / `data_bar`）、默认冻结表头（`freeze`）与自动筛选（`filter`），返回 `chart_count / formula_count`；`make_xlsx` 首次接入独立验证并接收 `constraints/expected_*`；工具 schema 与 `runner_prompt` 同步（表格必须用结构化参数、Excel 不绕 `code_execute`）。
- **B3 浏览器验收纳入默认画像**：`browser_screenshot / browser_click / browser_fill / browser_close` 进入 `CORE_TOOLS`（与已有 `browser_navigate / browser_extract` 一起，core 画像 45 工具），`max_profile_schema_tokens` 默认 8000→10000（实测 core 8033）；`runner_prompt` 将网页交付前自检改为强制：「browser_navigate 打开本地 file:// → browser_extract/browser_screenshot 检查区块与交互 → 报错先修复再复检」。
- **B5 `code_execute` 白名单与 exec 守卫**：安全模块表新增 `openpyxl / xlsxwriter / xlrd / docx / pptx / zipfile / pypdf / PyPDF2 / pdfplumber / reportlab / dateutil / pytz / tabulate / markdown / html / html5lib / chardet`；AST 守卫补上**内置函数调用拦截**（`exec / eval / compile / open / __import__ / input / breakpoint / globals / locals / vars / setattr / delattr`）与 **dunder 逃逸拦截**（`__builtins__ / __globals__ / __subclasses__ / __class__ / __bases__ / __mro__ / __code__ / __dict__` 等属性与直接访问），封堵 `exec(open(...).read())`、`(1).__class__.__bases__` 等绕过。
- **B6 路径语义统一**：`get_file_info` / `get_directory_tree` 改为与文件工具一致的解析顺序（相对路径 → 当前工作区 → generated 目录 → cwd），未命中时在错误里返回 `searched` 列表；`run_python_analysis` 的 `input_data` 相对路径同样先按工作区解析（此前 `get_file_info("report.docx")` 报 File not found，分析工具读不到工作区数据文件）。
- **测试**：新增 `tests/test_w52_phase_b1.py`（19 项覆盖 B1/B2/B3/B5/B6）；全量后端 **1801 passed / 2 skipped**（8 项 shell/seatbelt/git 沙箱基线失败与 v0.9.45 一致，无新增回归）。
- **阶段 B 进度**：v0.9.47 完成 B1/B2/B3/B5/B6；剩余 B4（有状态科学解释器）、B7（上下文压缩 + token/成本预算）、B8（PPT 先取证再填数 + 渲染视觉自检）、B9（编程交付前冒烟 gate）、B10（文献元数据核验与去重）按计划在 v0.9.48–v0.9.50 继续。

## [0.9.45] - 2026-12-21
### 阶段 A · P0 止血（基于 v0.9.44 全能力实测的 6 项 P0 缺陷）
- **A1 预算与路由统一**：`resolve_task_profile` 把所有任务的迭代/工具预算下限提到 **30 轮 / 60 次**（coding 保持 45/80），并对所有画像置 `auto_plan=True`（此前只有 coding 提预算，非 coding 任务 15 轮就 `budget_exceeded`，文件已生成却没有最终回答）；`AgentConfig.from_file` 新增预算迁移：旧配置 `max_react_iterations < 25` 自动提升到 25（老用户升级后不再沿用 15）；`select_tool_profile` 由单一 coding 正则改为 **coding / web / office 三路意图打分**（强信号 2 分、弱信号 1 分、阈值 2 分），修复“控制台无报错”被误判为 coding 而丢掉浏览器工具的问题，并新增 office/web 意图识别；`auto_plan` 不再是死代码——runner 在第 `planner_auto_threshold` 轮注入一次性「执行计划检查点」。
- **A2 大文件分块与续写**：`AdapterModelGateway` 在工具集含 file_write/make_* 等写文件工具时把完成预算下限提到 8192，并在截断时按 2×/4× 递增（上限 32768）；`finish_reason=length` 且工具调用参数无法解析时不再下发半截调用，而是抛 `ModelCallError(truncated=True)`；runner 捕获后注入「分块写入」提示并继续（最多 2 次恢复），不再整轮失败；`runner_prompt` 增加大文件分块与浏览器自检规则。
- **A3 空响应收尾恢复 + 交付物自动保存**：模型末轮空响应时，若本轮已有成功工具调用，注入「总结已完成工作 + 真实路径」提示做有界收尾（最多 2 次），仍为空才判失败；新增 `entelechy/core/deliverables.py`，在**成功/预算耗尽/模型错误/空响应**等终态自动把本轮生成的版本化产物与 transcript 引用的 generated 文件导出到工作区（已存在则跳过，绝不覆盖），失败信息与成功回答都会列出被救回的文件。
- **A4 长调用超时与租约心跳**：新增 `model_call_timeout`（默认 300s）与 `model_call_retries`（默认 1）配置；runner 的模型调用与工具执行都包裹在 `_lease_guarded` 中，由后台任务每 `lease_seconds/3` 续租（此前心跳只在步间，超过 60s 的调用会让租约过期、run 永久 `running`）；新增原始模型调用次数上限防止失败重试死循环；`api_server` 启动 **run watchdog**（每 60s `recover_interrupted_runs`），进程被杀留下的悬挂 run 也能收敛到终态。
- **A5 修 shell 黑名单正则**：`curl.*|\s*sh` / `wget.*|\s*sh` 实为正则分支，`\s*sh` 会匹配任何含 “sh” 的命令（`python build_dashboard.py` 因此被拦），`curl.*` 又误杀所有普通 curl；改为只匹配真正的管道执行（`curl|wget … | [sudo] [ba|z|k|c]sh`、`| python/perl/ruby/node`），并补单元测试。
- **A6 deep_research 独立长超时**：`ToolSpec` 新增 per-tool `timeout`，`registry.execute` 优先使用工具自带预算；`deep_research` 与 `parallel_solve` 声明 600s，`run_python_analysis` 声明 600s（此前走 60s 默认超时，旗舰研究/分析能力被掐断）。
- **A7 实测回归暴露的三个新阻塞点（同版本内修复）**：
  - **策略拒绝不再消耗失败预算**：`Hard harness denied`（SSRF/路径/危险命令）与 `workspace_untrusted` 同等对待，返回 `denied` 不计入 `failure_budget`——网页任务此前因 4 次 `browser_navigate` 被 SSRF 拦截直接 `tool_failure_budget` 终止。
  - **允许浏览器打开工作区内的本地文件**：`network_policy` 支持 `file://`，仅放行工作区与 generated 目录内的路径（`/etc/passwd` 等仍拦截，新增 `file_outside_workspace` 码），使 agent 能真正打开自己生成的页面自检；loopback/private 拦截规则不变。
  - **模型 HTTP 超时过低**：`llm.timeout` 默认 60→300s 并加迁移（旧配置 <300 自动提升），避免长生成被适配器反复重试拖垮整轮；`code_execute` 忽略模型臆造的额外参数（此前 `description` 会直接 `TypeError` 终止调用）。
- **测试**：新增 `tests/test_w51_phase_a.py`（19 项，覆盖 A1–A7）；更新 `tests/test_w38_p0_fixes.py`（新意图路由与预算下限）、`tests/test_w34_runtime_defect_fixes.py`（截断错误语义）、`tests/test_w07_security.py`（file:// 新策略）。全量后端 **1780 passed / 2 skipped**（8 项 shell/seatbelt/git 沙箱基线失败不变）。
- **真实复测（隔离配置，保留旧 `max_react_iterations=15` / `llm.timeout=120` 的生产配置，真实 dots 模型）**：
  - 数据分析：147.9s / 12 工具 **succeeded**（v0.9.44 为失败、报告卡在 generated 目录）；报告落到工作区 `咖啡销售分析报告_2026H1.docx`（226KB，2 个原生表格 + 3 张嵌入图表，v0.9.44 表格数为 0）。
  - 网页落地页：1091s / 24 工具 **succeeded**（v0.9.44 完全无产出）；`index.html` 27KB，工具画像正确命中 `web`，`file://` 浏览器自检成功；独立 Playwright 复核：桌面/375px 移动端 **0 pageerror、0 console error、0 横向溢出**。
  - 运行策略落库证据：`max_iterations=30 / max_tool_calls=60 / tool_profile=web / model_call_timeout=600`，长模型调用期间租约持续续期（不再悬挂）。

## [0.9.44] - 2026-12-21
### 修复默认工作区导致 PPT/产物导出必失败 + PPT 演示设计全面升级
- **根因（用户实机“帮我制作成ppt”复现）**：桌面 sidecar 由 launchd 从 `/` 启动，`AgentConfig.workspace` 默认 `os.getcwd()` → `workspace="/"`；`artifact_export` 把 `/` 当导出目录被 `export_artifact` 以「非法导出目录 invalid_target_dir」拒绝，该任务 **4 次导出全部失败** 却仍答“已成功生成”，`file_list` 还在列系统根目录、shell/code 永久未信任。
- **默认工作区治理**：`config.py` 新增 `default_workspace_dir()`（`~/Downloads/Entelechy`，无 Downloads 回退 home）+ 根路径/空值 validator 与安全默认工厂；`WorkspaceTrustStore.status()` 将 app 管理的默认工作区视为已信任（显式 untrust 仍优先）；`artifact_export` 对 `workspace=None` 或文件系统根的情况回退到默认导出目录（忽略 `target_dir="."`），不再返回 `invalid_target_dir`；旧配置 `workspace="/"` 加载时自动归一化。
- **PPT 设计升级**：`runner_prompt.py` 新增「PPT 必须是演示稿而非 Word 文字墙」硬规则（内容页≥6 时 bullets 不超过一半；按语义用 kpi/timeline/steps/cards/compare/chart/table/agenda/section；bullets≤5 条、每条≤28 字；严格页数；禁加“谢谢/Q&A”凑数页）；`make_pptx` 自动跳过“谢谢/Thank you/Q&A”空结尾页（`skipped_filler_slides`）、对密集 bullets（≥6 条或 ≥4 条且 ≥230 字）自动改为双栏圆角面板渲染、返回 `design_audit`（layout 分布/bullet_slides/data_visual_slides）与 `warnings`（版式单一/缺数据视觉版式）；工具描述同步。
- **测试**：新增 `tests/test_w50_ppt_workspace.py`（6 项：根/空工作区归一化、默认工作区自动信任、根工作区导出回退、跳过谢谢页+自动双栏、文字墙设计告警、prompt PPT 规则）。全量后端 **1761 passed / 2 skipped**（8 项 shell/seatbelt/git 沙箱基线失败不变）。
- **真实复测（隔离配置 + 旧 workspace="/" 配置 + 真实 dots 模型）**：PPT 任务 51.5s / 2 工具成功；导出落盘 `~/Downloads/Entelechy/2026_低空经济产业展望.pptx`（60KB）；8 页 = 封面 + 7 内容页，内容页版式为 kpi / cards / chart / cards / compare / bullets / steps（1 个原生柱状图，无重复封面/无谢谢页），回答给出真实绝对路径；WPS 打开确认 KPI 卡片、图标卡片、柱状图、对比表正常渲染。

## [0.9.43] - 2026-12-21
### 按能力实测逐项修复：路径/信任/导出/生成物自检
- **Runner 系统提示词落地真实工作区**：新增 `entelechy/core/runner_prompt.py`，`_build_runner_for_run` 传入 `system_prompt`（此前 `/task/stream` 只有两行通用提示）。明确工作区绝对路径、不得臆造 `/workspace/...`、必须调用工具而非只描述方案、工具失败不得编造结果、PPT 封面自动生成不重复、Word 嵌入图表、`[n]` 引注+参考文献需 URL/DOI、HTML 脚本校验不过必须修复。
- **动态工作区信任 + 不消耗失败预算**：`executor.classify_call` 在上下文 `workspace_trusted=False` 时每次实时复查 `WorkspaceTrustStore`（会话中途点“信任工作区”立即生效）；`workspace_untrusted` 拒绝附带中文操作提示；`runner._execute_tool` 将其返回 `untrusted`，不再计入 `failure_budget`（此前并行的 code/shell/analysis 一起被拒会瞬间触发 3/3 失败终止）。
- **迭代预算提升**：`max_react_iterations` 默认 15 → **25**（`config.py` 与 `AgentRuntimePolicy.from_config` 同步）；修正首轮 PPT 在 17 次工具调用后 `budget_exceeded` 的问题。
- **导出冲突与路径语义**：`artifact_export` 工具遇 `conflict` 返回 `hint`（用 `overwrite=true` 重试或改 filename，别用 shell cp / `/workspace/...`），成功返回 `path_note` 强调原样引用真实 `path`；工具描述同步更新。
- **PPT 去重封面**：`make_pptx` 自动跳过 `layout=cover/title` 或标题为“封面/扉页/Cover”的内容页并返回 `skipped_cover_slides`，`slide_count = 1 封面 + len(slides)`。
- **Word 嵌入图片 + 参考文献审计**：`make_docx` 支持 `sections[].images` / body `{type:"image"}`（`path/caption/width_cm`，相对路径解析 generated 目录与当前工作区），返回 `image_count`、`missing_images`；检测“参考文献/References”章节并返回 `reference_audit`（total/with_url/missing_url），缺 URL/DOI 给 warning。
- **HTML/JS 预检**：新增 `entelechy/core/web_verify.py`（`node --check` 内联脚本，无 Node 时降级 ok=null）；`file_write`（.html/.htm/.js/.mjs）与 `make_html` 返回 `web_verification`，语法错误时给 `warnings`/`warning` 让 Agent 当场修复。
- **测试**：新增 `tests/test_w49_capability_uplift.py`（9 项：JS 预检/正确修复、file_write/make_html 校验、docx 嵌图与文献审计、pptx 去重封面、prompt 工作区与诚实规则、动态信任、untrusted 不耗失败预算、导出冲突 hint）；`tests/test_long_task.py` 期望更新为 25。全量后端 **1755 passed / 2 skipped**，8 项 shell/seatbelt/git 沙箱环境类失败与基线一致。
- **真实任务复测（隔离库 + 真实 dots 模型）**：网页任务 145.0s / 3 工具，`web_verification.ok=true`、Playwright 0 pageerror、22 个 reveal 滚动后全部可见、FAQ 点击可切换；数据分析 70.9s / 6 工具，docx 27 段 + 1 表 + **3 张内嵌图表 (285KB)**、数字口径一致；PPT 155.1s / 8 工具，**8 页（封面+7 内容）**、1 个原生图表、无重复封面、回答给出真实绝对路径。验证产物见 `entelechy-v0.9.43-fixes/`。

## [0.9.42] - 2026-12-21
### 修复会话上下文断裂（`/task/stream` 失忆、跨入口半截上下文、重复 user 注入、最近历史截取反了）
- **根因与修复：canonical Runner 注入历史**：`NativeAgentRunner._messages(run_id)` 现在先拼接 `context["prior_messages"]`，再追加当前 run 的 transcript；`_build_runner_for_run()` 通过新增 `_session_history_messages(session_id, limit=20, exclude_run_id=run_id)` 从 `session_messages` + 非当前 run 的 `run_messages` 取最近 20 条 user/assistant 纯文本注入。`/task/stream` 多轮、跨重启、以及 chat→task/stream 混用均能继承上下文；当前 run 的消息被排除，不会重复注入本轮 prompt。
- **统一以 DB 为准刷新 Agent 历史**：新增 `_sync_agent_history(agent, session_id, mode=...)`；`/chat` 与 `/task` 在记录本轮 user 消息**之前**先同步持久化历史（修掉首轮/重启后当前 user 被发两遍、以及 `/task` 同源问题）；`/task/stream` 运行结束（含异常/审批恢复后的 finally）同步缓存 Agent，修掉同进程 task→chat 只看到 user、缺 assistant 回答的半截上下文。
- **恢复最近而非最旧**：`SessionManager.get_messages(..., limit, exclude_run_id=)` 改为返回**最近** N 条（原 `rows[:limit]` 返回最旧 N 条，长会话恢复会丢掉最近对话），并支持排除指定 run；`_get_agent_for_session` 恢复上限 20 条与 `MAX_HISTORY_TURNS=10` 对齐，跳过空消息。
- **回归测试**：`tests/test_w02_run_store.py` 增加最近窗口与 `exclude_run_id` 用例；`tests/test_w04_runner.py` 增加 prior_messages 前置注入用例。全量后端：1746 passed / 2 skipped（8 项 shell/seatbelt/git 环境类失败与基线一致）。
- **对照实验复测**：隔离 DB + 确定性 mock LLM 重跑 10 个场景（同进程/重启 × `/chat`、`/chat` SSE、`/task/stream` 双向混用）全部 PASS，q2 发出的消息角色统一为 `system, user, assistant, user`（无重复、无缺失）。证据见工作区 `entelechy-ctx-experiment/after_fix_results.json` 与报告第 7 节。

## [0.9.41] - 2026-12-21
### 去掉任务壳，任务体验对标 WorkBuddy（消息内「已处理」+ 实时状态行）
- **实机跑任务后发现**：0.9.40 在安装版里跑真实搜索任务时，顶部任务壳（进行中/已完成、阶段胶囊、工具计数、查看过程）与消息内 `web_search` 工具卡重复占位；回答生成阶段顶壳仍停在旧阶段（计划/执行），且完成态还要多点一次才能看细节。参照 WorkBuddy 实机任务页，移除这块壳。
- **彻底移除任务壳**：删除 `ChatPanel.tsx` 的 `ExecutionSummary` 组件与渲染；删除 `10-paper.css` 中全部 `.execution-summary*` 规则及 `followups` 建议胶囊（`taskSummary.ts` 不再导出 `followupSuggestions`）；界面不再输出任何「任务执行 / 已完成 / 用时…查看过程」头部。
- **WorkBuddy 式消息内元信息**：`AssistantView` 在助手标题下（工具卡之前）显示 `已处理 18s`（运行中每秒更新，完成后显示 `phaseHistory` 首尾时长，通过 `useTurnElapsed` + `turnStartMs`/`formatTaskDuration`）；流式期间在消息末尾显示单行状态 `正在检索资料… / 正在组织回答… / 正在整理交付物…`（`role="status"`，带脉动金点，`liveActivityCopy` 按当前工具/阶段判断）；纯问答两者都不显示。
- **保留**：工具调用卡、内联产物卡（点击打开「产物」工作台）、审批卡等均在消息流内，无额外壳。
- **测试**：`taskSummary.test.ts` 改为 5 项（纯问答无元信息、真实工具计数、待审批、耗时/起始时间、流式状态文案）；`tests/test_w24_frontend_phase2.py` 契约更新为断言无 Task Shell 且含 `msg__elapsed`/`已处理`；Vitest 14 文件 49 通过；typecheck、lint 0 errors、build、`A11Y_AUDIT_PASS`；后端 UI 结构回归 77 passed。

## [0.9.40] - 2026-12-21
### 任务执行界面按竞品实机走查收敛（任务壳只在有真实活动时出现）
- **纯问答不再渲染任务壳**：新增 `client/src/lib/taskSummary.ts`（`summarizeTurn` / `hasTaskActivity` / `turnDuration` / `followupSuggestions`）。`ChatPanel.tsx` 仅当最新助手回合存在工具调用、观察结果、审批、验证、产物或失败，或任务仍在运行（`busy`）时才显示任务摘要；`介绍一下你自己` 这类 0 调用问答直接显示回答。
- **固定六阶段向导 → 真实事件**：`ExecutionSummary` 重写。删除「理解/计划/授权/执行/验证/交付」恒亮节点与 100% 进度条；阶段胶囊只取 `phaseHistory` 中真实出现过的阶段，运行中显示不定进度条 + 当前动作（`正在运行 <tool>` / 正在核对结果…）。
- **完成态折叠为一行**：默认收起为 `已完成 · 用时 18s · 3 次工具调用 · 查看过程 ›`（Trae 式耗时摘要）；点击展开，可再收起；待审批/失败/暂停保持展开并把状态标为「待你确认/需要处理」（琥珀/红）。
- **删除零值遥测**：不再显示 `0 次工具调用 / 0 个结果 / 无待审批`；只显示非零事实与 `N 项待审批`；工时取 `phaseHistory` 首尾时间戳。
- **产物内联卡 + 下一步建议**：助手回答末尾按 `turn.deliverables` 渲染可点文件卡（按类型配 slide/doc/sheet/image 图标，点击打开右侧「产物」工作台，新增 `useWorkbench.openArtifactsInWorkbench` 并由 `App.tsx` 传入 `onOpenArtifacts`）；任务完成后给出最多 3 条可点击建议（有产物：检查成果/补执行摘要/导出 PDF；否则：总结结论/说明依据/整理成文档），点击直接发送。
- **样式**：`10-paper.css` 新增第 10 节任务摘要（纸面发丝线、状态胶囊、琥珀等待、红失败、低干扰折叠行）、内联产物卡与建议胶囊，字号均 ≥12px，无新增 `!important`。
- **测试**：新增 `client/src/lib/taskSummary.test.ts`（5 用例：纯问答隐藏、活动计数、待审批、产物建议、耗时格式化）；`useWorkbench.test.ts` 增加 openArtifactsInWorkbench 用例。前端 Vitest 14 文件 49 通过；typecheck、lint 0 errors、build、`A11Y_AUDIT_PASS`；后端 UI 结构回归 77 passed。
- **核实**：系统提示已存在身份锁定（`entelechy/core/agent.py` 多轮禁止自称 Claude/Anthropic），无需改提示词；截图中的自称属于模型未遵循，后续可加强校验。

## [0.9.39] - 2026-12-21
### 纸面工坊功能图标系统落地（56 枚规范图标 + 旧名兼容）
- **图标库重写**：`client/src/lib/icons.tsx` 按 Ardot 图标规范板（24×24 网格、round cap/join、墨色 currentColor）重写为 7 组 × 8 = **56 枚标准图标**：导航与工作区、任务与执行、对话与输入、交付与文件、工具与代码、连接与场景、状态与系统；线宽按尺寸递进（≤16→1.25、≤20→1.45、其余→1.65），状态点用 currentColor 填充而非彩色描边。
- **旧名全量兼容**：`aliases` 将 sparkles→plugin、brain→memory、robot→agent、message→channel、radio→gateway、calendarCheck→calendar、listChecks→tasks、book→doc、coin→cost、briefcase→capability、db→data、layers→artifact、sliders/tune→settings、paperclip→attach、shieldCheck→shield、penLine→newTask 等映射到新图形；`legacy` 保留 chevron/check/trash/plus/x 等界面 chrome 图形，既有调用点无需改动。
- **侧栏显式接入新键**：新工作任务 newTask、自动化 automation、能力 capability、消息网关 gateway、资料库 library、设置 settings。
- **测试**：新增 `client/src/lib/icons.test.ts`（56 枚标准图标、别名全部可解析、旧名保留），前端 Vitest 13 文件 43 用例通过；A11Y_AUDIT_PASS；typecheck、lint（0 errors）、vite build 通过；后端前端结构与 CSS 回归 77 passed。

## [0.9.38] - 2026-12-21
### 侧栏信息架构收敛（对标 Codex / WorkBuddy / 豆包工作 / 千问办公 / Trae / DeepSeek Harness）
- **一级导航做减法**：`Sidebar.tsx` 一级导航由 7 项收敛为「新任务 / 自动化 / 能力」；「任务中心」合并进下方任务列表（保留 `tasks` 视图经 ⌘K 可达）；「文件浏览 / 代码工作台 / 消息网关」收进折叠的「更多」分组；「资料库 · 记忆」降级为底部账号区上方的次级入口（原 `evolution` 视图）。
- **i18n**：新增中英双语键 `sidebar.nav2.automations`（自动化 / Automations）、`sidebar.nav2.capabilities`（能力 / Capabilities）、`sidebar.nav2.library`（资料库 / Library）、`sidebar.more.toggle`（更多 / More）；旧 `sidebar.nav.*` 文案保留用于 aria-label/title 与向后兼容。
- **可达性保障**：能力入口指向既有能力中心（技能 / 插件 / 连接器 / 伙伴四标签）；⌘K 命令面板仍映射全部 8 个能力视图；侧栏折叠时 Rail 保持全量入口；文件 / 变更 / 终端在右侧工作台按任务上下文可达。
- **样式**：`10-paper.css` 新增 `.sidebar__nav-more / .sidebar__more / .sidebar__secondary` 轻量折叠分组与次级入口样式（无新增 `!important`，字号 ≥12px，a11y 审计通过）。
- **验证**：`A11Y_AUDIT_PASS`；typecheck、lint（0 errors / 6 既有 warnings）、Vitest 12 文件 40 用例、vite build 通过；后端前端结构回归 66 passed；版本 0.9.38 全同步点校验通过；VSIX `entelechy-vscode-0.9.38.vsix` 已重建。

## [0.9.37] - 2026-12-21
### 前端「纸面工坊」重设计（纯白底 · 金色品牌字标 · 衬线标题）
- **新增终层样式 `client/src/styles/10-paper.css`（0 个新增 `!important`）**：纯白画布/侧栏 `#FFFFFF`、暖灰发丝线 `#e8e4dc`、墨色主按钮 `#1f1d1a`、金铜点缀；正文 `Inter + Noto Sans SC`，欢迎标题 `Noto Serif SC`，数据/版本 `JetBrains Mono`；深色主题同步为「墨夜 + 金」（`#0b0c0e` + `#c9a55c`）；`--sidebar-w` 232 / `--measure` 720。
- **侧栏**：为 macOS 原生红黄绿窗口按钮预留 46px 顶部安全区；左上角改用真实品牌字标（新增透明底 `client/public/logo-lockup-mark.png`，122×32）；移除顶部重复版本号并移到底部状态行；主题与设置收进品牌行右侧图标；新增左下角用户登录区（头像「超」/ 超哥 / 已登录 · 个人空间 / 切换）；本地状态行独立显示。保留项目选择、搜索、任务分组、会话删除等既有能力。
- **欢迎首屏（A1）**：60px 金色旋纹标 + 时段问候（上午好/下午好/晚上好，超哥）+ 衬线主标题「今天想把哪件事做完？」+ 新副标题；四张模板大卡收敛为胶囊建议；新增「最近继续」两条最近会话直达（`recentSessions` / `onOpenSession`）；首屏默认收起右侧工作台（原 `window.innerWidth >= 1180` 自动展开），改由聊天头部开关、浏览器/产物事件打开。
- **对话与工作台（A2）**：隐藏旧的全局 TopBar（信息并入侧栏与聊天头）；聊天头部、分段、工作台开关、按钮、标签、菜单统一为墨色-金色系；输入台改为纯白单卡（圆角 16、金色柔焦环、墨色圆形发送键）；右侧工作台与 Inspector 白底暖线。
- **验证**：`A11Y_AUDIT_PASS`；`npm run typecheck`、`npm run lint`（0 errors / 6 既有 warnings）、Vitest 12 文件 40 用例、`npm run build` 全通过；后端 66 项前端结构/CSS 回归全绿，全量 1,744 passed / 2 skipped（另有 8 项依赖 shell/seatbelt/git 子进程的沙箱环境失败，与本次改动无关）。

## [0.9.36] - 2026-12-20
### 评估问题整改第十二批（前端视觉质感 v5：逐按钮、逐细节打磨）
- **视觉基础层（`09-workbench.css` 新增 v5 终层 + `08-a11y.css`）**：
  - 令牌重定：浅色「瓷白画布」`#f6f7fa` + 纯白表面 + 墨色文字，侧栏 `#eff1f6` 与画布分层；深色「钴夜」`#0c0e12` 画布 + `#12151b` 面板；统一柔和分层阴影与内高光，强调色收敛为唯一主操作色。
  - 圆角与控件：全局 `.btn` 34px / `.chip` 30px / `.iconbtn` 32px / 输入框 36px 统一 8–10px 圆角、hover/active/disabled/焦点过渡；`kbd` 统一 12px。
  - 焦点环：全局键盘焦点保留 `outline: 2px solid var(--accent) !important`；输入框/下拉改为「边框着色 + 3px 柔光环」单层焦点，消除设置与命令面板的粗蓝双框；不新增 `!important`（总量 13）。
  - 文本下限：清理 `font: 9/10px` 等漏网小字（trace 历史、权限决策计数、检查点、面板 kicker 等）≥12px。
- **壳层与核心界面**：
  - **遮挡修复**：原固定右上角 `.windowbar__right` 覆盖工作台「实时/关闭」按钮（30×30 命中区完全重叠）→ 改为聊天头部内置工作台开关 `.chat__panel-toggle`（带 `tr("app.inspector.hide/show")` 文案）；侧栏折叠按钮移入品牌行，浮动把手仅在侧栏折叠时出现；`.windowbar__drag-region` 高度 38→12px，不再拦截品牌行、模式切换与关闭按钮点击。
  - **头部去重**：删除重复的 `.chat__workspacebar`，合并为单行线程头（项目图标 + `项目 / 会话名` + 模式副标题 + 任务/聊天分段 + 工作台开关），顶部 chrome 由三重降为一行。
  - **侧栏**：品牌行/版本胶囊/折叠按钮、导航 36px、主操作 40px 渐变高光、搜索 34px、项目选择器 38px 与下拉菜单、空态虚线卡、底部状态与 32px 图标按钮统一。
  - **引导区**：Logo 方块 64px 瓷白浮起、标题 clamp(27–34px)/-0.03em、场景胶囊柔和选中、提示卡 2×2 等高原生换行、hover 上浮 + 箭头显现。
  - **输入台**：由「三行叠层」改为一张完整命令卡（16px 圆角、发丝分隔、ghost 工具条、模型胶囊、34px 发送键、聚焦光环）；宽度回归 780px 阅读宽度；菜单项/描述统一 12–13px。
  - **工作台面板**：头部 58px 无遮挡；6 个标签改为「图标在上 + 12px 文本」六等分网格（不再挤压滚动）；当前任务卡渐变分层 + 4 统计磁贴；配置/权限/观测分区化，`kv` 行高与等宽值对齐；移除泄漏的 `LLM / P1 / P3` 调试徽标；设置/决策/观测空态与历史列表重构，历史 12px 等宽/无衬线混排。
  - **对话与卡片**：用户气泡圆角 14/4 强调色柔底；助手头像 28px 瓷白方章；时间线步骤轨道；工具卡/观察块/错误行统一 10px 圆角；授权卡按状态着色（待审批蓝 / 已批准绿 / 拒绝红 / 过期琥珀）并切换盾牌/对勾/禁用/时钟图标，按钮 32px；执行摘要进度条 + 18px 步骤圆点 + 状态胶囊 + 等宽结果 chip；Toast 12px 圆角分层阴影。
  - **弹窗**：设置面板 600px/18px 圆角，标题区 + 下划线标签 + 画布底白卡，字段 36px、下拉自绘箭头，kv 行与按钮统一；命令面板 580px/16px、56px 搜索区（聚焦底线）、50px 列表项与图标磁贴、灰底底部键位条；新建项目弹窗同体系。
  - **视图**：`.view-host > *` 补 `flex:1 / width:100%`，修复任务中心（原 838px 左偏空白 334px）与能力中心（原 826px）未撑满问题；任务中心 960px 居中、统计卡 24px 数字、42px 搜索、空态虚线卡与 3 列建议；能力中心 1240px 壳、头部/主标签/分类/子标签/卡片/空态全套；文件浏览器「文件」列、空态卡、32px 树行、标题副文案区分加载/未选项目；定时任务推荐卡实底上浮；代码工作台工作树列表与空态卡；自进化观测台统计卡/流水线胶囊/分段/卡片；消息网关 kicker、刷新按钮与卡片。
  - **崩溃兜底**：`api.ts` 对 `/gateway/*`、`/automations`、`/code/sessions`、`/evolution`、`/fs/tree`、`/trace/history` 响应做形状归一化；`GatewayPanel` 通道读取加可选链；文件浏览补空树提示；错误边界页改为品牌徽标 + 标题/说明/详情/重试优先 + 次要重新加载。
- **测试与验证**：前端 Vitest 12 文件 40 用例、typecheck、lint（0 errors/6 既有 warnings）、vite build 通过、`A11Y_AUDIT_PASS`；视觉基线 `chat-light / workbench-dark / terminal-light` 已校准；新增截图走查覆盖浅/深主题、对话/授权/执行摘要、设置/命令面板/新建项目、7 个能力视图、5 个工作台标签、折叠与 hover 态；7 个能力视图 0 运行时错误；后端 1,748 passed / 2 skipped；`release.sh --version 0.9.36` 安装验证。

## [0.9.35] - 2026-12-20
### 评估问题整改第十一批（i18n 第一阶段：zh-CN / en-US 双语字典与语言切换，核心壳层迁移）
- **i18n 基础设施（P0-3 续）**：
  - `client/src/i18n/strings.ts` 重构：`zhCN` 扩充至 **266 键**（保留既有 85 键逐字不变），新增 `enUS: Record<StringKey, string>`（类型保证键齐全）；新增 `Locale = "zh-CN" | "en-US"`、`LOCALE_OPTIONS`、`LOCALE_STORAGE_KEY = "entelechy.locale"`、`getLocale/localeTag/setLocale/initLocale/subscribeLocale/useLocale`（`useSyncExternalStore` 触发重渲染）。
  - 语言切换即时生效并持久化到 localStorage；`initLocale()` 在 `main.tsx` 首屏前恢复语言并同步 `document.documentElement.lang`；默认仍为 `zh-CN`，既有中文断言全部不变。
- **设置面板语言切换**：外观分组新增「语言 / Language」分段控件（简体中文 / English），点击即切换并重渲染全部壳层；托管额度数字/到期日期按当前 locale 格式化。
- **核心壳层迁移（zh/en 双语）**：
  - `App.tsx`：窗口栏/侧栏/工作台按钮、欢迎与加载文案、后端启动失败/超时、托盘状态、待审批卡片、研究提纲默认回退、后台任务前缀、命令面板（新建/主题/模式/重连/前往各能力/设置）、全部 toast 与授权提示。
  - `Sidebar.tsx`：主导航、项目切换/新建项目弹窗、会话列表（未命名/条数/时间/删除）、空态、底部统计与主题/设置按钮。
  - `SettingsPanel.tsx`：托管、后台常驻、模型服务（Provider/模型/Key 保存/测试/清除及全部结果消息）、外观（主题+语言）、连接、快捷键、关于更新检查共约 100 条文案。
  - `Rail.tsx`：`RAIL_ITEMS` 改为 `getRailItems()` 渲染时解析（模块加载期不再固化中文），补齐导航 aria/标题/主题/设置文案；`Splash.tsx`、`PanelShell.tsx`（重试按钮）；`lib/util.ts` 的 `fmtTime` 按 locale 格式化时间。
- **测试**：`strings.test.ts` 扩充至 8 项（zh 基线、占位符插值、en/zh 键与占位符完全对齐、运行时切换、localStorage 持久化与 `<html lang>` 同步/回退、语言选项、`useLocale` 订阅重渲染）；新增 `tests/test_w47_batch10_fixes.py`（4 项：字典键/占位符对齐、zh 默认文案保持、语言切换基础设施、壳层组件接线）；前端 Vitest 12 文件 **40 用例**、typecheck/build 通过、`A11Y_AUDIT_PASS`；后端 1748 passed / 2 skipped。
- **范围说明**：聊天/技能/研究等其余面板仍为中文，英文模式下保持中文且不报错，将在 0.9.36+ 分批迁移。

## [0.9.34] - 2026-12-20
### 评估问题整改第十批（CSS `!important` 收敛 158→12 + 视觉基线校准）
- **CSS 级联重构（P0-3 续）**：
  - 将 `07-themes.css`（112）、`05-views.css`（25）、`06-panels.css`（7）、`03-chat.css`（1）、`04-components.css`（1 处 focus 重复）中依赖 `!important` 的覆盖规则改为**显式 `html[data-theme][data-theme]` 高阶选择器**（必要时 `html[data-theme][data-theme]:not(...)` / `:root[data-theme][data-theme]`），保持原层叠优先级且不再使用 `!important`；`!important` 总量 **158 → 12**。
  - 残留 12 处均为必要例外：`prefers-reduced-motion` 动效降级（04/05 共 7 decl）、全局键盘 `:focus-visible` 焦点环（08，1）、workbench 基础伪元素/状态点（09，4）。
  - 视觉对比：重构前后 Edge/Playwright 截图 `chat-light` / `workbench-dark` / `terminal-light` 像素差异约 1.3%（仅中央提示卡区域亚像素/1px 级变化，人工走查布局与内容一致）；已将 3 张 `client/e2e/visual-baseline/*.png` 校准到当前构建。
  - 新增 `tests/test_w46_batch9_fixes.py`（2 项：`!important` 总量≤15 且主题/面板/聊天为 0、显式特异性与 reduced-motion 保留）；后端 1744 passed / 2 skipped；前端 Vitest 12 文件 34 用例、`A11Y_AUDIT_PASS`。

## [0.9.33] - 2026-12-19
### 评估问题整改第九批（深度研究提纲编辑 UI）
- **后端 `/research/plan`（P0-2 续）**：POST `{topic}` 调用 `plan_facets(topic, cfg)` 返回建议研究角度（3–4 个），供前端确认/编辑；空 topic 返回 400。
- **前端研究提纲确认弹窗（P0-2 续）**：
  - 新增 `ResearchOutlineModal.tsx`：主题展示 + 可编辑研究角度 textarea（每行一个，显示数量提示）、「重新拆解」「取消」「开始研究」按钮；加载状态、错误 alert、Esc 关闭（loading 时禁用）、focus trap、`role=dialog aria-modal=true`；新增响应式 CSS（12px+ 字号）。
  - `api.ts` 新增 `planResearch(topic)`，`streamResearch` 支持传 `facets`；`App.tsx` 检测到研究意图后先弹出提纲确认（调用 `/research/plan` 自动拆解，失败回退默认 3 个角度并提示可编辑），确认后带 facets 启动研究流；重新拆解可反复生成。
  - 新增 `tests/test_w45_batch8_fixes.py`（3 项：API/客户端接线、App 流程接入、弹窗 a11y/按钮类型）与 `ResearchOutlineModal.test.tsx`（3 项：编辑确认、重新拆解/取消/空提纲禁用、加载/错误态）；后端 1742 passed / 2 skipped；前端 Vitest 12 文件 34 用例、typecheck/build 通过、`A11Y_AUDIT_PASS`。

## [0.9.32] - 2026-12-19
### 评估问题整改第八批补丁 2（语义核验真实 LLM 输出预算）
- 定位到 0.9.31 实机 `claim_support` 仍被跳过：dots reasoning 模型在 `reasoning_effort=low` 下 700 max_tokens 被推理耗尽，返回空 content（无异常）。将 `_verify_claim_support` 的 max_tokens 提升到 3000；本地真实 dots LLM 验证返回严格行格式（例如 `0|partial|...`），解析得到 `checked=5, supported=1, partial=2, unsupported=2, skipped=False`。
- 保持 0.9.31 的逐行格式 + JSON 兼容解析与优雅跳过；后端测试 1739 passed / 2 skipped 不变；前端 31 用例不变。

## [0.9.31] - 2026-12-19
### 评估问题整改第八批补丁（语义核验输出鲁棒性）
- 实机 0.9.30 深度研究发现：claim_support 因真实 LLM 输出未通过严格 JSON 解析而触发优雅跳过。0.9.31 将 `_verify_claim_support` 提示改为更省 token 的逐行格式 `index|supported|reason`（每行一条，避免 JSON/Markdown），max_claims 5、claim≤200字、excerpt≤420字、总证据≤900字、max_tokens 700；解析同时兼容行格式与旧 JSON 格式，再失败仍优雅跳过不阻断报告。
- 新增 `test_w44` 行格式解析用例（w44 共 5 项）；后端 1739 passed / 2 skipped；前端不变 31 用例。

## [0.9.30] - 2026-12-19
### 评估问题整改第八批（LLM 语义级 claim 支持度核验）
- **研究源文摘录（P0-2 续）**：
  - `research_facet` 返回的每个来源附带 `excerpt`（来自本次检索结果 content/snippet，清洗后最多 800 字），随 `run_deep_research` 合并进入来源池，供语义核验使用。
  - 修复 `deep_research.py` 缺失 `import json` 导致 JSON 解析路径静默失败的问题。
- **LLM claim→evidence 支持度核验（P0-2 续）**：
  - 新增 `_verify_claim_support(report, allowed_sources, config, max_claims=8)`：取带引用 claims（证据核对表）与对应来源 excerpt，提示模型仅依据证据摘录输出严格 JSON `{"checks":[{"index","status":"supported|partial|unsupported","reason"}]}`，禁止外部知识；无 excerpt/解析失败/异常时优雅跳过（不阻断报告）。
  - `run_deep_research` 在报告完整且有来源时执行语义核验，结果写入 `citation_audit.claim_support`（`checked/supported/partial/unsupported/details`）；不完整报告不额外调用 LLM（保持既有重试调用次数断言）。
  - 前端 `ResearchCard` 新增「观点支持 supported/checked」徽章（存在 unsupported 时琥珀色警告，否则绿色）；types/api 同步。
  - 新增 `tests/test_w44_batch7_fixes.py`（4 项：LLM JSON 解析与计数、非法 JSON 回退、无 excerpt 跳过且不调用 LLM、结果/UI 接线）；后端 1738 passed / 2 skipped，前端 Vitest 11 文件 31 用例、typecheck/build 通过。

## [0.9.29] - 2026-12-19
### 评估问题整改第七批（AI 整页改写 PPTX 幻灯片）
- **幻灯片级 AI 改写后端（P0-5 续）**：
  - `artifacts/edit.py` 新增 `extract_pptx_slide()`（按页提取标题/正文/页数，供 AI 提示）与 `upgrade_pptx_slide()`（保留首个段落/run 样式重写标题与要点，生成新不可变版本，lineage 记录 `ai_rewrite_slide` + before/after + instruction）；同时修复 `_set_paragraph_text` 无 run 时 `add_run(new_text)` 的 python-pptx 兼容问题。
  - 新增 `POST /artifacts/{artifact_id}/rewrite`（loopback）：取当前页文本 → 调 LLM low-reasoning 输出严格 JSON `{title, bullets}` → 校验（3-6 条、截断上限） → 写入新版本；LLM 失败/格式无效返回 502；非 PPTX/越界页返回 400。
- **前端 AI 改写 UI（P0-5 续）**：
  - `api.ts` 新增 `rewriteArtifactSlide()`；`ArtifactPreview` 幻灯片预览新增「AI 改写本页」：页码 + 改写要求输入，提交后调用 rewrite 接口，成功后切到新版本文件名、刷新预览并提示「AI 已改写为第 N 版」；错误 role=alert；Vitest 新增第 3 项（验证调用参数 `slide_index/instruction` 与新版本重载），前端 11 文件 31 用例。
  - 新增 `tests/test_w43_batch6_fixes.py`（3 项：页文本提取、改写新版本与文本落地、API/前端接线）；后端 1734 passed / 2 skipped。

## [0.9.28] - 2026-12-19
### 评估问题整改第六批（PPTX 幻灯片级局部文本编辑 UI）
- **ArtifactPreview 幻灯片局部编辑（P0-5 续）**：
  - 在幻灯片结构化预览（`kind=slides`）下新增「编辑本页文本」面板：页码、查找文本、替换为；提交时按当前预览文件名在 `listArtifacts` 中解析 `artifact_id`，调用 `editArtifact(operation="replace_slide_text", slide_index, find, replace)` 生成**新版本**，成功后自动切换到新版本文件名并刷新预览、显示「已保存为第 N 版」；空查找/非法页码/非版本化文件/接口错误显示 `role="alert"`；保存中禁用按钮。
  - 新增预览编辑 CSS（响应式三列表单、12px+ 字号、focus-visible 兼容）；`ArtifactPreview` 用 `activeName` 状态承接版本切换并同步 prop。
  - 新增 `ArtifactPreview.edit.test.tsx` 2 项：验证任务参数（slide_index/find/replace）、新版本预览重载、空查找校验不调用接口；前端 Vitest 11 文件 **30 用例**通过，typecheck/build 通过，`A11Y_AUDIT_PASS`。
  - 说明：本轮为确定性查找/替换的 slide-level 局部编辑 UI；LLM 驱动的「整页重写」与渲染级视觉 QA 仍待后续批次，后端 `edit_artifact` 已具备新版本/冲突/索引校验。

## [0.9.27] - 2026-12-19
### 评估问题整改第五批（研究证据核对表 + 静态可访问性 CI 门禁）
- **研究 claim→evidence 证据核对表（P0-2 续）**：
  - `deep_research._build_evidence_ledger(report, allowed_sources)`：把带引用的正文要点拆成 `{claim, section, sources[{title,url,verified,quality}]}` 证据表（最多 24 条；未命中检索来源集合的链接标记 `verified=false`），去 Markdown 链接保留纯 claim；`run_deep_research` 结果新增 `evidence_ledger`。
  - 前端 `ResearchCard` 新增可折叠「证据核对表（N 条要点）」：逐条展示 claim、所属章节与来源链接；types/api/App 同步；新增 Vitest 断言。
- **静态可访问性 CI 门禁（P0-3 续）**：
  - 新增零依赖 `scripts/a11y_audit.py`：扫描全部 TSX 检查 `<button>` 必须有显式 `type` 与可访问名称（文本/aria-label/aria-labelledby/title）、`<img>` 必须有 alt 或 aria-hidden；扫描全部 CSS 禁止 `outline:none`、禁止 <12px 字号、禁止低对比浅色灰字、断言全局 `:focus-visible` 2px 焦点环存在。
  - `.github/workflows/ci.yml` 的 client job 新增 `Static accessibility & readability audit` 步骤（阻断级）；当前仓库 `A11Y_AUDIT_PASS`（247 buttons / 0 missing type / 0 unlabeled icon button / 0 missing alt）。
  - 新增 `tests/test_w42_batch5_fixes.py`（5 项：证据表映射/未验证标记/结果字段/静态门禁通过/CI 接线）；后端 1731 passed / 2 skipped，前端 Vitest 10 文件 28 用例。

## [0.9.26] - 2026-12-19
### 评估问题整改第四批（研究单节重跑 UI + PPTX→PDF 导出）
- **深度研究单节重跑 UI（P0-2 续）**：
  - `api.ts` 新增 `rerunResearchFacet(facet, maxSources)` 调用 `POST /research/facet`；`ResearchCard` 每个 facet 增加「重跑」按钮，运行中禁用并显示“重跑中…”，完成后展开「补充研究 · facet」面板（轮数、来源数、findings 文本、带可信度标签的来源链接），失败显示可访问 alert；新增对应 CSS（≥12px 字号、focus-visible）。
  - 新增 Vitest：点击重跑 → 显示 `2 轮检索 · 1 个来源`、补充事实与 `官方/学术 5/5`；前端 Vitest 28 用例通过。
- **PPTX→PDF 导出（P0-5 续）**：
  - `export_artifact(..., format="pdf")`；`POST /artifacts/{id}/export` 透传 `format`。若检测到 LibreOffice（PATH 或 /Applications/LibreOffice.app）则 headless 转 PDF（renderer=libreoffice）；否则对 PPTX 使用 **PyMuPDF 文本版回退渲染**（960×540 页面、取主题色装饰条、中文 `china-s` 字体、标题/正文/表格/图表说明分块排版），返回 `format=pdf / mime=application/pdf / renderer=pymupdf_text_fallback / warning`；DOCX 无 LibreOffice 时返回明确 501 提示；未知格式 400。
  - 新增 `tests/test_w41_batch4_fixes.py`（4 项：中文字符保留与页数、导出结果元数据/warning、未知格式拒绝、API 透传 format 与 facet 路由）；后端 1726 passed / 2 skipped。

## [0.9.25] - 2026-12-19
### 评估问题整改第三批（研究要点核验/单节重跑 API + PPT 版式 QA + CSS 焦点清理）
- **深度研究 claim→citation 覆盖率（P0-2 续）**：
  - `deep_research._audit_claim_coverage()` 解析报告正文（排除标题/表格/代码块/参考来源），把项目符号与句子拆为 claims，统计带 Markdown 链接或 `[n]` 标记的要点数、覆盖率、各章节引用覆盖及缺引用章节；写入 `citation_audit.claim_coverage`（`total_claims/cited_claims/uncited_claims/coverage/sections_*`）。
  - 前端 `ResearchCard` 元信息展示「要点引用 cited/total」，新增覆盖率徽章（≥60% 绿色 / 否则琥珀色）；types/api/测试同步。
  - 新增 `POST /research/facet`：按单个 facet 重跑/补充研究（调用 `research_facet`，返回 findings/sources/rounds），为后续提纲编辑与单节重跑 UI 提供后端能力。
- **PPT 版式 QA（P0-5 续）**：
  - `verifier.audit_pptx_layout()` 无渲染依赖启发式检查：空页、标题过长、文本框溢出风险、段落过密、表格行>14/列>7；并统计原生图表/PNG 图表/带 notes 页数与评分。
  - `verify_artifact_file()` 对 pptx 增加 `layout_qa` 检查（有问题 warn、否则 pass）并在结果返回 `layout_audit`；正常演示文稿 100 分通过，异常 deck 可定位问题页与类型。
- **可访问性 CSS 清理（P0-3 续）**：
  - 清除全部 26 处 `outline: none` 声明（0 残留），统一由全局 `:focus-visible` 2px accent 焦点环 + 组件既有 focus 阴影保障键盘可见焦点；w40 增加回归断言。
  - 新增 `tests/test_w40_batch3_fixes.py`（6 项：claim 覆盖拆分/全覆盖/端点、正常与异常 PPT layout QA、CSS 无 outline:none）；后端 1722 passed / 2 skipped，前端 Vitest 10 文件 27 用例、typecheck/build 通过。

## [0.9.24] - 2026-12-19
### 评估问题整改第二批（研究迭代反思 + PPT 品牌/场景模板）
- **深度研究迭代反思（P0-2 续）**：
  - `research_facet` 第一波并行三查询（原问题 +「最新 数据 分析」+「风险 挑战 案例」）；空结果自动换查询重试。
  - **反思补充波**：若首轮有效要点 <3 个来源或没有任何权威来源（官方/学术/权威媒体），自动追加一次权威检索（「官方 数据 报告」+「权威 来源 统计」）并把新增结果并入 digest 重新综合（reflection 提示要求覆盖新增权威来源、剔除重复/低质）；结果写入 `rounds`（1 或 2）；`research_facet` 返回的 `sources` 也带 `quality`。
  - 前端 `ResearchCard` 元信息展示「权威来源 n 个」（`sourceSummary.authoritative`），types/App 同步。
- **PPT 品牌包与场景模板（P0-5 续）**：
  - 新增内置 PPTX 场景模板：`academic`（学术答辩·紫）、`product`（产品发布·青）、`minimal`（极简汇报·墨）；主题色新增 purple/teal/ink。
  - 新增**自定义品牌模板加载**：从 `ENTELECHY_TEMPLATES_DIR` 或 `<config>/templates/*.json` 读取品牌模板（id/kind/name/description/theme/colors{accent,bg,heading,muted} 或 docx accent/footer），`template_colors()` 解析 hex 覆盖色板，`create_pptx_artifact` 使用品牌色；`/artifacts/templates` 自动列出 `custom: true` 自定义模板；非法文件名/颜色安全忽略。
  - 新增 `tests/test_w39_batch2_fixes.py`（4 项：弱来源触发反思第二波、强来源跳过反思、内置场景模板、自定义品牌颜色落到 PPT 封面）；后端 1716 passed / 2 skipped；前端 Vitest 27 用例、typecheck 通过。

## [0.9.23] - 2026-12-19
### 评估问题修复第一批（P0-1 / P0-2 / P0-3 / P0-5）
- **代码开发回默认主链（P0-1）**：
  - `tools/profiles.py` 新增 `select_tool_profile()` 与 `resolve_task_profile()`：编码意图任务（修复 bug/重构/测试/git/实现接口/脚本等中英文模式）自动从 `core` 升级到 `coding` 画像，使 `code_session_create/run/verify/pr/list/cleanup` 与 `git_add/commit/branch/stash` 在普通聊天/任务流可见；coding 任务默认 `max_iterations≥45`、`max_tool_calls≥80`、`auto_plan=True`。
  - `TaskRequest.tool_profile` 支持显式指定画像；`task/stream` 创建 Run 时记录 `spec.tool_profile` 与 policy；`_build_runner_for_run()` 读取并应用 Run 的 tool_profile 与预算（修复此前 runner 只读全局 config、忽略 per-run profile 的问题）。
- **深度研究证据体系与来源卡片（P0-2 前端/可信度部分）**：
  - `deep_research.source_quality()` 按域名分级（official 官方/学术 5、authoritative_media 权威媒体 4、general 3、unknown 2）；检索结果按可信度排序并标注进 facet 提示词，单页正文摘要 1400→2200 字；结果新增 `sources[].quality` 与 `source_summary{total, authoritative, by_tier}`。
  - 前端抽出 `ResearchCard.tsx`：显示来源数、引用核验徽章（通过/待核实）、报告不完整警告、Markdown/Word/PPT 下载按钮、可折叠参考来源列表（标题/链接/可信度标签）；App research 状态补齐 sources/citationAudit/reportComplete/docx/pptx；新增 Vitest 组件测试。
- **设计系统可读性与可访问性（P0-3 第一批）**：
  - 浅色主题硬编码低对比灰字（`#969696` 2.96:1、`#a1a1a1` 2.58:1、`#a2a2a2`、`#8b8b86` 等）统一改为 `#5b6472`（白底约 6.0:1），同时保持层级；`05-views.css`/`07-themes.css` 同步。
  - 全量 CSS 字号低于 12px 的 374 处声明统一提升到 `12px`（含 9/10/11/10.5px）；TSX 无 <12 内联字号；新增全局 `:focus-visible` 2px accent 焦点环（覆盖组件级 outline 重置）。
  - 新增后端回归测试检查低对比色/小字号/focus ring。
- **PPT 原生可编辑图表（P0-5 第一批）**：
  - `document_gen.add_native_chart_shape()` 用 python-pptx 生成原生 bar/line/pie/hbar 图表（嵌入 workbook 数据、中文标题/字体、双系列/图例、配色、数据标签），`make_pptx` 与 `/artifacts/generate` 默认优先原生图表，失败或 `chart.native=false` 时回退现有 matplotlib PNG；用户在 PowerPoint 中可直接改数。
  - 同步更新 w37 图表断言（原生 chart + embedded workbook）；新增 `tests/test_w38_p0_fixes.py`（10 项：code profile/预算/TaskRequest、design 可读性、原生图表、research 来源分级/摘要）。
- **测试**：后端 1712 passed / 2 skipped（w38 10 项）；前端 Vitest 10 文件 27 用例；typecheck 通过、ESLint 0 error。

## [0.9.22] - 2026-12-19
### 冻结后端 PPT 演讲者备注丢失修复（0.9.21 实机验收发现）
- **实机发现**：0.9.21 安装版生成的研究 PPTX 与 `/artifacts/generate` 输出的 `notes` 均为空（无 `ppt/notesSlides`）。
- **根因**：python-pptx 的 `parse_from_template()` 以 `dirname(pptx/oxml/__init__.py)/../templates/notes.xml` 打开备注/主题模板；PyInstaller 打包了 `pptx/templates` 数据但未创建 `pptx/oxml` 目录，冻结运行时 `open(.../pptx/oxml/../templates/notes.xml)` 抛 `FileNotFoundError`，且调用处 `except: pass` 静默吞掉。
- **修复**：`entelechy-backend.spec` 额外把 `pptx/oxml/__init__.py` 作为 data 打入 `pptx/oxml/` 使路径可解析；`make_pptx` 与 `artifacts/generate.py` 写入 notes 失败改为记录 warning 不再静默；新增单测（本地 notes 持久化 + spec 包含 `pptx/oxml`）。w37 扩至 23 项，全量 pytest 1702 passed / 2 skipped。

## [0.9.21] - 2026-12-19
### 深度研究 PPT 演示质量与子问题检索覆盖完善
- **研究 PPTX 更完整（`_markdown_to_deck_spec`）**：
  - 解析报告中的 Markdown 表格为真正的 `table` 布局页（最多 2 张/节，自动截断 6 列×12 行，清理链接/粗体）；此前表格行被直接丢弃。
  - 每节要点超过 6 条时自动生成「标题（续）」续页（最多 3 页/节），不再静默丢弃后续要点。
  - 每张内容页写入演讲者备注（`notes`，最多 900 字正文，移除 Markdown 链接/粗体），便于答辩/汇报。
  - 总页数上限由 12 提升到 18；新增 `_deck_clean` / `_parse_md_table` 辅助。
- **子问题检索并行多查询（`research_facet`）**：首次检索同时发起原问题与「<子问题> 最新 数据 分析」两个查询（`web_search(..., queries=[...])` 并行合并去重、最多保留 `max_results` 条），提升来源覆盖并降低单个查询被限流/失败的影响；空结果重试逻辑保留。
- **测试**：w37 扩至 21 项（新增：deck 表格解析+续页+notes、research_facet 并行多查询参数与来源）；全量 pytest 1700 passed / 2 skipped。

## [0.9.20] - 2026-12-19
### 图表字体缓存统一与启动预热（0.9.19 实机发现）
- **实机发现**：0.9.19 安装版首次调用 `/artifacts/generate` 生成带 chart 的 PPTX 耗时 27.4s（日志 `Matplotlib is building the font cache`），30s HTTP 超时会中断；原因是冻结 sidecar 未固定 `MPLCONFIGDIR`，与托管科学 venv/sandbox 各自维护字体缓存。
- **统一缓存目录**：`entelechy/__init__.py` 导入时即确保 `~/.entelechy/mplconfig` 存在并 `setdefault("MPLCONFIGDIR", ...)`，使冻结后端、科学 venv、run_python_analysis 与 code_execute 沙箱共享同一 `fontlist-v3.11.0.json` 缓存（当前三处 matplotlib 均为 3.11.2）。
- **后台预热**：`create_app()` 启动后新增 daemon 线程 `mpl-warmup` 构建字体缓存（不阻塞 `/health`；首次冷启动后持久化，后续启动/图表渲染近即时）。
- 实机 0.9.19 已验收：`/python/status` 显示 `openpyxl/xlrd` 已就绪；Agent 12.1s 完成 `run_python_analysis` 读 `input_data.xlsx`（4×3、corr 0.134）+ `make_docx` 生成含真项目符号/粗体/Word 超链接/Word 表格的 `excel_report_0919.docx`；`/artifacts/generate` 生成 6 页 PPTX（agenda/kpi/chart/steps/cards，chart 页含图片）。

## [0.9.19] - 2026-12-19
### 文档/PPT 产物与数据分析、深度检索细节完善
- **Word 文档 Markdown 渲染（make_docx / 深度研究报告）**：`_emit_lines` 支持 `-/*/•` 项目符号、`1.` 编号列表、`###/##/#` 标题、`**粗体**` 为真加粗、`[text](url)` 为可点击 Word 超链接，以及连续 Markdown 表格 `| ... |` 转为真正的 Word 表格（Light Grid Accent 1）；分隔线与空行跳过；深度研究导出的 `.docx` 自动获得可读排版与可点击参考文献。
- **数据分析 Excel 输入**：`run_python_analysis` 当 `input_data` 是 `.xlsx/.xls` 文件时保留扩展名复制为 `input_data.xlsx/.xls`（CSV/文本仍为 `input_data.csv`），结果返回 `input_file`；工具描述明确 `pd.read_excel('input_data.xlsx')` 用法；产物隔离排除 `input_data.*`。托管科学环境 `SCIENCE_PACKAGES` 增加 `openpyxl` 与 `xlrd`（探测与安装文案同步），实机 venv 已补装（openpyxl 3.1.5 / xlrd 2.0.2）。
- **PPT 产物生成器（`/artifacts/generate` kind=pptx）布局对齐**：新增 `chart`（bar/line/pie/hbar，支持数值字符串、双系列、`series_names`、中文字体、稳定缓存 `_artifact_chart_*.png`）、`kpi/metrics/stats`（最多 4 指标卡片）、`agenda/toc`（编号目录）、`steps`（步骤卡片）、`cards`（2×2/3 列要点卡）；渲染失败回退 bullets；`artifact_generate` 工具描述列出全部布局与 DOCX Markdown 能力。
- **深度研究检索可靠性**：`plan_facets` 增加 `reasoning_effort=low`、600 token、```json 代码块与数组提取容错；`research_facet` 当首次 web_search 返回空时等待 1.2s 用「<子问题> 最新 数据 分析」重试一次，降低搜索后端偶发无结果导致的整题失败。
- **测试**：w37 扩至 19 项（新增 DOCX Markdown 项目符号/粗体/超链接/表格、Excel input_data + 产物隔离、artifact pptx chart/kpi/agenda/steps/cards）；全量 pytest 1698 passed / 2 skipped。

## [0.9.18] - 2026-12-19
### 深度研究子问题检索与完整性判定修复（0.9.17 实机复验发现）
- **0.9.17 实机复验发现两个残留问题**：
  1. 报告完整性判定仍会被正文里的“风险/建议”等词误判为完整，导致综合只输出 3 个章节（缺「争议与风险」「建议与展望」）也不重试；
  2. `research_facet` 走 ReActAgent 时最终答案被 reasoning 预算截断在 URL 中间（仅 110 字、只有 1 个被截断来源），导致整篇报告只剩 1 个来源。
- **完整性判定改为标题级**：`_missing_required_sections()` 只检查 markdown 标题（`#{1,4}`）中的 5 个必备章节；`_is_report_complete()` 要求 ≥150 字且 5 个章节标题齐全；重试提示具体缺失章节；二次仍缺失时执行**章节修复调用**（仅补缺失章节并追加）；最终仍不完整才追加透明警告；source_count==0 时同步返回 `report_complete=false`。
- **`research_facet` 重写为直接接地检索**：单次 `web_search(fetch_content=True)` + 低 reasoning 综合调用（3500/6000 max_tokens 重试），提示词硬性要求逐字复制完整 URL 并闭合括号；输出校验（无未闭合链接、所有引用 URL 必须属于本次真实检索结果）；校验失败时使用真实检索结果生成**确定性带完整链接的要点**，不再因模型截断丢失来源。无检索结果时返回诚实失败（不编造）。
- **实机验证（源码后端 0.9.18 代码）**：CPI/PPI 主题单 facet `/research/run`（export_pptx=true）113.9s：`report_complete=true`、5 个二级章节齐全、2 个真实来源 2/2 verified（`grounded: true`）、facet findings 链接完整、docx + 7 页 pptx 全部生成。
- **测试**：w37 扩至 16 项（新增：标题级完整性避免正文误判、截断 facet 答案确定性回退完整链接、空检索诚实失败）；全量 pytest 1695 passed / 2 skipped。

## [0.9.17] - 2026-12-19
### 深度研究综合完整性与研究报告 PPT 质量修复（实机发现）
- **实机发现**：0.9.15/0.9.16 实跑 `/research/run`（2 个 facet、9 个来源）时，综合阶段 `max_tokens=4000` 被 reasoning 预算挤占导致报告在「3.1 关键发现」中途截断（finish_reason=length），但仍 `success=True`；引用核验正确标出被截断 URL；研究 PPT 还把正文前的「报告撰写」与 `---` 生成了占位「概述」页。
- **综合完整性修复**：`run_deep_research` 改为先以 `max_tokens=6000, reasoning_effort=low` 生成，使用 `_is_report_complete()` 检查 5 个必备章节（执行摘要/背景/关键发现/争议与风险/建议与展望）与最低篇幅（≥150 字）；不完整时带明确“完整输出到最后一部分”提示以 `max_tokens=10000` 重试一次；仍不完整则在报告末尾追加透明警告并在结果返回 `report_complete: False`。
- **研究 PPT 解析修复**：`_markdown_to_deck_spec` 跳过正文前元信息/`---` 分隔线/表格行，目录页只取顶层 `##` 章节；避免产生空的「概述」页。
- **实机复验（源码后端 0.9.17 代码）**：单 facet `/research/run`（export_pptx=true）137.6s 成功，`report_complete: true`、报告 2312 字含全部 5 个章节、4/4 引用 verified（`grounded: true`）、docx+pptx（6 页）全部生成。
- **测试**：w37 扩至 13 项（新增综合不完整重试/警告、deck 解析跳过前言与分隔线）；全量 pytest 1692 passed / 2 skipped。

## [0.9.16] - 2026-12-19
### 实机验证发现的工具暴露与绘图环境修复
- **Agent 默认工具画像补齐关键能力**：`run_python_analysis` 与 `deep_research` 此前只出现在 coding/admin 画像，默认 `core` 画像（Agent 实际拿到的函数 schema）里没有，导致实机任务中模型被提示词要求调用却看不到工具、只能退回 `code_execute`；`deep_research` 也无法被 Agent 直接调用。现两者纳入 `CORE_TOOLS`（core 41 个工具 / 6715 schema tokens，仍低于 8000 预算）；`parallel_solve` 等仍保持不在 core。同步更新 `tests/test_w03_tool_profiles_harness.py` 断言。
- **code_execute 沙箱 matplotlib 字体缓存持久化**：`Sandbox._execute_subprocess` 的受限环境新增 `MPLBACKEND=Agg` 与稳定 `MPLCONFIGDIR=~/.entelechy/mplconfig`，避免每次运行都在临时 HOME 重建字体缓存（12–30s）被短超时杀掉；实测首次 13.9s 成功、第二次 0.52s。`run_python_analysis` 也共用 `~/.entelechy/mplconfig` 作为缓存目录。
- **实机 triage 记录**：0.9.15 已实测 `analyze_spreadsheet` 数据画像（macrodata.csv：203×14、缺失/统计/强相关全部正确返回）；随后发现上述工具画像与 matplotlib 超时问题，故 0.9.16 修复后重测。

## [0.9.15] - 2026-12-19
### 实际能力强化：数据分析 / PPT 制作 / 深度研究
- **数据分析（run_python_analysis + analyze_spreadsheet）**：
  - 修复冻结版 `run_python_analysis` 误用 `sys.executable`（sidecar 二进制）作为 Python 解释器的问题：统一走 `_resolve_python_cmd()`（托管科学 venv / 科学 Python 栈），使用干净环境变量（剔除 `_PYI_*`/`ENTELECHY_*`/PYTHONHOME 等），独立进程组 + 超时 killpg，新增 `timeout` 参数（默认 120s，5–600s 可调）与 `timed_out`/`duration` 返回字段。
  - 产物隔离：运行前后对 generated 目录做快照，仅返回本次新建/更新的图表与数据文件，不再把历史 `.png/.csv` 全部塞回给模型；支持 png/jpg/csv/json/xlsx/md/html。
  - 图表增强：预注入 matplotlib 中文字体回退（PingFang SC/STHeiti/宋体/Noto 等）与 `axes.unicode_minus=False`；自动保存未显式 `savefig` 的图表（`plt.show()` 或退出时保存为 `<filename>_figN.png`），已保存的图不重复；持久化 `MPLCONFIGDIR`。
  - `analyze_spreadsheet` 升级为**数据画像**：读取 Excel 全部工作表；CSV 自动尝试 UTF-8 BOM/UTF-8/GB18030/Latin-1；输出每表行列/重复行、列类型/缺失数/缺失率/唯一值、数值统计（count/mean/std/min/25%/50%/75%/max）、分类列 Top5、|r|≥0.6 强相关对、前 8 行预览；返回结构化 `profile`、`metadata.sheet_names` 与 `tables`；tool 描述同步更新。
- **PPT 制作（make_pptx）**：
  - chart 布局支持数值字符串（含千分位/百分号）自动转数值、`series_names`/`legend` 图例名、饼图调色板循环、稳定哈希缓存文件名 `_chart_*.png`；非法数值安全回退 bullets。
  - table 布局修复行宽超过列数时的 `IndexError`（切片+补齐）、超长表格限制 12 行并追加省略行保证不溢出页面、按内容长度加权列宽、按行列数自适应字号。
  - bullets 密集内容自动缩字号；写入 PPT 文档属性 title/author/subject。
- **深度研究（deep_research）**：
  - 来源治理：从各子问题结果提取/去重真实 URL（`extract_sources`），报告缺少参考文献时自动追加 `## 参考来源` 编号列表；综合提示词只允许引用可用来源列表；结果新增 `sources`、`source_count`、`citation_audit`（已核验/未核验引用）、`failed_facets`；部分子问题失败时仍产出一份带明确失败记录的报告。
  - 修复 Word 导出文件名不一致（`make_docx(..., filename=docx_name)`）；新增 `export_pptx` 参数（tool/`/research/run`/`/research/stream` 透传），将 markdown 报告确定性转换为目录页+要点页的 PPTX（`<report>.pptx`），返回下载链接。
  - `research_facet` 提示词要求每条事实附 `[来源标题](URL)`、可用 `web_fetch(..., allow_pdf=true)` 精读 PDF、禁止编造 URL。
- **web_fetch 研究源支持**：`allow_pdf=True` 时下载 PDF（≤25MB）并用 PyMuPDF 逐页提取文本（默认仍拒绝二进制以保持旧行为/安全）；HTML 按 header charset → BOM/`<meta charset>` → charset_normalizer 解码，修复 GBK/GB18030 页面中文乱码。
- **工具与提示词**：`deep_research` 工具新增 `export_pptx`，`web_fetch` 新增 `allow_pdf`，`run_python_analysis` 新增 `timeout`/自动保存说明；Agent 系统提示补充“先 analyze_spreadsheet 再 run_python_analysis”“深度研究需要汇报材料时传 export_pptx=true”。
- **测试**：新增 `tests/test_w37_capability_upgrades.py`（11 项）；全量 pytest 1690 passed / 2 skipped。

## [0.9.14] - 2026-12-19
### 冷启动结构性优化（onefile → onedir）与浏览器编码修复
- **侧后端改为 PyInstaller onedir + Tauri 资源打包**：
  - `entelechy-backend.spec`：`EXE(..., exclude_binaries=True)` + `COLLECT(...)` 输出 onedir 目录，免去每次启动解包 133MB 单文件归档的开销。
  - `build_backend.sh`：构建后暂存到 `client/src-tauri/backend/`（含 `.gitkeep` 占位），冒烟直接从暂存路径启动；不再复制单文件到 `binaries/`。
  - `tauri.conf.json`：移除 `externalBin`，新增 `bundle.resources: {"backend/": "backend/"}` 将 onedir 目录打入 `Contents/Resources/backend/`。
  - `lib.rs` `spawn_backend`：优先解析 `ENTELECHY_BACKEND_BIN` → `app.path().resource_dir()/backend/entelechy-backend` → `../Resources/backend/...`，通过 `app.shell().command(...)` 启动（保留 legacy sidecar 回退）；保留 `--supervisor-pid` 生命周期联动。
  - `release.sh`：停止/等待进程的匹配模式兼容 `Contents/Resources/backend/entelechy-backend`；安装到 `/Applications` 后自动用 PlistBuddy 将既有 LaunchAgent 的 `ProgramArguments[0]` 迁移到资源后端路径；`.gitignore` 忽略 `src-tauri/backend/*` 但保留 `.gitkeep`。
  - 实测（暂存 onedir 可执行文件）：`--help` **0.08s**、完整启动到 `/health` **0.43s**（此前 onefile warm 5.9s / cold 8.1s、源码 0.5s），冷启动问题已解决。
- **浏览器无 charset 页面中文乱码修复**：`browser/worker.py` 在 context 上注册文档路由；当文档响应 `Content-Type` 与 HTML `<meta>` 均未声明 charset、且响应体是合法 UTF-8 时，补充 `; charset=utf-8` 重新 fulfill，避免 Chromium 按 windows-1252 解码产生 mojibake；已声明 charset、非文档请求、非法 UTF-8 均原样放行。本地无 charset UTF-8 测试页标题与中文正文提取正确。
- **测试**：新增 `tests/test_w36_onedir_and_charset.py`（9 项：spec onedir/COLLECT、build 脚本资源暂存与冒烟路径、tauri.conf resources、Rust 资源解析、release 脚本 plist 迁移、charset 路由 4 种分支）；全量 pytest 1679 passed / 2 skipped。

## [0.9.13] - 2026-12-19
### 剩余边界项修复
- **`make_pptx` / `make_docx` 支持 `filename` 参数**：此前 Agent 传入 `filename` 会被忽略并落到标题默认文件名。现两个工具及文档生成函数均接受 `filename`（取 basename、剥离目录与路径穿越片段、自动补扩展名、保存到 generated 目录；工具 schema 与服务端 wrapper 同步传参并说明可用 `artifact_export` 移入工作区）。
- **托管科学环境安装端到端验证与健壮性修复**：
  - 实测发现原安装流程会先从默认 PyPI 执行 `pip install --upgrade pip`，在受限网络下可卡住约 5 分钟；且镜像源在本环境不可达时无快速失败。现移除 pip 升级步骤，先官方 PyPI（`--timeout 30 --retries 2 --disable-pip-version-check --no-input`）、失败再回退阿里云镜像。
  - 端到端实测通过：源码后端与安装版 0.9.13 后端分别调用 `POST /python/install-science` 均成功创建 `~/.entelechy/science-venv`（Python 3.13.9）并安装 numpy 2.5.5 / pandas 3.1.2 / scipy 1.18.1 / statsmodels 0.15.0 / scikit-learn 1.10.0 / matplotlib；`GET /python/status` 返回 `venv_ready:true`；终端 `PATH` 自动指向该 venv（`which python3` 命中托管解释器，6 个科学库导入实测 2890ms）；`code_execute` 同样优先使用托管环境。
  - 修复 w35 mock 测试隔离问题：此前未 monkeypatch `SCIENCE_VENV`，测试模拟安装时会误删真实 `~/.entelechy/science-venv`；现已将 `SCIENCE_VENV` 隔离到 `tmp_path` 并重新验证。
- **冷启动（保留测量基线，未做 onedir 架构改造）**：`--help` 解包约 1.7s、warm 5.9s / cold 8.1s、源码 0.5s；已确认桌面端会复用运行中的 daemon/LaunchAgent（仅首次开机/重启触发冷启动）；彻底消除需 Tauri 资源+启动器配合的 onedir 改造，风险与改动面较大，暂保留。另确认本轮科学依赖走托管 venv 而非打包进 sidecar，未增加解包体积。
- **测试**：`tests/test_w35_remaining_fixes.py` 扩充至 13 项（新增 filename 生效/路径穿越拦截/工具 schema 暴露、安装流程不再升级 pip 断言）；全量 pytest 1670 passed / 2 skipped。

## [0.9.12] - 2026-12-19
### 修复剩余实测项
- **code_execute 默认超时 10s→30s**：`ToolConfig.code_execute_timeout` 默认 30.0；`code_execute` 工具参数默认与工具 schema 默认同步为 30；`setup_wizard` 模板同步。数据科学脚本首次导入 statsmodels/sklearn 不再轻易触发 10s 假超时。
- **PPT 产物支持插图**：
  - `/artifacts/generate`（kind=pptx）新增 `layout: "image"`（或任意 slide 带 `image` 字段）：`image` 可为本地文件路径、`http(s)` URL、`data:image/...;base64,...` 或 `{path|url|data, caption}`；按图片比例自动适配 11.4×4.65 英寸区域并渲染 `caption`；图片缺失/读取失败自动回退为 bullets 并记录 warning。
  - `document_gen.make_pptx` 的 `image` 布局在原有远程 URL 基础上新增本地路径与 data URI 支持；工具描述同步说明。
- **科学计算 Python 环境托管（scipy/statsmodels/scikit-learn）**：新增 `entelechy/core/python_env.py`：
  - 探测优先级：显式 `ENTELECHY_PYTHON` → 托管 venv `~/.entelechy/science-venv` → 已有完整栈的 conda/miniconda/homebrew/system Python（子进程实测 `import numpy, pandas, scipy, statsmodels, sklearn, matplotlib`，带缓存）。
  - `code_execute._resolve_python_cmd()` 先调用科学环境探测，实机自动选中 `/opt/anaconda3/bin/python3`；实测 `code_execute` 一次跑通 numpy 2.3.5 / pandas / scipy 1.16.3 / statsmodels 0.15.0 / sklearn 1.7.2（2.08s）。
  - 新增 `GET /python/status`（只读状态）与 `POST /python/install-science`（仅本机 loopback；自动挑选 Python 3.9+ 创建/修复托管 venv 并安装 `numpy pandas scipy statsmodels scikit-learn matplotlib`，阿里云镜像优先、官方源回退）；`_terminal_env()` 在托管 venv 存在时将其 `bin` 前置到 `PATH` 并设置 `VIRTUAL_ENV`。
- **自然语言 → Agent 产物链路专项实测（通过）**：在源码后端以自然语言下达任务，Agent（修复后的 0.9.11 工具循环）17s 内完成 `file_read(results.json)` → `make_pptx`（含 image 布局本地图片）→ `artifact_export`，生成 `/Users/chaoge/entelechy-econ-2026/slides/agent_pptx_test.pptx`（4 页，其中散点图页含 1 个 PICTURE 形状），run `run_a740eab316d74c0c`。
- **测试**：新增 `tests/test_w35_remaining_fixes.py`（10 项：默认超时 30、artifact/document_gen 插图本地路径+data URI+坏图回退、科学环境探测覆盖优先级/托管 venv/终端 PATH/status 接口/安装成功与无解释器失败模拟）；全量 pytest 1667 passed / 2 skipped。
### 冷启动测量结论（未改架构）
- 实测安装版 `/Applications/Entelechy.app/Contents/MacOS/entelechy-backend`：`--help`（PyInstaller 单文件解包+引导）约 1.7s；完整启动 warm 约 5.9s / cold 约 8.1s；源码启动仅 0.5s。启动时 `create_app()` 加载约 824 个模块（含 `docx` 等）。彻底消除需将 sidecar 由 PyInstaller onefile 改为 onedir 并调整 Tauri 打包/启动逻辑，属结构性改造，本轮保留并记录基线（未向 sidecar 打包 scipy/sklearn 以避免进一步增大解包时间）。
- 版本同步点升至 0.9.12；通过 `scripts/release.sh --version 0.9.12` 完成测试、构建、冒烟与实机安装。

## [0.9.11] - 2026-12-19
### 修复：经济学研究生实测暴露的运行时缺陷
- **P0-1 工具循环空回答**：`AdapterModelGateway.complete` 不再用硬编码 `max_tokens=2048`/`temperature=0.7` 覆盖 `LLMConfig`（默认 4096）；思考型模型把预算耗在 reasoning 上导致 `finish_reason=length` 空内容时，自动以 2× 预算 + `reasoning_effort=low` 重试一次（`LLMAdapter.chat` 支持该覆盖），仍为空则抛出 `ModelCallError("模型返回空响应…")`；`NativeAgentRunner` 对「无工具调用且空答案」明确失败为 `empty_model_response`，不再标记 `succeeded`。
- **P0-2 浏览器引擎隔离与诚实探测**：新增独立进程 `entelechy/browser/worker.py`（Playwright sync API + stdin/stdout JSON-RPC），`BrowserEngine` 重写为 RPC 门面，使用 `~/.entelechy/browser-venv` 自身解释器启动 worker，不再向冻结侧 Python 注入异版本 site-packages（彻底避免 Py3.13 greenlet 在 Py3.12 下 ABI 不匹配）；`is_available()` 改为子进程实测 `import greenlet, playwright.async_api`（15s 缓存），损坏环境明确提示“运行环境损坏，请重新一键安装”；`install_browser()` 自动挑选可用 Python 3.9+ 重建损坏 venv 并用 venv 解释器安装 Playwright/Chromium；`worker.py` 纳入 PyInstaller sidecar 数据文件；`/browser/open`、`/browser/act` 异常返回 502 带错误类型与信息。
- **P0-3 文件系统 API 线程隔离**：`/fs/tree|read|write|mkdir|rename|delete|roots/authorize` 全部移入 `asyncio.to_thread` 并设 15s 超时（`_FS_IO_TIMEOUT`，可测试覆盖），macOS TCC 阻塞时返回 504「文件系统访问超时：…文件夹授权（TCC）…」，事件循环与 `/health` 保持响应。
- **P1-4/P1-11 终端执行**：`_terminal_env()` 额外剔除 `_PYI_*`、`ENTELECHY_*`、`MPLCONFIGDIR`、`PYTHONHOME/PATH/STARTUP`、`DYLD_*/LD_LIBRARY_PATH` 等宿主变量；超时后按进程组 `killpg(SIGKILL)` 并用 `_communicate_after_kill` 3s 宽限 + 关闭 transport，避免孙进程占住管道导致 75s 挂起；`browser/automation._run` 超时同样杀进程组。
- **P1-5 code_execute 解释器**：新增 `_resolve_python_cmd()`，冻结态不再使用 `sys.executable`（sidecar 二进制），优先 `ENTELECHY_PYTHON`、常见 anaconda/miniconda/homebrew/python3 路径并验证可运行；找不到时返回明确中文错误。
- **测试**：新增 `tests/test_w34_runtime_defect_fixes.py`（13 项：网关预算与空响应重试/抛错、Runner 空响应失败、浏览器缺失/损坏探测与 worker 隔离静态断言、sidecar spec 打包 worker、FS 超时不阻塞事件循环与 504、终端环境清理、超时快速返回、冻结态解释器解析、code_execute 基本执行）；全量 1657 passed / 2 skipped。
### 调整
- 版本同步点升至 0.9.11；通过 `scripts/release.sh --version 0.9.11` 完成测试、构建、冒烟与实机安装。

## [0.9.10] - 2026-12-19
### Phase 5E（完整交互式 PTY 终端）
- **后端 PTY 会话**：在授权工作区启动用户默认 shell（`-i`，POSIX `pty.openpty()`）；`POST /terminal/session` 回环专属、最多 2 个活跃会话（超出 429）、写入 `pty_open` 审计；`GET /terminal/session/{id}?after=N` 返回增量输出（256KB 缓冲 + offset/dropped 处理）；`POST /terminal/session/{id}/input`（单次 ≤4096 字符）写入 master fd；`DELETE /terminal/session/{id}` 杀掉进程组并等待退出；异步泵任务在 shell 退出后自动标记 `exited` 并写 `pty_close` 审计（含 bytes_in 与耗时）。
- **前端交互终端**：`api.ts` 新增 `createTerminalSession` / `sendTerminalInput` / `pollTerminalSession` / `closeTerminalSession`；`TerminalTab` 工具栏新增「交互终端」开关，打开后 250ms 轮询增量输出、回车发送 `\r`、显示运行中/已退出、关闭时删除会话；原受限命令执行保留；新增 `terminal.pty*` i18n 键并保持终端组件无硬编码中文；补充 `.wbt-pty` 样式。
- **测试**：新增 `tests/test_w33_pty_terminal.py`（5 项：创建/交互/关闭/审计、未知会话 404 与远程拒绝、Origin 防护与会话上限、API 接线、组件渲染）；`TerminalTab.test.tsx` 增加 PTY 流程测试；Vitest 9 文件 25 用例；视觉基线随 UI 刷新。全量 1644 passed / 2 skipped。
### 调整
- 版本同步点升至 0.9.10；通过 `scripts/release.sh --version 0.9.10` 完成测试、构建、冒烟与实机安装。

## [0.9.9] - 2026-12-19
### Phase 5E（i18n 迁移批次 + 视觉回归基线）
- **i18n 迁移**：`client/src/i18n/strings.ts` 新增 18 个 `terminal.*` 文案键（标题、空态、清空、运行/停止、已取消/超时/退出码、提示与 aria 标签等），`TerminalTab` 全部改用 `t()` / `tf()`，组件代码去除注释后已无硬编码中文；渲染输出仍为中文，现有组件测试断言不变。
- **视觉回归基线**：新增 `client/e2e/visual_baseline.py`（复用 `w09_ui_smoke.MockBackend` + Playwright）：`--update` 生成基线，默认与基线逐像素比较（阈值 1%，忽略 ≤12 的抗锯齿差异）；基线截图 `chat-light.png` / `workbench-dark.png` / `terminal-light.png` 存于 `client/e2e/visual-baseline/`；实跑 `VISUAL_BASELINE_PASS`（差异 0.0000）。
- **测试**：新增 `tests/test_w32_i18n_visual_baseline.py`（4 项：TerminalTab 无硬编码 CJK 且键齐全、strings 表键值、基线脚本有效、基线 PNG 存在且尺寸合理）；更新 `test_w26`/`test_w28` 静态断言；全量 1639 passed / 2 skipped；Vitest 24。
- **说明**：`07-themes.css` 的 CSS `!important` 本轮未收敛，先补齐视觉基线供后续安全改造（剩余 6 条 ESLint 警告中 5 条为 exhaustive-deps）。
### 调整
- 版本同步点升至 0.9.9；通过 `scripts/release.sh --version 0.9.9` 完成测试、构建、冒烟与实机安装。

## [0.9.8] - 2026-12-19
### Phase 5E（依赖锁文件 + App 工作台状态拆分）
- **依赖锁定**：新增 `requirements.lock`（159 个锁定包，覆盖 `pyproject.toml` 全部直接与传递依赖，无 editable/本地路径）与 `scripts/lock_deps.sh`（`--check` 校验锁文件时效）。`uv pip compile` 本机长时间解析失败，改用已验证虚拟环境 `pip freeze --exclude-editable` 生成快照；CI 仍按 `pyproject.toml` 做 Python 3.9–3.12 矩阵。
- **App 状态拆分**：新增 `client/src/hooks/useWorkbench.ts`，接管工作台页签（按会话持久化）、浏览器打开请求、引用到对话草稿与打开工作台副作用；`App.tsx` 删除内联状态/effect/回调（1324 → 1315 行），改为 `useWorkbench({ sessionId, onOpenChat, onOpenWorkbench })`。
- **前端测试**：新增 `useWorkbench.test.ts` 5 项（默认 monitor、非法值回退、按会话持久化、打开浏览器并展开抽屉、引用到对话）；Vitest 9 文件 24 用例。
- **测试**：新增 `tests/test_w31_lock_and_app_split.py`（6 项：锁文件直接依赖齐全/无本地路径/脚本可执行且 `--check` 通过、App 委托 hook、hook 职责、hook 测试存在）；全量 1635 passed / 2 skipped。
### 调整
- 版本同步点升至 0.9.8；通过 `scripts/release.sh --version 0.9.8` 完成测试、构建、冒烟与实机安装。

## [0.9.7] - 2026-12-19
### Phase 5D（浏览器策略单一事实来源：UI / API / Agent 工具闭环）
- **策略内核**：新增 `entelechy/security/browser_policy.py`——策略 JSON（`ENTELECHY_BROWSER_POLICY_PATH` 可覆盖，默认 `<config>/browser_policy.json`）字段规范化、`check_browser_url`（仅 http/https；阻止列表优先；允许列表非空时仅放行匹配域名，支持子域名并忽略 `www.` 前缀）与 `browser_permission_blocked`（`read_only` 拦截 click/fill/type/press/key/submit）。
- **API 强制**：新增 `GET /browser/policy`（返回策略 + `configured` 元信息）与 `POST /browser/policy`（校验保存，并加入本地专属变更前缀）；`/browser/open`、`/browser/tab(new)`、`/browser/proxy` 执行域名策略拦截（403）；`/browser/act` 在 `read_only` 权限下拦截交互操作（403）。
- **Agent 工具闭环**：`entelechy/tools/browser.py` 的 `browser_navigate`、`browser_extract` 兜底读取同一策略，`browser_click`/`browser_fill` 尊重只读权限；命中策略返回 `{success:false, blocked:true, error}`，Agent 不能再绕开工作台设置。
- **前端同步**：`api.ts` 新增 `getBrowserPolicy`/`saveBrowserPolicy`；`InspectorBrowser` 启动时从后端读取策略（首次无后端配置时用本地缓存初始化后端），设置变更 350ms 防抖写回后端，localStorage 仅作启动缓存。
- **测试**：新增 `tests/test_w30_browser_policy.py`（11 项：默认值/规范化、域名匹配、只读权限、API 往返与元信息、本地专属与 Origin 拦截、引擎端点策略、工具侧拦截、前端接线与单一事实来源断言）；全量 1629 passed / 2 skipped。
### 调整
- 版本同步点升至 0.9.7；通过 `scripts/release.sh --version 0.9.7` 完成测试、构建、冒烟与实机安装。

## [0.9.6] - 2026-12-19
### Phase 5C（质量门禁与潜在缺陷修复）
- **修复 ruff 阻断级 F821 未定义名称暴露的 5 个真实/潜在运行时缺陷**：
  - `api_server.py` 深度研究 SSE `/research/stream` 中 `session_mgr` 未定义，携带 `session_id` 时报告持久化因 `NameError` 被 `except` 静默吞掉；改为从 `_api_state` 读取并判空后写入会话。
  - `memory/session_manager.py` 摘要失败分支引用未定义的 `logger`（异常路径二次 `NameError`）；补充 `logging` 与模块 logger。
  - `models/media_gen.py` 多图幻灯片 `_slideshow_frames` 使用未导入的 `Image.blend`；方法内导入 `PIL.Image`。
  - `tools/__init__.py` 注册的 `browser_close` 工具调用未导入的 `browser_close`；补齐 `from entelechy.tools.browser import browser_close`。
  - `tools/web_enhanced.py` `web_extract_structured` 的 f-string 中 JS 对象花括号未转义会触发 `NameError`；转义为 `{{` / `}}`。
  - 类型注解清理：`subagent.py` / `api_server.py` 通过 `TYPE_CHECKING` 导入 `ReActAgent` / `RemoteGateway`。
- **前端测试补齐**：新增 `client/src/components/workbench/TerminalTab.test.tsx`（4 项 RTL 测试：空态、执行与输出/退出码、↑ 历史召回、运行中停止与「已取消」）与 `client/src/components/PanelShell.test.tsx`（头部插槽与正文）；Vitest 从 6 文件 14 用例增至 8 文件 19 用例。
- **ESLint 清理**：修复 prefer-const、未使用解构/状态 setter 别名与过期 eslint-disable 注释，警告 15 → 5（剩余为 `useEffect` 依赖提示，保留待后续专项处理）。
- **CI 门禁诚实化**：新增阻断级 `ruff check --select E9,F63,F7,F82 entelechy/ scripts/`（当前 0 错误）；原全量 ruff / format、mypy、safety、bandit 改为显式 advisory（`continue-on-error: true`），不再伪装为阻断步骤。
- **测试**：新增 `tests/test_w29_blocking_bugfixes.py`（7 项：web_extract 脚本构建、会话摘要异常路径、幻灯片混合帧、browser_close 工具解析、研究流报告持久化、CI 门禁断言、前端组件测试存在性）；全量 1618 passed / 2 skipped。
### 调整
- 版本同步点升至 0.9.6；通过 `scripts/release.sh --version 0.9.6` 完成测试、构建、冒烟与实机安装。

## [0.9.5] - 2026-12-19
### Phase 5A 续（本地 API 收口 / 终端策略·审计·取消 / Tauri 权限最小化）
- **本地 API 请求防护**：新增 `local_request_guard` 中间件——本机客户端的状态变更请求（POST/PUT/PATCH/DELETE）若携带不受信任的 `Origin` 返回 403 `untrusted origin`（仅允许 `tauri://localhost`、`http://tauri.localhost`、`https://tauri.localhost`、`localhost/127.0.0.1:1420|5173`）；非本地客户端访问仅限本机的高风险端点（`/fs/write|mkdir|rename|delete|roots/authorize`、`/terminal/*`、`/config/save`、`/workspace/trust`、`/permissions/*`、`/daemon/*`、`/browser/install`、`/voice/install`、`/skills/market/install|uninstall`、`/llm/proxy/activate|deactivate`）返回 403 `local request required`；GET 与远程 `X-Device-Token` 链路不受影响。
- **终端策略与审计**：`/terminal/exec` 复用 HardHarness 的 `DANGEROUS_COMMAND_PATTERNS` 与 `PRIVILEGE_ESCALATION_PATTERNS`，危险命令（`sudo`、`rm -rf /`、`mkfs`、`dd`、`curl|sh` 等）直接 403 并记录审计；并发上限 2（超出 429）；每次执行/拒绝写入轮转 JSONL 审计（默认 `~/.entelechy/terminal_audit.jsonl`，`ENTELECHY_TERMINAL_AUDIT_LOG` 可覆盖，2MB 轮转），新增本地只读 `GET /terminal/audit`。
- **终端取消**：新增 `POST /terminal/cancel/{exec_id}` 杀掉运行中命令的进程组；`/terminal/exec` 接收 `exec_id` 并在响应中返回 `cancelled`；前端 `TerminalTab` 生成 `exec_id`、运行中显示「停止」按钮、结果显示「已取消」，`api.ts` 增加 `terminalCancel`。
- **Tauri 权限最小化**：`client/src-tauri/capabilities/default.json` 移除 `shell:default` 与 `shell:allow-spawn`（前端不再能通过 IPC 任意 spawn `entelechy`/`python3`/sidecar）；Rust 侧 `app.shell().sidecar("entelechy-backend")` 与 `open_external_url` 不受影响。
- **测试**：新增 `tests/test_w28_phase5a_hardening.py`（9 项：Origin/本地判定矩阵、恶意 Origin 集成拦截、远程本地端点拒绝、危险命令策略+审计、执行审计与查询、运行中取消、前端接线、Tauri 最小权限），更新 `tests/test_w26_frontend_phase4.py` 断言。
### 调整
- 版本同步点升至 0.9.5；通过 `scripts/release.sh --version 0.9.5` 完成测试、构建、冒烟与实机安装。

## [0.9.4] - 2026-12-19
### Phase 5A（仓库清理与发布流程脚本化）
- **仓库治理**：扩展 `.gitignore`（运行期数据库、`.venv`、`uploads`、本地缓存、前端/桌面构建产物、VSIX、本地归档）；取消对 `entelechy.db` 与 `.DS_Store` 的 git 跟踪；根目录 62 项历史文档、一次性调试脚本、参赛/软著材料归档到 `archive/{docs,scripts,submission}/`（本地忽略），指南文档移至 `docs/guides/`，根目录仅保留核心文档与配置。
- **版本同步脚本**：新增 `scripts/bump_version.py`（`--current` / `--check` / `<new-version>` / `--dry-run`），集中维护 12 个版本同步点；对 `Cargo.lock` 仅替换 `entelechy-desktop` 包块、对 `package-lock.json` 仅替换头部与根包条目，避免误改同版本号第三方依赖。
- **发布流水线**：新增 `scripts/release.sh`（`--version` / `--skip-tests` / `--skip-smoke` / `--skip-install` / `--dry-run`），串联版本同步校验、CHANGELOG 门禁、后端 pytest、前端 typecheck/vitest/lint/build、冻结 sidecar、Tauri 应用、VS Code 扩展编译与 VSIX 打包、内置打包冒烟 `client/e2e/final_packaged_smoke.py`、安装到 `/Applications`、重载 LaunchAgents、安装 VSIX、启动并校验 `/health` 与版本号。
- **CI**：移除对不存在的 `requirements-dev.txt` 的引用，增加 `python scripts/bump_version.py --check` 版本一致性检查。
- **测试**：新增 `tests/test_w27_release_tooling.py`（仓库清理、脚本语法与流水线标记、版本同步/防误改/漂移检测共 10 项）。
### 调整
- 版本同步点升至 0.9.4；通过 `scripts/release.sh --version 0.9.4` 完成端到端构建、冒烟与实机安装。

## [0.9.3] - 2026-12-18
### 成果工作台 Phase 4（面板家族统一 / 终端接入 / 发布验收）
- **终端能力评估与接入**：后端新增 `POST /terminal/exec`——在已授权工作区内执行单条受限非交互命令：仅回环客户端可用、命令长度上限 2000 字符、输出各 64KB 截断、超时（默认 15s，最大 25s）强制终止进程组、环境变量剔除 `KEY/SECRET/TOKEN/PASSWORD` 等密钥类字段；返回 `exit_code/stdout/stderr/duration_ms/timed_out/truncated`。
- **终端页签（真实数据）**：新增 `workbench/TerminalTab.tsx`，接入 `api.terminalExec()`；支持命令输入与 Enter 执行、历史记录（↑/↓ 与 localStorage `entelechy_terminal_history_v1`）、快捷命令（`pwd`/`ls -la`/`git status --short`）、运行中状态、退出码/耗时/超时/截断提示、stderr 展示、清空输出；明确标注为受限命令执行而非完整 PTY。
- **设置与面板家族统一**：`PanelShell` 增加 `extra` 槽位；`FileBrowser`、`CodePanel`、`GatewayPanel` 统一改用 `PanelShell` 头部结构（与 `AutomationsPanel` 一致）；`SettingsPanel` 标题加入图标；`09-workbench.css` 新增 Phase 4 面板家族样式——统一面板头（高度/白底/蓝色图标/副标题）、设置页签蓝色下划线、白色卡片与表单控件、任务中心/能力中心/自进化面板同一头部节奏与蓝色选中态，双主题均生效且不新增 `!important`。
- **稳健性**：`SkillsPanel` 对能力目录与网关状态缺失字段做防御处理，避免异常响应触发错误边界。
- 新增 `tests/test_w26_frontend_phase4.py`（后端 `/terminal/exec` 行为与安全边界测试 + 前端静态断言）；运行时探针 `phase4_probe.py`（`PHASE4_PROBE_PASS`，含终端/设置/任务中心/代码/文件/能力中心浅色与暗色检查）。
- 说明：终端为受限非交互式命令执行（无 PTY/TUI 交互、无 stdin）；CSS `!important` 收敛、App store 完整拆分、macOS 签名公证仍保留为长期项。
### 调整
- 版本同步点升至 0.9.3；重建前端 dist、冻结 sidecar、`Entelechy.app` 与 `entelechy-vscode-0.9.3.vsix`，并安装到 `/Applications` 与 VS Code。

## [0.9.2] - 2026-12-18
### 成果工作台 Phase 3（真实产物 / 文件 / 变更与浏览器配置）
- **产物页签（真实数据）**：新增 `workbench/ArtifactsTab.tsx`，接入 `GET /artifacts` 列出产物卡片（标题、类型、版本、大小、时间、文件名），支持复用 `ArtifactPreview` 生成内联预览、引用到对话、复制路径、下载与错误重试。
- **文件夹页签（真实读写）**：新增 `workbench/FilesTab.tsx`，接入 `/fs/tree` 文件树、`/fs/read` 预览、`/fs/write` 保存；支持预览 / 编辑切换、选区捕获与「引用选中」、局部修改输入框（生成带修改要求的引用）、文件大小/截断提示及完整文件浏览入口。
- **变更页签（真实 diff + 内联评论）**：新增 `workbench/ChangesTab.tsx`，接入 `/code/sessions` 与 `/code/{id}/diff`，展示会话选择、文件增删统计、按文件切片的彩色 diff；支持选中片段添加行内审阅评论、删除评论，并将评论引用回对话输入框。
- **引用回对话**：`App.tsx` 新增 `quoteToChat` 与 `chatDraft`，通过 `draftRequest` 注入 `ChatPanel` 输入框；右侧产物/文件/变更点击引用后自动切回对话并追加引用文本。
- **每会话工作台状态**：`workbenchTab` 按会话持久化到 `entelechy_workbench_tab_v1:<sessionId>`，切换会话或刷新后恢复上次页签。
- **浏览器配置**：`InspectorBrowser` 新增设置面板——调用 `/browser/status` 展示引擎状态、`/browser/install` 一键安装 Chromium、默认主页、搜索引擎（Bing/百度/Google）、自动化权限策略、允许/阻止域名列表；阻止/白名单对工作台浏览器导航即时生效；配置持久化 `entelechy_browser_settings_v1`。
- 新增 `tests/test_w25_frontend_phase3.py`；运行时探针 `phase3_probe.py`（`PHASE3_PROBE_PASS`）。
- 说明：终端页签仍为框架空态（后端暂无 PTY/终端接口，留待 Phase 4）；浏览器自动化权限策略已持久化并展示，Agent 工具调用侧联动留待后续。
### 调整
- 版本同步点升至 0.9.2；重建前端 dist、冻结 sidecar、`Entelechy.app` 与 `entelechy-vscode-0.9.2.vsix`，并安装到 `/Applications` 与 VS Code。

## [0.9.1] - 2026-12-18
### 成果工作台 Phase 2（对话体验与任务控制台）
- **结构化消息流**：助手消息中的思考与工具调用包裹进 `.turn-steps` 步骤轨道（统一卡片边框、青绿工具图标与更紧凑间距）；审批卡调整视觉层级——主行动「允许一次」为蓝色主按钮、拒绝为次级按钮，并强化待审批/已批准/已拒绝状态色。
- **任务摘要与监控**：`ExecutionSummary` 增加待审批数量与产物列表（deliverables）；右侧「任务监控」顶部新增结构化 `monitor-summary`（当前任务状态/阶段、对话轮次、工具调用、待审批，以及 active run id），数据由 App 实时计算传入。
- **澄清卡（发送前确认）**：输入区新增「先澄清」按钮；点击后按任务类型生成 3 个推进选项的澄清卡（任务原文 + 选项 + 跳过确认直接执行），选择后以 `[澄清确认]` 前缀发送，不拦截普通发送流程。
- **任务控制台增强**：
  - 模式预设：标准 / 研究 / 代码 / 极简，切换时联动任务/聊天模式与权限模式并给出提示。
  - `/` 指令菜单：`/计划`、`/调研`、`/总结`、`/任务`、`/聊天`、`/技能`，支持方向键/Enter/Tab/Esc 与点击选择。
  - `@` 引用菜单：读取当前工作区文件树（`/fs/tree`，失败自动降级）+ 项目 + 已添加附件，键盘和鼠标选择后插入 `@引用`。
- **浏览器与工作台联动**：`BrowserToolCard` 增加「在工作台打开」按钮；点击后 App 切换到右侧「网页」页签、自动展开工作台并把目标 URL 作为新标签页交由 `InspectorBrowser` 打开。
- 新增 `tests/test_w24_frontend_phase2.py`；运行时探针 `phase2_probe.py`（`PHASE2_PROBE_PASS`）。
- 后续：Phase 3（产物/变更/终端真实数据、diff 内联评论、局部修改）、Phase 4（面板家族统一与发布验收）。
### 调整
- 版本同步点升至 0.9.1；重建前端 dist、冻结 sidecar、`Entelechy.app` 与 `entelechy-vscode-0.9.1.vsix`，并安装到 `/Applications` 与 VS Code。

## [0.9.0] - 2026-12-18
### 重大改版 · Phase 0 + Phase 1（成果工作台 / Result-First Workbench）
- **Phase 0 设计语言 v4（White & Blue / Cobalt Night）**：浅色纯白主画布 `#ffffff`、冷中性侧栏 `#f8f9fc`、信号蓝 `#2563eb`（暗色 `#7c9cff`）作为主行动/选中/焦点色，青绿只负责进度/成功/diff 新增；移除暗色/暖金界面强调与背景光晕。现有金色 Logo 仅作为品牌徽记保留在白色圆角托底中，不进入按钮/背景/选中态。
- **新增 `src/styles/09-workbench.css`**：以 `html[data-theme]` 作用域覆盖旧主题层，统一外壳、侧栏、空态、场景胶囊、输入控制台、右侧工作台、设置与暗色主题；无新增 `!important`。
- **Phase 1 外壳与侧栏**：侧栏 268px 纯白/冷灰导航，品牌区展示现有 Logo 徽记 + 版本徽标；蓝色主按钮「新工作任务」；导航补齐 技能 · 连接器 / 资料库 · 记忆 / 代码工作台 / 文件浏览 / 消息网关；项目分组与当前会话改为蓝色选中态。
- **首屏空态与任务控制台**：新文案「今天想推进哪件事？」；场景胶囊（全部/调研分析/写文档/代码开发/数据处理）筛选模板卡片；悬停/聚焦模板在输入框显示灰色示例预览；输入框改为白底悬浮工作卡 + 蓝色焦点环与蓝色发送按钮。
- **右侧成果工作台**：状态面板升级为 6 页签「任务监控 / 产物 / 网页 / 文件夹 / 变更 / 终端」，桌面宽屏（≥1180px）默认展开；产物、文件夹、变更、终端提供统一空态与入口（打开文件浏览 / 打开代码工作台）；任务监控保留原有运行配置、权限边界、运行观测、能力与费用面板。
- **浏览器壳（网页页签）**：`InspectorBrowser` 升级为多标签浏览器壳——标签页新建/关闭/切换、地址栏（支持网址与搜索词）、前进/后退（按标签页维护历史）、刷新、在系统浏览器打开（新增 Rust 命令 `open_external_url`）、快捷链接；标签页按会话持久化到 `entelechy_browser_tabs_v1:<sessionId>`，复用现有 Tauri 子 WebView 与 `/browser/*` 后端能力。
- 新增 `tests/test_w23_frontend_phase1.py`，更新 `test_w16` / `test_w18` token 与 CSS 模块断言；探针 `phase1_probe.py`（`PHASE1_PROBE_PASS`）。
- 后续：Phase 2（对话步骤折叠、澄清卡、`/` 与 `@`、模式预设）、Phase 3（产物/变更/终端真实数据与局部修改）、Phase 4（面板家族与发布验收）。
### 调整
- 版本同步点升至 0.9.0；重建前端 dist、冻结 sidecar、`Entelechy.app` 与 `entelechy-vscode-0.9.0.vsix`，并安装到 `/Applications` 与 VS Code。

## [0.8.8] - 2026-12-18
### 改进（P2 收尾与 P3 技术债）
- **P2-5 大面板拆分完成**：
  - `CodePanel.tsx` 662→302 行，抽出 `components/code/CodeDetailPane.tsx`（`DetailPane`、diff 解析/行渲染、状态映射）；主文件仅保留列表/创建/操作。
  - `GatewayPanel.tsx` 825→653 行，抽出 `components/gateway/{gatewayShared.tsx,GatewayInbox.tsx,GatewayQrCard.tsx,GatewayNav.tsx,GatewayLogs.tsx}`（类型/品牌图标/时间格式、收件箱、扫码绑定卡、渠道导航、通知记录）。
- **P2-4 i18n 扩展**：`src/i18n/strings.ts` 增至 55 个 key 并新增 `tf(key, vars)` 占位符插值；迁移 `TopBar`（连接状态/模型/项目/命令入口）、`CommandPalette`（标题/占位/列表/空态/底部提示）、`ErrorBoundary`（标题/说明/按钮）。仍余深度面板与工具卡片硬编码文案待后续迁移。
- **P3 技术债清单与进展**：在评估报告新增 P3 章节——P3-1 大面板拆分（本版完成）；P3-2 i18n 全量迁移（进行中，主壳与设置已完成）；P3-3 CSS `!important` 收敛（保留，132 行/152 处，需视觉回归基线护航）；P3-4 App 连接/会话/轮次完整 store 拆分（保留，主题/更新/流批已迁 hooks）；P3-5 macOS 签名公证与 Windows/Linux 打包（保留，需证书与构建环境）。
- 新增 `tests/test_w22_frontend_p2p3_split_i18n.py`；Vitest 新增 `tf` 用例（前端单测 14 项）；w16 ErrorBoundary 断言同步至 i18n。
### 调整
- 版本同步点升至 0.8.8（含 `client/package-lock.json`、VS Code 扩展 `entelechy-vscode-0.8.8.vsix`）；重建前端 dist、冻结 sidecar、`Entelechy.app`。

## [0.8.7] - 2026-12-18
### 改进（P2 体验打磨收尾）
- **设置信息密度（P2-5）**：`SettingsPanel` 增加“常用 / 服务与高级”分组标签（`role="tablist"/"tab"` + `aria-selected`），7 张卡片按组显示（常用：模型服务/外观/关于；服务与高级：Entelechy 托管/后台常驻/连接/快捷键）；隐藏组用 `hidden` 属性且焦点陷阱自动跳过；辅助说明字号提升到 12px / 1.6 行高。
- **共享面板组件（P2-5）**：新增 `PanelShell`（统一标题/副标题/badge/操作区）与 `PanelState`（loading/error/empty + 重试），`AutomationsPanel` 改用二者，错误态可一键重试。
- **i18n 基础表（P2-4 部分）**：新增 `src/i18n/strings.ts`（zhCN 字典 + 类型安全 `t(key)`），迁移 Rail 全部导航文案与 SettingsPanel 标题/分组/分区/主题文案；其余组件硬编码中文仍待后续迁移。
- 新增 `strings.test.ts`（前端单测 13 项）与 `tests/test_w21_frontend_p2_polish.py`；探针 `p2_settings_probe.py`（`P2_SETTINGS_PASS`）。
- P2 状态：P2-1 窄屏抽屉、P2-2 无障碍细节、P2-3 SSE 解析、P2-4 字体策略（+ i18n 基础表）、P2-5 设置分组/共享 PanelShell 均已落地；i18n 全量文案迁移与 CSS `!important` 收敛仍保留。
### 调整
- 版本同步点升至 0.8.7（含 `client/package-lock.json`、VS Code 扩展 `entelechy-vscode-0.8.7.vsix`）；重建前端 dist、冻结 sidecar、`Entelechy.app`。

## [0.8.6] - 2026-12-18
### 改进（架构收尾、CSS 去重、上下文日志与 CI/字体）
- **App 状态拆分（P1-1 继续）**：新增 `src/hooks/useTheme.ts`、`useUpdateCheck.ts`、`useStreamBatch.ts`，将主题持久化/切换、版本读取与更新检查、SSE 33ms 合批从 `App.tsx` 迁出；App 保留连接/会话/轮次等业务编排（整体 store 拆分仍待后续）。
- **CSS 旧 token 去重（P1-4 继续）**：删除 4 个被完全覆盖的旧 token 块与 170 条被同选择器后续声明覆盖的重复变量声明（`@media` 内布局覆盖保持不动）；构建后 67 个 token 在暗/亮主题下实测值与去重前完全一致（0 diff）。
- **静默 catch 清理（P1-6 继续）**：新增 `src/lib/log.ts` `logIgnored(scope, err)`，将 App/api/GatewayPanel 中 19 处仅含注释的静默 catch 改为带上下文 `console.debug`；新增 `log.test.ts`（前端单测共 12 项）。
- **CI 接入（P1-3 收尾）**：`.github/workflows/ci.yml` 的 client job 增加 `npm test` 与 `npm run lint` 步骤。
- **字体跨平台策略（P2-4 部分）**：`--font-sans` 增加 `Noto Sans CJK SC`/`Source Han Sans SC`，`--font-mono` 增加 `Noto Sans Mono CJK SC`，覆盖 Linux/Windows CJK 回退（不内置字体文件；文案 i18n 抽取仍未做）。
- 新增 `tests/test_w20_frontend_architecture_css.py`；w18 断言同步至 hooks 位置。
- 仍未做：App 其余编排状态（连接/会话/轮次）完整 store 拆分、CSS 历史 `!important`（132 行/152 处）收敛、文案 i18n、视觉密度面板重构、macOS 签名公证。
### 调整
- 版本同步点升至 0.8.6（含 `client/package-lock.json`、VS Code 扩展 `entelechy-vscode-0.8.6.vsix`）；重建前端 dist、冻结 sidecar、`Entelechy.app`。

## [0.8.5] - 2026-12-18
### 改进（P1 剩余项与 P2 体验项）
- **SSE 解析器（P2）**：新增 `src/lib/sse.ts` 的 `SseParser`，`/chat`、`/task/stream` 与 `/runs/{id}/events` 统一使用；支持 CRLF/跨 chunk 行拆分、多行 `data:`、`id:`、注释心跳与尾部帧 flush；新增 `sse.test.ts` 4 项（前端单测共 11 项）。
- **窄屏导航（P2）**：≤860px 时侧栏改为覆盖式抽屉 + `.sidebar-scrim`；窄屏首次默认收起，选择会话/项目后自动收起，修复“侧栏与 rail 同时消失”的导航缺失。
- **键盘可访问性**：侧栏项目/会话行改为真实 `button`（`.proj-caret`、`.proj__select`、`.session__open`，含 `aria-expanded`/`aria-label` 与 focus-within 显示删除按钮）；能力卡补齐 Enter/Space 激活；移除窗口栏无功能的禁用后退/前进按钮；Markdown 图片补齐 alt 兜底。
- **长会话性能**：消息列表启用 `content-visibility: auto` + `contain-intrinsic-size`（配合 memo / SSE 合批 / rAF 滚动），跳过离屏消息布局绘制，避免自研虚拟列表对变高卡片与流式滚动的回归风险。
- 新增 `tests/test_w19_frontend_p1_remainder.py` 静态回归；版本契约测试同步至 0.8.5。
- 仍未做（如实保留）：App 编排状态整体 hook/store 拆分、CSS 历史 `!important` 与旧 token 跨层合并、离线轮询静默 catch 的日志化、P2 视觉密度/i18n 与 macOS 签名。
### 调整
- 版本同步点升至 0.8.5（含 `client/package-lock.json`、VS Code 扩展 `entelechy-vscode-0.8.5.vsix`）；重建前端 dist、冻结 sidecar、`Entelechy.app`。

## [0.8.4] - 2026-12-18
### 改进（P1 前端可维护性、性能与工程化）
- **结构拆分（P1-1 部分）**：将 canonical 回放映射抽到 `src/lib/replay.ts`、`uuid` 抽到 `src/lib/id.ts`；8 个重面板（Settings/Automations/Skills/Code/Gateway/FileBrowser/Evolution/TaskCenter）改为 `React.lazy` + `Suspense`，主入口 chunk 从 231.6KB 降至 138.0KB（gzip 70.1→42.8KB）。
- **流式渲染性能（P1-2）**：SSE 事件按 33ms 合批（`enqueueStreamEvent`/`flushStreamEvents`，保证 done/abort 前先刷新队列）；`Message` 使用 `React.memo`；聊天区滚动监听改为 `requestAnimationFrame` 节流并清理。
- **前端测试与 lint 入仓（P1-3）**：引入 Vitest + jsdom + Testing Library，新增 `src/lib/replay.test.ts`、`src/components/ErrorBoundary.test.tsx`、`src/api.test.ts`（7 项通过）；新增 ESLint 9 flat config（`npm run lint`，0 errors / 15 warnings）；`w09_ui_smoke.py` 收编为 `client/e2e/w09_ui_smoke.py`（相对路径，`npm run e2e:smoke`）。
- **CSS 拆分（P1-4 部分）**：6939 行 `styles.css` 按层拆为 `src/styles/01-tokens.css` … `08-a11y.css`，`styles.css` 仅保留顺序 `@import` 桶；拆分前后构建产物 CSS 字节完全一致（sha1 `86eaf408…`），零样式回归；`!important`/旧 token 去重留待后续批次。
- **会话标题（P1-5）**：`ChatPanel`/顶栏显示当前会话标题（无会话回退“新工作任务”），并同步 `document.title`。
- **稳健细节（P1-6）**：`readStoredTheme` 校验 localStorage（异常回退 light）；版本号改由 Vite `define` 从 `package.json` 注入（`__APP_VERSION__`，`vite-env.d.ts` 声明），前端不再硬编码兜底版本；`checkUpdate` 增加 8s 超时、非 2xx 提示与防重入（SettingsPanel 显示“检查中…”）；语音转写 `AudioContext` 在 `finally` 中 `close()`。
- 新增 `tests/test_w18_frontend_p1_hardening.py` 静态回归（结构/版本注入/性能/小修复/CSS 拆分/工具链）。
### 调整
- 版本同步点升至 0.8.4（含 `client/package-lock.json`、VS Code 扩展 `entelechy-vscode-0.8.4.vsix`）；重建前端 dist、冻结 sidecar、`Entelechy.app`。

## [0.8.3] - 2026-12-18
### 修复（P0-1 历史会话 canonical 轨迹回放）
- 新增 `entelechy/core/session_replay.py`：从 canonical `agent_runs` / `run_messages` / `tool_invocations` / `approvals` / `run_events` 投影会话历史，输出 `task`、`answer`、`error`、`status`、`phase`、`phase_history`、`tools`（含参数、结果预览、错误、审批快照）、`approvals`（决策/作者/作用域/参数）；单条 run 解析失败不影响整个会话。
- 新增 `GET /sessions/{session_id}/runs` 端点（按创建时间升序返回，支持 `limit`）。
- 前端 `App.tsx`：`loadSession` 优先读取 canonical 投影并重建 `Turn[]`（用户任务、工具调用/结果/错误、每次审批卡片、阶段历史与执行摘要状态），无 canonical 记录时回退旧 `session_messages` 文本；canonical-only 会话不再先触发 404。
- `types.ts` / `api.ts`：新增 `SessionRunRecord` 等类型与 `getSessionRuns`。
- `ChatPanel.tsx`：支持回放一个 run 内的多次审批（`Turn.authorizations` 渲染多张 `AuthorizationCard`，保留原有单 `authorization` 兼容）。
- 新增 `tests/test_w17_session_run_replay.py`（3 项：工具/答案/阶段投影、挂起与拒绝审批回放、HTTP 端点）与 `tests/test_w16_frontend_hardening.py` 静态回归继续通过。
### 调整
- 版本同步点升至 0.8.3（含 VS Code 扩展 `entelechy-vscode-0.8.3.vsix`）；重建前端 dist、冻结 sidecar、`Entelechy.app`。

## [0.8.2] - 2026-12-18
### 修复（前端 P0 加固）
- **ErrorBoundary**：新增 `client/src/components/ErrorBoundary.tsx` 并在 `main.tsx` 顶层包裹 `App`，渲染异常时展示降级界面（重新加载 / 重试渲染）而非白屏；样式加入 `styles.css`。
- **请求超时与重试**：`client/src/api.ts` 新增 `ApiError` 与 `linkAbort`；`getJSON` 默认 15s 超时、网络错误/超时/429/5xx 最多重试 2 次（指数退避）；`postJSON` 30s 超时且不重试（避免副作用重放）；`streamRun` 增加 30s 建连超时并在结束时清理监听；错误消息统一为可读中文并带路径。
- **可访问性对比度**：修正两套主题最终生效的 `--text-3`/`--text-4` token（亮色 `#655e53`/`#6f675b`，暗色 `#b0b2b0`/`#a8aaa8`），在全部 surface 上 ≥ 4.5:1（实测亮色 4.55–6.19、暗色 5.17–7.27）。
- **键盘交互**：工具卡/文档卡/媒体卡/代码卡/浏览器卡头部、推理过程头、后台任务切换区改为原生 `<button>` 且带 `aria-expanded`；StatusPanel 标签改为 `role="tab"` + `aria-selected`；命令面板选项改为 `<button role="option" tabIndex={-1}>`；全局 `:focus-visible` 统一 2px 强调描边；全部 `src` 内 `<button>` 补齐 `type="button"`（162 处）；Toast 容器加 `role="status" aria-live="polite"`。
- **弹层焦点管理**：新增 `client/src/lib/focus.ts`（`useFocusTrap`：初始聚焦、Tab 循环、关闭归还焦点）；SettingsPanel、CommandPalette、ArtifactPreview、EvolutionPanel、AutomationsPanel 表单弹层补充 `role="dialog"`、`aria-modal="true"`、`aria-labelledby`/`aria-label` 与焦点陷阱。
- **CSP**：`client/src-tauri/tauri.conf.json` 增加 `app.security.csp`（`default-src 'self'`、`object-src 'none'`、`base-uri 'self'`；仅放行本机回环后端、`ipc:`/`http://ipc.localhost`、`https://api.github.com` 更新检查、`style-src 'unsafe-inline'` 以兼容 React 内联样式，图片/媒体允许本机与 https）。
- 新增 `tests/test_w16_frontend_hardening.py` 静态回归（CSP、ErrorBoundary、超时/重试、token 对比度、button type、dialog 语义、键盘卡片）。
### 调整
- 版本同步点升至 0.8.2（含 VS Code 扩展 `entelechy-vscode-0.8.2.vsix`）；重建前端 dist、冻结 sidecar、`Entelechy.app`。

## [0.8.1] - 2026-12-18
### 新增
- **产品能力 / 闭环缺口补齐（v2 计划第 13 节）**：
  - 模型可调用的版本化 Artifact 工具链：新增 `entelechy/tools/artifact_tools.py` 与 6 个工具 `artifact_list`、`artifact_generate`、`artifact_edit`、`artifact_verify`、`artifact_export`、`artifact_handoff`（handoff 需确认、export 限制在工作区内；`artifact_verify` 持久化验证结果并严格区分 `verified_success` 与 `user_accepted`）。
  - 旧 Office 生成工具（`make_pptx`/`make_docx`/`make_xlsx`/`make_html`）产物运行时自动 adopt 为 ArtifactStore 版本、执行独立验证器并附 `artifact_id`/`artifact_version`/`verified_success`/`verification`；`make_pptx`/`make_docx` 支持约束与引用/数字校验参数。
  - 工具 profile 元数据同步：内置工具数 92 → 98，core/office profile 均注入 artifact 工具（core 39 个，schema 约 5.9k tokens，预算 8k）。
  - 桌面暂停/恢复闭环：`POST /runs/{run_id}/resume` 在 canonical 状态恢复后真正调度同一 Run 续跑（同一 Run ID/事件序列）；前端 `api.pauseRun/resumeRun/cancelRun`，会话忙碌时提供暂停按钮、canonical paused 时提供恢复按钮并从最后 `seq` 续流。
  - 新增 `tests/test_w15_artifact_tools_closure.py`（6 项）与 `tests/test_w15_security_redteam.py`（模型服从提示注入的最坏路径：工具结果脱敏、SSRF 拦截、零外泄、全链路无密钥），扩展 `test_w03_tool_profiles_harness.py` 与 `test_w08_cancel_pause_recovery.py`。
  - 打包级验证：G03 暂停恢复 + G12 执行中 SIGKILL 恢复 2/2 通过；真实模型驱动 `artifact_generate → verify → edit → verify → export` 工具链通过（artifact v2 `verified_success=true`）；包内回归 G05/G10 2/2 通过。
### 调整
- 版本同步点统一升至 0.8.1（`entelechy/__init__.py`、`pyproject.toml`、`client/package.json`、`Cargo.toml`、`Cargo.lock`、`tauri.conf.json`、`App.tsx` 兜底版本、VS Code 扩展 `package.json`/`package-lock.json`/`README`/VSIX、版本断言测试）。
- 约定：**此后每次完善/升级均同步递增版本号**（含 CHANGELOG、测试断言与冻结 sidecar / `Entelechy.app` / VSIX 重建）。

## [0.8.0] - 2026-11-12
### 新增
- **常驻后端与持久任务队列（P0-3：关窗不断、重启可恢复、失败可重试）**：
  - 新增 `entelechy/tasks/store.py`：SQLite（WAL）任务队列，字段覆盖 `task_id/type/payload/status/attempts/max_attempts/checkpoint/result/error/priority/depends_on/progress/current_step/idempotency_key/run_after/started_at/finished_at/events/meta`；状态机 `queued → running → paused → succeeded/failed/cancelled`，支持幂等入队、重试、取消、统计与旧 `background_tasks.json` 一次性迁移。
  - `BackgroundTaskManager` 持久层从整文件 JSON 换成 SQLite，复用原有并发、重试、检查点、SSE 事件重放；启动时 `recover_running()` 把中断的 `running` 任务重新入队（重试次数耗尽则标记失败），`GET /tasks/queue/stats` 供任务中心与托盘读取。
  - 新增 `entelechy/daemon.py`：macOS LaunchAgent（`ai.entelechy.backend`）安装/卸载/状态，日志写入 `~/Library/Logs/Entelechy/`；`launchctl bootout/bootstrap/kickstart` 管理生命周期，按端口隔离的单实例锁避免窗口后端与常驻服务争抢 18755。
  - `backend_entry.py` 新增 `--daemon`：常驻模式不使用桌面 supervisor 的孤儿 watchdog，退出时释放实例锁；窗口侧启动前探测端口，已存活则不 spawn，daemon 已安装但进程不在时用 `launchctl kickstart` 拉起，退出只回收自己 spawn 的子进程。
  - 设置页新增「后台常驻」卡片（开启/关闭/刷新状态），托盘 tooltip 每 30 秒随队列统计更新（运行中/失败/空闲）。
  - 新增 `GET /daemon/status`、`POST /daemon/install`、`POST /daemon/uninstall`。
- 新增 `tests/test_task_queue.py`（9 项）：幂等入队、状态机与重试、中断恢复、统计、旧 JSON 迁移、SQLite 重启后状态与事件、LaunchAgent plist、状态契约、队列 API。
### 修复
- `TaskStore.upsert()` 忽略记录内的 `events`，导致后台任务事件历史写入空数组；改为未显式传入时读取 `record["events"]`。
- 旧 JSON 迁移使用非法的 `str(value, "")`，会抛 `TypeError`；改为 `str(raw.get("id", ""))`。
### 调整
- 版本同步五处升至 0.8.0，`Cargo.lock` 与 `CHANGELOG` 同步。

## [0.7.1] - 2026-11-12
### 新增
- **产物预览（P0-2：不下载也能判断能不能交）**：新增 `entelechy/artifacts/` 预览引擎与 `GET /artifacts/preview`。
  - Office：优先用 LibreOffice headless 将 PPTX/DOCX/XLSX（含旧版 PPT/DOC/XLS/ODF）转 PDF；未安装时退回 macOS Quick Look 首页缩略图 + 结构化内容（PPTX 每页标题/要点、DOCX 段落与表格、XLSX/CSV 前 60 行 × 20 列）。
  - 原生格式：PDF 首图 + 页数、HTML 内嵌交互、图片、CSV/TSV 表格直接渲染。
  - 缩略图与转换结果缓存在 `generated/thumbs/`，缓存键为 `sha256(文件名:mtime_ns:size)`，源文件变更自动失效；超过 50MB 仅提供下载。
  - 客户端 `ArtifactPreview` 弹层：PDF 翻页、HTML `sandbox="allow-scripts"` 隔离、表格/文本/幻灯片/图片渲染、30 秒超时、Esc 关闭、下载与重试；文档工具卡新增「预览」按钮。
  - HTML 产物响应增加 CSP：`sandbox allow-scripts` + `connect-src 'none'` + `nosniff`，应用内可交互但不能访问本地 API/文件系统。
- 新增 `tests/test_artifact_preview.py`（12 项）：HTML/图片/CSV、Office 回退、路径穿越、绝对路径、缺失文件、50MB 限制、预览接口与 HTML CSP。
### 调整
- 依赖新增 `PyMuPDF>=1.24.0`，sidecar 打包加入 `fitz`/`pymupdf` 隐藏导入；启动时后台预热 docx/pptx/openpyxl 解析库，首次预览冷启动从约 3 秒降到 0.3~0.4 秒。

## [0.7.0] - 2026-11-12
### 新增
- **Entelechy 托管模型（P0-1：无需自备 API Key）**：新增 `entelechy/proxy/` 托管网关与试用额度体系。
  - 客户端新增 `entelechy` Provider（模型 `entelechy-auto`）；设置页顶部增加「Entelechy 托管（试用）」卡片，一键启用/停用、显示剩余 token 与请求数、到期时间；选中该 Provider 也会自动触发启用。
  - 新增桌面端接口：`POST /llm/proxy/activate`、`GET /llm/proxy/quota`、`POST /llm/proxy/deactivate`；设备 ID 匿名生成并持久化，令牌写入系统密钥库，上游 Key 不下发客户端。
  - 代理服务：`POST /v1/devices/register`、`GET /v1/quota`、`POST /v1/chat/completions`（SSE/非流式）、`GET /v1/models`、`GET /health`；支持 `python -m entelechy.proxy` / `entelechy-proxy` 启动。
  - 额度：按设备记录 token 与请求数，默认 7 天 / 100 万 token / 20 次；HMAC 设备令牌带有效期；每 IP 登记限流、每设备 RPM 与并发上限；流式响应边转发边解析 `usage`。
  - 上游通过 `ENTELECHY_PROXY_UPSTREAM_BASE_URL` / `_API_KEY` / `_MODEL` 配置，客户端通过 `ENTELECHY_PROXY_URL` 指向部署地址。
- 新增 `tests/test_llm_proxy.py`（21 项）：令牌签发/篡改/过期、配额幂等/限额/过期、注册→查询→非流式/流式转发、401/429、桌面端一键启用与不可用降级。
### 修复
- `TaskCenterPanel` 的会话时间格式兼容 ISO 字符串，修复 `tsc` 类型报错（`SessionItem.preview` 增补可选字段）。
### 调整
- 版本同步五处升至 0.7.0；`get_config_dir()` 支持 `ENTELECHY_CONFIG_DIR`，与密钥存储口径一致，便于测试与多实例隔离。

## [0.6.2] - 2026-10-12
### 新增
- **PPT 引擎全面重写（解决"PPT 鸡肋"）**：从 4 种单调布局升级为 **13 种布局完整系统**——bullets（支持 `**加粗**` 行内强调与 `- ` 缩进子要点）、two-col（卡片式双栏容器）、table（斑马纹表格）、quote（引言卡）、kpi（大数字指标卡）、steps（编号步骤流程）、cards（图标能力卡）、compare（A/B 双列对比）、timeline（垂直时间线）、chart（matplotlib 图表嵌入：bar/line/pie/hbar，中文字体 PingFang 自动注册）、image（远程图片嵌入，按比例适配）、agenda（编号目录页）、section（深色章节过渡页）。
- 全局视觉规范：每页页码 + 品牌页脚、标题 kicker + 强调色刻度线、封面双风格（classic 左侧式 / center 居中式）、圆角卡片容器、深色主题变体；图表/图片按内容区比例适配防溢出。
- 工具 schema 与 ReAct 提示词同步：make_pptx 描述补全 13 布局字段与 style 参数；PPT 工作流提示新增"按内容选布局"（关键数字→kpi、流程→steps、能力→cards、对比→compare、历程→timeline、趋势→chart）。
### 调整
- 版本同步五处升至 0.6.2。


### 新增
- **上下文压缩层**（`tools/context_compress.py`，headroom 思路的零依赖实现）：工具输出/搜索富文本/代码日志进 LLM 前自动压缩——JSON 结构化精简（数组抽样、空字段剔除，实测 88% 压缩率）、重复文本去重、代码输出保留错误尾部并去重堆栈帧；`web_search` 富文本与 `run_python_analysis` stdout/stderr 已接入。
- **web_fetch 网页净化升级**：接入 trafilatura 2.3.1 提取 LLM-ready Markdown（标题层级/链接/表格保留，导航页脚剔除），失败自动回退原有 BeautifulSoup 启发式。
- **技能路由层**（superpowers 思路）：ReAct 系统提示按任务类型自动注入工作流——研究（多源交叉→结论）、PPT（规划→素材→成稿）、文档（提纲→成稿→校验）、表格（口径→数据→样式）、数据分析（理解→运行→解读）、网页（结构→内容→预览）、决策对比（标准→证据→推荐），覆盖 run/run_with_tools/run_stream 三条路径。
- **会话摘要闭环**（claude-mem 思路）：SessionManager 新增 summary 列与 `summarize_session()`，任务/聊天/深度研究结束时后台生成结构化摘要（用户目标/关键产出/待续事项），新会话经 `get_recent_context` 自动注入「上次会话摘要」。
### 修复
- **SchedulerV2 6 小时进化周期从未执行**：`add_interval` 的 handler 为 None 会在 `_execute_job` 抛 ValueError，且 `start()` 从未被调用——已绑定 `_run_evolution_cycle` 并在三个任务入口惰性启动调度循环，学习循环（反思/技能提取/anti-pattern 记录/周期优化）现已完整闭环。

## [0.6.0] - 2026-10-12
### 新增
- **办公能力全面升级（可使用级）**：
  - **PPT 制作**：6 套主题配色（blue/green/gold/purple/slate/red）、封面页（副标题/作者/日期）、4 种内容布局（要点/双栏/表格/引言）、左侧强调色条、页脚装饰带。
  - **文档交付**：Word 支持多级标题、项目符号列表、内置表格（Light Grid 样式）；Excel 表头蓝底白字加粗、自动列宽；HTML 默认专业主题（强调色、表格 hover、代码块、引用块）。
  - **数据分析**：`run_python_analysis` 支持 `input_data` 入参（CSV 文本或文件路径自动落盘为 `input_data.csv`），超时 60→120s，stdout 截断 3000→6000 字符。
  - **深度研究**：研究报告除 Markdown 外同步生成 Word (.docx) 版本，可直接下载使用。
  - **web search 增强**：支持 `queries` 多关键词并行搜索并去重合并（实测 3 个 query 返回 15 条覆盖官网/百科/招生/分数线等多来源结果）。
  - ReAct 提示词新增「搜索技巧」与 `deep_research` 工具指引。
### 调整
- 版本同步五处升至 0.6.0。


### 调整
- 桌面端构建收尾：五处版本号同步至 0.5.78，App 重新构建安装验证，入口与托盘图标正常。

## [0.5.77] - 2026-09-16
### 新增
- **任务中心重新设计**：
  - 上方新增「最近对话」列表（最近 5 条，可点击跳转恢复）。
  - 下方后台任务区重构：统计卡片 + 空状态引导（圆角大图标 + 三个场景卡片 + 底部提示条）。
### 修复
- CLI stream 超时重试修复：超时窗口延长至 120s，长任务流式输出不再被过早中断。

## [0.5.76] - 2026-09-16
### 调整
- 输入框高度增加至 88px，textarea 区域 48px，更舒展。
- 输入框宽度与预设卡片对齐。

## [0.5.75] - 2026-09-15
### 调整
- 输入框工具栏精简：移除「选择文件夹」按钮，项目按钮在新工作任务时显示「项目」、打开具体任务后显示项目名。
- 聊天头像替换为高清金色螺旋图标。
- 版本同步五处升至 0.5.75。

## [0.5.74] - 2026-09-15
### 新增
- **输入框底部工具栏全面对标豆包工作**：
  - 新增「本地电脑」按钮：点击选择本地文件夹作为工作目录（蓝色高亮状态表示已挂载）。
  - 新增「项目」下拉选择：可切换已有项目，也可快速选择本地文件夹新建。
  - 新增「权限模式」下拉选择：始终询问（suggest）、按需确认（auto_edit）、全部同意（full_auto）三档切换。
  - 新增「技能」下拉选择：快速浏览已安装技能，点击即注入使用指令；可跳转能力中心管理。
  - 新增「更多」菜单：模式切换、能力中心入口收拢至此。
  - 语音输入按钮移至输入框右侧（与豆包工作一致），占位文字改为「发消息或创建任务... / 使用技能 @ 添加资料」。
- 版本同步五处升至 0.5.74。

## [0.5.73] - 2026-09-14
### 调整
- **主界面预设卡片二次改版（消除"空洞/不协调"）**：
  - 每个卡片新增第三行"示例"（`例如：…`），描述改为更落地的"动词+对象+产出"句式，卡片信息量饱满。
  - 图标块升级为品牌金色渐变底（呼应顶部 Logo）+ 深金图标 21px，圆角 14px、带内描边与投影；卡片内边距 18×20、min-height 100px、标题 14px。
  - hero 上下留白压缩（padding 46→30、标题 margin 28→20、卡片区 margin-top 30→20），消除中段空洞感。
- **输入区加宽**：侧栏 280→224px（各断点同步收窄），内容区整体 +56px；composer/消息区横向 padding 28→20px；输入框最大宽度 880→960px（大窗口更宽）。
- 版本同步六处升至 0.5.73。

## [0.5.72] - 2026-09-14
### 调整
- **主界面预设任务卡片改版**：
  - 四个预设任务替换为更贴近高频使用的场景：「梳理当前项目」「修复这个 Bug」「整理会议记录」「分析这份数据」，prompt 同步重写。
  - 卡片视觉协调：图标容器 32→40px（渐变底 + 细边框 + 1.8 描边图标 18px）、图标与文字垂直居中、标题 13.5px/描述 12px、卡片内边距与圆角统一。
- **输入区扩容**：textarea 最小高度 28→46px（约 2 行）、自动增长上限 200→240px；输入框最大宽度 820→880px，整体 min-height 58→66px。
- 版本同步六处升至 0.5.72。

## [0.5.71] - 2026-09-13
### 调整
- **菜单栏托盘图标放大**：螺旋形状包围盒从画布 74% 放大至 86% 居中（视觉直径 +约 16%，叶片更饱满），重新生成 `tray-icon-32.png` / `tray-icon-16.png`。
- 版本同步六处升至 0.5.71。

## [0.5.70] - 2026-09-13
### 修复
- **macOS 菜单栏仍双图标（一个彩色一个透明）的真正根因**：`tauri.conf.json` 残留 Tauri v1 风格声明式 `trayIcon` 配置（`iconPath: icons/icon.png` 彩色 Logo），Tauri v2 框架启动时据此自动创建一个彩色托盘图标；同时 lib.rs 手动 `TrayIconBuilder` 又创建第二个（0.5.69 起为单色模板图标）→ 双图标。**删除声明式 `trayIcon` 配置段，仅保留手动 builder**（含菜单、模板图标、icon_as_template）。
- 版本同步六处升至 0.5.70。

## [0.5.69] - 2026-09-12
### 修复
- **macOS 客户端菜单栏双图标 + 图标模糊**：
  - 双图标根因：App 无单实例锁，重复打开（Dock 点击 / `open` / Finder 双击）会启动第二个实例，各注册一个托盘图标。新增 `tauri-plugin-single-instance`，第二个实例启动时聚焦已有主窗口并退出自身。
  - 图标模糊根因：托盘直接使用 App 彩色 Logo（白底金色螺旋），缩到 16pt 后显示为模糊色块。新增专用单色模板托盘图标（`icons/tray-icon-32.png` / `tray-icon-16.png`，黑色+alpha 透明背景，从 Logo 形状自动生成），并开启 `icon_as_template(true)`，由 macOS 自动反色适配深浅色菜单栏。
- 版本同步六处升至 0.5.69。

## [0.5.68] - 2026-09-12
### 新增
- **computer use / GUI 直操（对标 Codex computer use + Appshots）**：
  - 新增 8 个内置工具（category=`computer_use`）：`screen_capture`（全屏/区域截图，返回 PNG 路径，配合视觉模型理解屏幕）、`mouse_move`、`mouse_click`（左/右键、单击/双击）、`mouse_scroll`、`keyboard_type`（Unicode 文本输入）、`keyboard_hotkey`（cmd+shift+p 等组合键）、`app_activate`（激活前台应用）、`computer_use_status`（平台 + 屏幕录制/辅助功能权限检测）。
  - 实现零新增依赖：截屏走系统 `screencapture`（Screen Recording 权限）；鼠标/键盘通过 ctypes 直调 CoreGraphics `CGEventPost`（HID event tap，与 Codex/AppleScript 同源的系统级事件注入，Accessibility 权限）；权限检测用 `CGPreflightScreenCaptureAccess` / `CGPreflightPostEventAccess`。
  - 安全设计：所有输入类工具默认 `requires_confirm=True`（GUI 操作需用户确认）；权限不足返回明确引导（系统设置 → 隐私与安全性）；非 macOS 平台返回明确错误（Windows/Linux 留待后续）。
  - 本机实测：权限全绿；真实截图 3840×2160 成功；`CGEventPost` 事件注入链路验证通过（原地移动，无打扰）。
  - 新增 `tests/test_computer_use.py`（15 个用例：注册/确认位/schema/平台守卫/权限检测/hotkey 解析/错误路径），全部通过。
  - 版本同步：六处（`entelechy/__init__.py`、`client/package.json`、`client/src-tauri/tauri.conf.json`、`client/src-tauri/Cargo.toml`、`pyproject.toml`、VS Code 扩展 `package.json`）升至 0.5.68。

## [0.5.67] - 2026-09-11
### 新增
- **Windows 桌面端（#7，对标 Codex/Claude Code 的多平台可达性）**：
  - `tauri.conf.json` bundle targets 从仅 `app`（macOS-only）扩展为 `["app", "nsis", "msi"]`：Windows 上 `npm run tauri build` / CI `windows-latest` 默认产出 NSIS 安装器（`*-setup.exe`）与 MSI 安装包，与发布说明中的下载产物一致；macOS/Linux 上不适用目标自动跳过，既有 .app 产物不受影响。
  - `build_backend.sh` 补 Windows target triple 推断（Git Bash / MSYS2 / Cygwin → `x86_64-pc-windows-msvc`），并自动补 `.exe` 后缀——Windows 上无需 rustc 也能正确命名 sidecar。
  - 新增 `client/packaging/package_windows.sh`：Windows 一键打包脚本（环境自检 → 冻结 sidecar（含版本一致性门禁）→ `npm run tauri build` → 收集产物到 `client/dist-windows/`）。
  - 说明：Windows 构建依赖 MSVC Build Tools + rustup msvc toolchain + WebView2（Win11 已内置），详见 `client/BUILD_AND_DISTRIBUTE.md`。
  - 版本同步：五处（`entelechy/__init__.py`、`client/package.json`、`client/src-tauri/tauri.conf.json`、`client/src-tauri/Cargo.toml`、`pyproject.toml`）+ VS Code 扩展 `package.json` 均升至 0.5.67。

## [0.5.65] - 2026-09-10
### 新增
- **行业基准评测 harness（benchmarks/industry/）**：SWE-bench Verified 子集 / GAIA 子集 / τ-bench / Terminal-Bench 四套可复现评测。
  - `bench_data.py`：SWE-bench Verified 确定性子集下载（HF 镜像兜底）+ GAIA（HF_TOKEN 门禁）+ 完全离线的 demo 套件。
  - `run_swe.py`：每实例 clone@base_commit + 独立 venv + 测试门禁（F2P 全过 + P2P 抽样无回归）→ resolved 判定 + JSONL/Markdown 报告。
  - `run_gaia.py`：归一化精确匹配（含数字前缀容差）；`run_tau.py`：观测→JSON 工具调用→env 步进回路（含 --mock 离线验证）；`run_terminal_bench.py`：Docker 门禁。
  - 首轮实测（agnes-3.0-flash）：SWE demo 2/2 resolved、GAIA demo 3/3 matched、τ-bench demo 循环 done；真实子集受本机网络（github 被拦）/Docker 缺失/agnes 429 限制，README 有完整说明。
  - 评测按既有基准协议关闭产品侧注入防护与工具确认闸门（测量模型真实行为，仅作用于一次性 checkout）。
- **多模型路由（ModelRouter）正式启用接线**：`ModelRoutingConfig` 支持配置多个 Provider Profile + 任务类型路由表 + 熔断回退；主 ReAct 循环按任务类型（reasoning/code/chat）选模型，任一路由失败自动降级回主 LLM，不会让 agent 离线。
  - 默认关闭（行为与之前完全一致）；通过 `config.json` 的 `routing` 段或环境变量 `ENTELECHY_ROUTER_ENABLED=1` + `ENTELECHY_ROUTER_PROFILES`(JSON) + `ENTELECHY_ROUTING`(JSON) 启用。
  - 新增 `GET /config/router` 状态端点；profile 的 API Key 依旧走钥匙串/环境变量，不落盘。
### 测试
- 新增 `tests/test_model_routing.py`（10 个用例：配置解析、任务类型选择、廉价优先、熔断回退、agent 接线与降级）。

## [0.5.66] - 2026-09-11
### 新增
- **网关 LaunchAgent 常驻加固（#4）**：
  - LaunchAgent plist 不再内嵌任何密钥（此前明文存有 API Key / 飞书 App Secret，644 权限本机可读）：`service install` 自动把旧 plist 中的已知密钥迁移进 macOS 钥匙串（不覆盖已存在的条目），旧 plist 备份为 `*.legacy-<时间戳>.bak`；密钥解析走 config → 环境变量 → 钥匙串三级 fallback。
  - `init_gateways` 各平台（feishu/wecom/wechat_ilink/telegram）secret 增加钥匙串兜底，launchd/systemd 纯净环境下网关凭据可正常解析。
  - LaunchAgent 改用 `plistlib` 生成（自动转义）；Program 优先指向项目 `.venv/bin/entelechy`（不再回退到可能缺失能力包的 `/opt/anaconda3`）；新增 `ThrottleInterval=10`（崩溃循环保护）与 `ProcessType=Background`。
  - `service` 子命令新增 `restart` action（launchctl unload+load / systemctl restart）。
  - `pyproject.toml` 新增 `feishu` 可选依赖组（`lark-oapi>=1.4.0`，飞书 WS 长连接网关所需）。
  - 本机实测：迁移 1 个密钥、干净 plist 生效、daemon 以项目 venv 常驻、feishu/wechat(iLink)/cli 三网关全部 listening、`service status/restart` 正常。
- **长时程任务工程化（#5，对标 Codex / Claude Code 长任务能力）**：
  - 新增 `long_running` 配置开关（默认关闭，行为与之前完全一致）；开启后：
    - 迭代上限从 15 放宽到 `long_task_max_iterations`（默认 60），不再硬砍长任务；
    - `planner_auto_threshold`（默认 6）：超过该轮数未完成自动生成执行计划并注入上下文（Claude Code plan mode 的自动化版本），trace 记录 `auto_plan` 事件；
    - `heartbeat_every`（默认 5）：每 N 轮输出进度心跳日志（轮数/工具调用数/连续失败数），长任务可观测；
    - `failure_budget`（默认 3）：连续工具失败达到次数立即止损终止并说明原因，防止空转烧 token。
  - ReAct 文本循环与原生 Function-Calling 循环（`run_with_tools`）同步生效。
- **VS Code 扩展（#6，对标 Codex / Claude Code 的 IDE 集成入口）**：
  - 新增 `client/extensions/vscode-entelechy/`：聊天面板（`POST /task/stream` SSE 流式渲染、可中止、多轮同 session）、选中代码派任务（修复/解释/写测试/自定义，自动附带文件路径与工作区根）、状态栏连接指示、服务器状态检查。
  - 后端配套：`TaskRequest` 新增 `auto_confirm`（IDE 无确认 UI，显式声明后切 FULL_AUTO + 清工具确认位，仅回环客户端语义）；新增 `folder` → 每 session `session_workspace` 文件工具 jail（对标 Codex `--folder`，不污染共享 config）；agent 新增 `_exec_context` 统一注入。
  - 本机端到端实测：SSE 协议（phase/answer/error/done）、`auto_confirm` 下写文件任务成功、`folder` jail 生效；扩展 `tsc` 编译通过。
### 测试
- 新增 `tests/test_long_task.py`（9 个用例：配置默认值与开关、上限放宽、失败预算提前终止、成功重置失败计数、function-calling 预算止损、自动规划注入与关闭）。
- 新增 `tests/test_vscode_integration.py`（4 个用例：TaskRequest.auto_confirm 字段与默认值、_enable_auto_confirm 切 FULL_AUTO + 清确认位、folder→session_workspace 语义）。
- gateway 相关测试 493 passed；agent 相关全量回归 143 passed（含新增 9 例），无回归。

### 新增
- **编码执行沙箱加固（P0 安全修复）**：
  - `code_execute` 默认走 `core/sandbox.py` 的真实沙箱：Docker 可用时用容器隔离（只读根文件系统 + `--network=none` + 内存/CPU/pid 限制），不可用时回退受限子进程（使用项目 venv Python，保留 numpy/pandas 等数据依赖）。
  - AST 门禁收紧：从安全导入表移除 `subprocess/shutil/glob`；新增危险属性调用拦截（`os.system/os.popen/os.spawn*/os.exec*`、`pathlib.unlink/write_text` 等）、`from os import system` 别名导入拦截、`getattr(os,'system')` 动态逃逸拦截。
  - 执行结果新增 `sandbox_level` / `timed_out` / `execution_time` 字段；可用 `ENTELECHY_SANDBOX_LEVEL`（none 关闭隔离）、`ENTELECHY_SANDBOX_NETWORK`（allow_all 放开网络）、`ENTELECHY_SANDBOX_IMAGE`（换数据科学镜像）调整。
- **shell_execute 危险命令拦截补充**：新增 `rm -r /`、`rm -rf /Users`、`sudo rm -rf`、`base64 -d |` / `base64 --decode |`（解码管道逃逸）、`diskutil erase` 等模式。
### 修复
- 移除 `core/sandbox.py` 中从未生效的 `safety_prefix` 死代码（原设计意图是软限制，实际从未拼入执行命令）。
- `Sandbox.execute_python` 支持 `python_cmd` 参数（子进程回退模式可用项目解释器，保持数据科学包可用），Docker 模式仍用镜像内 python。
### 测试
- 新增 `tests/test_sandbox_hardening.py`（9 个用例：os.system/subprocess/shutil/getattr 逃逸拦截、只读 os 用法放行、沙箱等级上报、超时上报）。
### 修复
- 移除 `core/sandbox.py` 中从未生效的 `safety_prefix` 死代码（原设计意图是软限制，实际从未拼入执行命令）。
- 注：`tests/test_code_agent_reliability.py` 中 2 个 git worktree/PR 用例在本机环境既有失败（与本次改动无关，待环境修复）。

## [0.5.64] - 2026-09-09
### 修复
- 修复主界面快捷卡片图标与标题错位：`.prompt` 容器误设 `align-items: flex-end`，图标 `align-self: flex-start` 而文字 `align-self: flex-end`，导致图标沉顶、文字沉底。统一改为顶部对齐。
- 修复桌面端发送任务时报 `[Errno 2] No such file or directory`：已安装的 0.5.62 sidecar（33MB）缺少完整能力包，重新以当前源码构建 sidecar（47MB）并替换后恢复正常。
- `run_stream` 异常路径补充 `logger.exception` 完整堆栈日志，便于后续定位 sidecar 运行时错误。

## [0.5.63] - 2026-09-08
### 新增
- LLM 适配层支持推理模型（reasoning model）：`LLMConfig` 新增 `reasoning_effort` 字段，`chat()` payload 按需注入；`judge()` 与技能提取器的 `max_tokens` 改为读取配置，避免 thinking token 吃满预算导致 `content` 为空。
- `benchmarks/run_self_evolution_bench.py` 新增 `--base-url`/`--api-key`/`--reasoning-effort`/`--max-tokens`，支持接入官方 DeepSeek v4（flash/pro）等外部推理模型做 self-evolution 门控实验。
- 自进化实验基准新增测量卫生控制：中性 persona、禁用系统注入守卫（守卫作为独立消融单独测量）、每个 run case 使用隔离的记忆数据库（唯一跨任务载体为技能目录）、`read_file`/`file_read` 工具名归一化判定。
### 修复
- 修复技能提取器在无 `cfg` 属性的 LLM 适配器（如测试桩）下抛 `AttributeError` 的问题。
- 修复 bench 中 `staged` 局部变量遮蔽外层列表导致的 `AttributeError`。

## [0.5.62] - 2026-09-08
### 修复
- 修复浅色主题活动项目图标错误继承深色背景，避免文件夹图标显示为黑色方块。
- 统一项目列表与项目选择器的线性文件夹图标。

## [0.5.61] - 2026-09-08
### 改进
- 重写首页任务入口文案，围绕 Entelechy“让潜能走向实现”的品牌主张组织表达。
- 将快捷卡片更新为项目理解、功能落地、资料研究和工作自动化四个常用场景，并为每张卡片补充可直接执行的任务指令。
- 延长 clean sidecar 首次启动的 smoke 检查窗口，适配完整能力包的冷启动时间。

## [0.5.60] - 2026-09-08
### 修复
- 微信多轮对话：身份守卫只检查当前消息，避免历史中的“你是谁”导致后续所有消息都返回自我介绍。
- 微信网关：移除重复拼接的当前消息，避免上下文重复和意图误判。

## [0.5.59] - 2026-09-07
### 改进
- 重绘侧栏导航图标，统一为更轻的线性图标语言，降低视觉噪声。
- 对话框“当前项目”和“能力”改为真实可点击按钮：分别打开项目文件浏览与能力中心。
- 优化上下文按钮的焦点、悬停和按下反馈，避免出现摆设式控件。

## [0.5.58] - 2026-09-07
### 改进
- 重绘项目选择器图标，改用轻量文件夹轮廓与独立光学容器，消除实心方块观感。
- 底部主题与设置入口改用动态日/月图标和调节滑杆图标，统一线宽、尺寸与悬停反馈。

## [0.5.57] - 2026-09-07
### 修复
- 首页中心 Logo 改用透明金色标识，移除白色方形底图，恢复毛玻璃卡片的层次与质感。
- 统一浅色与深色主题的 Logo 尺寸、阴影和高光，避免图片溢出容器造成的草率裁切。

## [0.5.56] - 2026-09-07
### 改进
- 中心品牌 Logo 增加跨浅色/深色主题的毛玻璃材质、细描边与柔和高光，保持原有尺寸和布局。

## [0.5.55] - 2026-09-07
### 改进
- 重构任务执行进度区域，移除突兀的浮动卡片边框与阴影，改为与消息流对齐的轻量状态条。

## [0.5.54] - 2026-09-06
### 改进
- 移除首页冗余的“可恢复任务”区域，保持新任务界面聚焦。
- 新增“记忆中心”左侧一级导航入口，直接访问长期记忆检索与管理功能。

## [0.5.53] - 2026-09-06
### 修复
- **根因修复**：桌面端 `.app` 内打包的后端 sidecar 仍是 0.5.35 旧代码，导致 0.5.47~0.5.52 的 gzip 相关修复从未真正生效，`/task/stream` 持续向界面透传 `Error -3 while decompressing data: incorrect header check`。已清理缓存重建 sidecar，并新增运行时版本校验（`/version`）确保源码与二进制一致。
- 错误消毒逻辑收敛为单一函数 `friendly_gateway_error()`。此前同类判断散落 4 处且覆盖不全，是原始 zlib 文案仍能泄漏到界面的直接原因。
- `/chat` 非流式路径此前完全没有异常保护，上游失败会直接返回 500 Internal Server Error；现返回可读文案并记录日志。
- 新增全局异常处理器，兜底屏蔽非流式路由的底层异常细节（仅暴露异常类型名）。
- SSE 读取改为累积至 2 字节后再判定 gzip 魔数，修复首个分片过短时把真实 gzip 流误判为明文的问题。

## [0.5.52] - 2026-09-06
### 修复
- LLM SSE 客户端改用原始字节读取并识别 gzip 魔数，兼容“普通响应却错误标记 gzip”的网关，避免 zlib 解压失败。

## [0.5.51] - 2026-09-06
### 修复
- 流式 API 外层统一拦截错误 gzip/zlib 响应，避免 `/task/stream` 与 `/chat` 透传 `Error -3 while decompressing data`。

## [0.5.50] - 2026-09-06
### 修复
- 权限批准的“允许一次”现在真正消费为一次性规则，不会意外永久放行。

## [0.5.49] - 2026-09-05
### 新增
- 对话实时授权卡片：接入权限批准 API，支持允许一次与允许本项目。
- 代码 Diff：支持逐文件接受、拒绝与局部撤销，并提供最终交付确认和路径复制。
- 记忆中心：增加项目/标签筛选与可切换语义检索。

## [0.5.48] - 2026-09-05
### 修复
- 网络工具：搜索、网页抓取、浏览器回退与 RAG 请求统一禁用错误 gzip 协商，修复任务中触发 `incorrect header check` 的链路。

## [0.5.47] - 2026-09-05
### 修复
- LLM 流式请求：对每个 SSE 请求显式禁用 gzip 协商，降低网关错误 `incorrect header check` 的触发概率。
- 任务错误：压缩响应异常改为可读的模型网关提示，避免直接显示底层 zlib 错误。

## [0.5.46] - 2026-09-05
### 新增
- 记忆中心：支持经验编辑、归档和永久删除，归档内容默认从检索结果隐藏。
- 权限系统：新增显式工具批准 API，支持按当前会话或运行时 Agent 应用批准规则。

## [0.5.45] - 2026-09-05
### 新增
- 记忆中心：新增持久化经验检索 API 与自进化观测台“记忆”页，支持 FTS5 搜索、成功/失败经验展示和相关度。
- 授权可观测性：工具权限未确认时在任务验证阶段明确标记“等待用户授权”。

## [0.5.44] - 2026-09-04
### 新增
- 后台 Agent 控制台：同步展示任务生命周期阶段、阶段进度和当前步骤，详情时间线支持理解/计划/授权/执行/验证/交付事件。

## [0.5.43] - 2026-09-04
### 修复
- LLM 流式请求：禁用不稳定网关的 gzip 协商，修复 `Error -3 while decompressing data: incorrect header check` 导致新建工作任务失败。

## [0.5.42] - 2026-09-04
### 新增
- 任务流：新增理解、计划、授权、执行、验证、交付和完成阶段事件协议。
- 客户端：执行摘要改用真实阶段事件，展示授权与验证状态，降低对工具调用数量的推测依赖。

## [0.5.41] - 2026-09-04
### 修复
- 任务流：新建流式任务时保存项目和文件夹上下文，刷新或恢复会话后不再丢失项目归属。

## [0.5.40] - 2026-09-04
### 新增
- 工具目录：统计并展示内置、MCP、子代理和进化技能等工具来源，修正“44 个工具”的过期口径。
### 修复
- 工具注册表：支持动态工具安全注销，避免 MCP 重连后残留失效工具。

## [0.5.39] - 2026-09-03
### 修复
- 客户端：深色主题按 Codex 的冷石墨体系重构侧栏、主画布、输入框、卡片与选中状态，移除金色渐变和多余光效。

## [0.5.38] - 2026-09-03
### 修复
- 客户端：启动时从 Tauri 原生包读取版本号，避免桌面界面与发布包版本漂移。

## [0.5.37] - 2026-09-03
### 修复
- 客户端：统一侧栏与顶部显示的版本号来源，修复侧栏滞留旧版本的问题。
- 客户端：移除浅色主题残留的米色/渐变氛围，收敛深色环境光并优化窗口拖拽区域与顶部控件对齐。

## [0.5.36] - 2026-09-03
### 修复
- 客户端：重构深色主题的侧栏、窗口控件和聊天表面层次，消除浅色侧栏与深色主区的割裂。
- 客户端：优化左下角存储状态、主题和设置按钮的图标与触控区域。

## [0.5.35] - 2026-09-03
### 修复
- Agent：懒加载进化锁，兼容 Python 3.9 中同步创建 Agent 时尚未设置事件循环的场景。

## [0.5.34] - 2026-09-02
### 修复
- 后台任务：兼容 Python 3.9，不再调用仅 Python 3.11 提供的 `asyncio.timeout`，恢复超时、暂停、重试和依赖调度。
- 打包：补齐 BeautifulSoup 运行时依赖，修复冻结 sidecar 启动失败。

## [0.5.33] - 2026-09-02
### 新增
- 消息网关：按微信 iLink 协议支持 AES 加密媒体上传，并发送图片、文件和视频消息。
### 修复
- 发布：重建桌面 sidecar 前同步 Python、前端、Tauri、Rust 和客户端显示版本号。

## [0.5.32] - 2026-09-02
### 修复
- API：修复 `/metrics` 因缺失 `get_metrics` 导入导致的运行时错误。
- 记忆：SQLite 自定义路径自动创建父目录；CLI `reflect` 在数据库不可访问时输出可读错误。
- 技能市场：旧版管理器的更新/卸载入口复用统一市场实现，市场优先级支持原子持久化。

### 工程
- 客户端：恢复前端依赖并完成 0.5.32 版本构建验证。

## [0.5.31] - 2026-09-02
### 新增
- 文件处理：图片处理增加可选 OCR、平均 RGB 色彩摘要和结构化 OCR 元数据；XML 数据自动美化输出。
- 网页工具：支持通过 WebBridge 或静态 HTML 按 CSS selector 提取文本、HTML、链接、值和属性。
- 文本工具：支持使用运行时 Agent/LLM 适配器执行翻译，并对未配置适配器返回明确错误。
- Agent：工具执行上下文现在携带当前 LLM/Agent，使翻译等运行时能力可从真实工具调用中使用。
- 工程：补齐根目录 README 和 `vision` 可选依赖说明。
### 修复
- sidecar：仅打包实际存在的 websocket 隐藏模块，消除 PyInstaller 的伪失败警告。

## [0.5.30] - 2026-09-02
### 新增
- 后台任务：在工具观察、暂停、异常和完成边界保存 Agent 检查点，并将 `checkpoint_id` 持久化到任务状态。
- Agent：恢复后台任务时复用已保存的 ReAct 消息栈，避免重复原始 Prompt 和已完成的工具观察结果。
- DAG：向调用方上下文暴露聚合结果，并修复失败节点的多级下游跳过。
### 修复
- 流式续跑：多工具调用只在完整观察批次后落盘，避免恢复时向模型发送不完整的工具调用消息。
- 后台任务：识别 Agent 流式错误事件并正确标记任务失败。

## [0.5.29] - 2026-09-01
### 新增
- 后台任务：依赖任务完成后向下游 Agent 注入结果上下文，并限制单个依赖结果长度。
### 修复
- 后台任务：依赖汇聚时避免下游 Prompt 无界增长。

## [0.5.28] - 2026-09-01
### 新增
- 客户端：新增独立任务中心，支持后台任务搜索、状态筛选、批量暂停/取消、重试和事件详情展开。
- 后台任务：支持 `depends_on` 前置任务依赖，依赖成功后才会出队，依赖失败或取消会自动阻断子任务。
- API：后台任务列表和详情返回任务 Prompt 与依赖关系，派发接口支持 `depends_on`。
### 修复
- 后台任务：恢复旧状态数据时对依赖字段进行兼容校验，避免异常数据阻塞调度器。

## [0.5.27] - 2026-09-01
### 新增
- 后台任务：支持暂停与恢复，运行中的任务会等待旧协程退出后再安全重启，保留事件历史与尝试次数。
- API：新增 `/tasks/background/{task_id}/pause` 和 `/tasks/background/{task_id}/resume`。
- 客户端：任务卡片支持暂停/恢复，并区分暂停与取消状态。
### 修复
- 后台任务：修复暂停后立即恢复导致重复协程、并发槽位计数失真的竞态。
- 测试：补充优先级、重试上限、取消竞态、暂停恢复和持久化回放回归测试。

## [0.5.26] - 2026-09-01
### 新增
- 后台任务：按优先级实际调度，失败任务支持指数退避自动重试。
- 客户端：恢复任务卡片与 SSE 历史，展示进度、当前步骤、尝试次数并支持直接重试。
### 修复
- 后台任务：修复并发提交时优先级失效和取消竞态。

## [0.5.25] - 2026-09-01
### 新增
- 后台任务：增加优先级、进度/当前步骤、事件序号和持久化事件历史。
- API：新增后台任务详情查询，恢复后的 SSE 可以继续回放历史事件。

## [0.5.24] - 2026-08-31
### 修复
- 后台任务：修复排队任务取消时被错误标记为失败的竞态，并阻止任务尚未退出时重复重试。

## [0.5.23] - 2026-08-31
### 新增
- 后台任务：持久化任务状态，进程重启后恢复排队任务，并支持失败/取消任务重试。
- API：新增 `/tasks/background/{task_id}/retry`，启动时自动恢复持久化任务。

## [0.5.22] - 2026-08-31
### 新增
- 并行 Agent：为任务和 swarm worker 提供真正的 workspace 隔离、结构化结果、产物清单与可恢复 manifest。
- 并行 Agent：新增失败角色重试与 manifest 恢复入口，保留已成功角色结果。
- API：`/swarm/run` 返回运行目录、manifest、产物与耗时，并新增受限的 `/swarm/retry`。
### 修复
- 文件工具：按运行时 workspace 解析相对路径，避免并行任务写入共享工作目录。

## [0.5.21] - 2026-08-31
### 新增
- 自进化：跟踪并等待后台进化任务，避免 CLI/sidecar 退出时丢失技能提取和反思。
- 自进化：新增候选技能查询与证据化 PromotionGate 发布 API，发布后同步当前会话工具注册表。
### 修复
- 自进化：移除无 Memory Agent 的进化短路，统一使用持久化情景与技能存储。

## [0.5.20] - 2026-08-31
### 修复
- 后台任务：修复异步任务状态、取消和事件流类型未贯通客户端的问题。
- 子代理：受限子代理不再隐式获得后台派生工具，严格遵守父代理授予的工具白名单。
- 进化引擎：兼容旧版 Markdown 技能提取响应，同时补齐 JSON 技能候选的执行契约字段。
- 发布：统一 Python、FastAPI、React/Tauri 和 Rust 包版本号。

## [0.5.19] - 2026-08-30
### 新增
- 客户端：内嵌真实浏览器子 webview（InspectorBrowser + Rust open_browser/navigate_browser 等命令）
- 客户端：CodePanel（AI 代码会话/开 PR）、AutomationsPanel（定时任务）、Rail/Sidebar/TopBar/Toast/StatusPanel、工具调用卡片
- 客户端：全局快捷键 ⌘K 显隐窗口（tauri-plugin-global-shortcut）
- Rust 层：后端崩溃看门狗（10s 心跳重启）、--supervisor-pid 防孤儿进程、退出统一回收 sidecar
- 后端：skillhub.cn 技能市场接入（market/skillhub_client.py）、MCPClient 重构（握手/工具缓存/自动注册/退避重试）
- 后端：二维码远程配对（/remote/qr）、语音转写、媒体生成（视频/3D）、ilink/企业微信扫码登录

## [0.5.3] - 2026-08-12
### 新增
- Tauri v2 客户端基础：ChatPanel/SkillsPanel/EvolutionPanel/GatewayPanel/FileBrowser/DiffView/CommandPalette/SettingsPanel/Splash 九大面板。
- PyInstaller sidecar 后端拉起、SSE 流式、device_token LAN 配对、系统托盘。

## [0.5.2] - 2026-08-11
### 新增
- 桌面客户端工程搭建：Tauri v2 + React 18 + TypeScript + Vite 工程初始化。
- DMG 构建链路打通（build_backend.sh → tauri build → package_dmg.sh），首版 Entelechy.app 安装运行。

## [0.5.1] - 2026-08-10
### 新增
- 0.5 版本线开启，能力体系盘点：五层记忆、三引擎自进化、12 家模型、44 工具 11 类别。
- 桌面客户端技术选型确定（Tauri v2 + PyInstaller sidecar 架构）。

## [0.4.0] - 2026-07-29
### 新增
- 多厂商模型扩展：LLM Provider 10 → 12 家（新增腾讯混元 Hy3、Agnes AI agnes-2.5-flash），扩展 qwen 3.x 系列、doubao 2.x 系列。
- 上下文窗口表补全：hy3 256K、agnes-2.5-flash 512K、qwen 系列 1M/10M、doubao-seed-evolving 1M。
- tokenplan 成本规划表：价格分级标注（VERIFIED 已核实 / ESTIMATED 估算）。
- 网关 Daemon 常驻（`python -m entelechy.main daemon`）：飞书 Lark（wss 长连接）+ 微信 iLink + CLI 三网关，异常退出 10s 自动重启自愈。
- 实机联调通过：agnes-2.5-flash 接入并正常返回。
### 修复
- base_url 域名修正（api.agnes.ai → api.agnes-ai.cn，实测校正）。

## [0.3.0] - 2026-07-12
### 新增
- P0.1 Git 工具（status/commit/branch/diff/stash/log）。
- P0.2 Code Execute 扩展（50+ 执行模块）。
- P0.3 Web UI 流式输出。
- P0.4 Workspace 可配置。
- 内置工具达 44 个、11 大类别。
### 验证
- 123 个测试全部通过。

## [0.2.0] - 2026-07-05
### 新增（L6 工程成熟度 · Alpha → Beta）
- 代码质量工具链：ruff（linter + formatter）、mypy（type checker）、pre-commit hooks。
- CI/CD 流水线：.github/workflows/ci.yml（pytest + 质量检查 + 覆盖率报告）、PyPI 自动发布。
- 测试覆盖率体系：coverage.py，覆盖率目标 ≥80%。
- 监控与可观测性：structlog JSON 结构化日志、Prometheus 指标、/health + /metrics 端点。
- 安全加固：safety（依赖漏洞扫描）、bandit（代码安全审计）、detect-secrets。
- 部署：Dockerfile + docker-compose、部署文档。
### 验证
- 全部单元测试通过；CLI 欢迎界面版本号更新为 v0.2.0。

## [0.1.5] - 2026-07-04
### 新增
- 四大创新合流：Harness 约束工程框架、五层记忆 + 反模式进化、去中心化技能市场。
- 品牌体系：品牌叙事 v2.0、Entelechy 系统人格注入、首次接触欢迎仪式、about 命令。
### 验证
- 183 个测试全部通过。

## [0.1.4] - 2026-06-28
### 新增
- 子代理 + 分层技能加载（Gap 5+6）。
- 工程化对标补齐：sandbox（Docker → Subprocess 降级）、代码索引（AST）、多 Agent 并行池（依赖拓扑 + worktree + Producer-Verifier）、4 级权限、上下文压缩（3 级降级）、OTel 可观测。
### 验证
- 111 个测试全部通过。

## [0.1.3] - 2026-06-10
### 新增
- 品牌重塑：EvoAgent → Entelechy（模块/类/目录/文档全量更名）。
- 能力补齐 Gap 1–4：多平台网关 + 浏览器自动化（Gap 1+2）、MCP 协议 + 图谱记忆（Gap 3+4）。

## [0.1.2] - 2026-05-22
### 新增
- Phase 5–6：优化循环（eval 护栏 + 进化报告）、富 TUI + CLI 命令体系。

## [0.1.1] - 2026-04-28
### 新增
- Phase 3–4：记忆系统（工作记忆 + 情景记忆 + 技能记忆）、进化引擎（技能抽取器 + 反思）。

## [0.1.0] - 2026-04-07
### 新增
- 项目启动 · Phase 1–2：基础框架（config、LLM 适配器、工具注册表、内置工具、测试体系）、ReAct 核心（planner + executor + 基础 CLI）。
