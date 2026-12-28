# Harness v2：强模型 + 按任务工具包 + 工作流指导

## 1. 诊断（v2 解决什么）

对照 1.30.1 的真实问题，根因不是单个 prompt，而是四件事叠加：

1. **模型与输出预算过低**：原配置为 `dots/dots3-note-prev`、`max_tokens=4096`，长文档/PPT/论文容易截断或空泛；且 `deepseek-flash` 不在上下文窗口表中，被当成 8K 窗口截断上下文。
2. **工具目录过大**：87 个内置工具约 15.4k schema tokens（发送给 `all` profile 约 20.5k），每轮模型调用都重复携带；任务 20–30 轮导致几十万 token 无效开销与工具误选。
3. **缺少领域工作流约束**：通用 Agent 不知道 PPT 应混合版式/控字数、数据应先分析再对账、论文应先 outline 再引用核验。
4. **流式调用丢失 usage**：模型流式响应没有把 usage 带回 runner，token/cost 指标为 0，无法做成本与延迟治理。

## 2. v2 实现

### 2.1 模型配置与路由

- 本地配置：`llm.provider=deepseek`、`llm.model=deepseek-flash`、`llm.base_url=https://api.deepseek.com/v1`、`max_tokens=32768`；
- 模型元数据（`GET /v1/models`）：`deepseek-flash` = DeepSeek-V4.1-Flash，上下文 1,048,576，最大输出 393,216，支持 text/image；已加入 `LLMAdapter.CONTEXT_WINDOWS`（1,048,576）。
- 路由：`deepseek-flash` 作为默认/推理/编码主模型；`deepseek-chat` 作为 light profile 用于规划/摘要等轻任务（失败可回退主模型）。
- API key 存于本机钥匙串（`secrets_store`，provider=`deepseek`），不写入仓库与 `config.json`；也可用 `DEEPSEEK_API_KEY` 环境变量。

### 2.2 按任务动态工具包（`entelechy/tools/task_packs.py`）

- 按任务类型只暴露 6–12 个工具（data/ppt/document/paper/research/coding/app/general），并自动保留运行时自定义/MCP/插件工具；
- 对工具描述和参数描述做安全截断（保留参数名、类型、required、enum），schema 预算从约 15.4k tokens 降到 **1.3k–2.2k tokens**；
- 桌面主路径 `_build_runner_for_run` 与 benchmark（`capability_bench.py`）自动启用；每个任务类型追加对应工作流指导（如 PPT 版式/字数、数据对账、论文引用、编码测试闭环）。

### 2.3 可观测性修复

- `ReactStreamChunk.usage` 保留最终 usage chunk，`AdapterModelGateway.complete_stream` 将 usage 返回 runner；
- benchmark scorecard 现可记录真实 token 消耗（此前为 0）。

### 2.4 P0 收口：提示缓存、真实计费、审批减噪与工具错误

- **缓存友好前缀**：静态计划/契约/预算上限固定在前缀；不再每轮注入变化的 system 状态消息。里程碑状态写入 `plan_update` 工具结果，预算告急/过半提醒只在越线后附加到新建工具结果，保证 transcript 严格 append-only，第 N 轮请求是第 N+1 轮的前缀。
- **缓存与成本指标**：`TokenMeter`、`run.progress`、`capability_bench` 和 `scorecard_report` 记录/汇总 `cache_hit_tokens`、`cache_miss_tokens`、`cache_hit_rate`；记分卡 Markdown 增加 `Cache hit rate`。
- **DeepSeek Flash 计费**：`cost_tracker` 使用官方峰谷单价与缓存命中/未命中单价（1M tokens 计价，UTC 工作日 01:00–04:00、06:00–10:00 为峰时；中国节假日未建模）；当策略单价为 0 时 runner 自动按模型价目表计费。
- **审批减噪**：本地工作区内置工具成功结果不再触发 `untrusted_content`；外部/浏览器/MCP/记忆检索、非内置自定义工具与失败结果仍保持确认边界；恢复运行按工具调用记录重算污染状态，避免审批/暂停后本地链路反复弹确认。
- **工具错误与网络修复**：`web_fetch` 修复 `httpx.URL.target` 错误并保留 Host/路径/SNI；`read_file` 对目录/缺失/越权路径、`analyze_spreadsheet` 对工作区外文件返回可行动中文提示，不再刷堆栈。
- **单任务真实冒烟（2026-12-28，DeepSeek Flash）**：`data_inventory_report` 得分 1.0、50.7s、8 轮/8 次工具调用；缓存命中 **86.1%**（61,824 / 71,792 prompt tokens）、成本 **$0.015243**、审批干预 **0**（此前 30 任务基线平均 9.63 次审批、成本恒 0）。该结果用于验证 P0 链路生效；30 任务完整重跑的 cost/cache 字段待后续补齐，历史合并基线仅保留质量/耗时/token 口径。

## 3. 实测冒烟（DeepSeek Flash + v2，2026-12-28）

| 任务 | 域/split | 结果 | 耗时 | tokens | 说明 |
| --- | --- | --- | ---: | ---: | --- |
| data_sales_report | data/dev | 1.0 | 107.2s | (修复前 0) | 生成 PNG 图表 + 报告，总额校验通过 |
| coding_fix_add_bug | coding/dev | 1.0 | 46.1s | — | pytest 与修复校验通过 |
| ppt_quarterly_review | ppt/dev | 1.0 | 100.3s | 39,623 | 12 页，含原生 chart/table，按 task pack 自动导出 |
| doc_project_plan | document/dev | 1.0 | 128.1s | 50,644 | DOCX 章节/表格/关键数字校验通过 |
| data_inventory_report | data/holdout | 1.0 | 35.8s | 11,524 | 新库存 fixture，ground truth 对账通过 |
| research_rag_sources | research/dev | 1.0 | 160.9s | 37,929 | 本地资料引用报告通过（含一次目录读取错误后自修复） |

> 对比参考：旧 dots 配置的 capability scorecard 中 data_sales 为 252.6s / 0.833，research_rag 为 1281.8s 且 `budget_exceeded`；任务与评分口径不完全相同，仅作方向性参考。完整 30 任务基线见第 5 节。

## 4. 使用与验证

```bash
# 切换模型（本机已配置 deepseek-flash；key 存钥匙串）
python - <<'PY'
from entelechy.config import AgentConfig
from entelechy.capabilities import persist_config
cfg = AgentConfig.load_default()
cfg.llm.provider, cfg.llm.model = "deepseek", "deepseek-flash"
cfg.llm.base_url = "https://api.deepseek.com/v1"
persist_config(cfg)
PY

# 冒烟评测（真实模型）
python benchmarks/quality_eval.py --label deepseek-v2-smoke --tasks data_sales_report,coding_fix_add_bug
python benchmarks/scorecard_report.py --input benchmarks/results/quality_deepseek-v2-smoke_*.json
```

## 5. 30 任务全量基线（最终合并，2026-12-28，DeepSeek Flash + v2）

首次并发运行（4 并发，03:17–03:31）结果：25/30 通过；失败原因：DeepSeek 余额耗尽 HTTP 402 ×4（其中 3 个产物检查为 1.0，仅最终回答被 402 打断；3 个 holdout 失败全部由此导致）、评分器数字匹配 ×1。充值并修复评分器后，补跑 5 个失败任务 + `data_weekly_trend`：

| 指标 | 最终合并基线 |
| --- | --- |
| 任务总数 | 30（dev 20 / holdout 10） |
| 通过（status=succeeded 且 score≥0.8） | **30/30（100%）** |
| 平均 rubric 分数 | **1.0** |
| dev / holdout 通过率 | 100% / 100% |
| p50 / p95 耗时 | 85.2s / 224.3s |
| 平均 token | 53,406（总 1,602,186） |
| 失败分类 | 无 |

结果文件：`benchmarks/results/quality_deepseek-v2-full30-final_20261228.json`（及 `.md`，目录被 gitignore）；首次运行原始结果保留为 `quality_deepseek-v2-full30_20261228_033134`。

> 说明：合并基线中 24 个任务来自首次运行、6 个任务来自充值后的补跑（同模型/同 v2 配置、评分器修复后）；已修复 `make_pptx` compare 布局接受 dict 形状（`{"rows":[...]}`）的崩溃。该基线运行时 `cost_tracker` 尚未维护 DeepSeek Flash 官方单价，因此 `cost_usd=0`；1.31.3 起已按官方峰谷/缓存价目计费，并在新运行中记录缓存命中率。

## 6. P1 交付（1.32.0）

以下 P1 项已全部实现并有离线/回归测试：

- **PPT/DOCX 渲染级视觉 QA**：DOCX 新增几何与渲染审计（LibreOffice/QuickLook，`ENTELECHY_DOCX_RENDER=0` 可禁用），接入 `make_docx`、质量 rubric 与独立验证器；PPT/DOCX 渲染结果按文件版本缓存，避免重复渲染。
- **PTC / 代码模式**：新增 `ptc_run` 受限脚本工具，AST 白名单 + 步数/超时/调用数限制 + 只读工具白名单 + 策略预检，一次脚本调用可编排多个只读工具并返回结构化结果与调用日志；已纳入 core 与主要任务包。
- **v2 工具包全路径**：CLI `NativeAgent`、`run_native_task`、原生子代理（继承父 run 的 v2/task_type 且保留 allowlist）、后台任务/自动化/单次任务均应用任务包与工作流指导。
- **审批 UX**：结构化脱敏预览（diff/命令/外部地址/风险）、待审批/SSE 预览透传、批量允许/拒绝（逐项结果、审计 batch id、每 run 单次恢复）、前端勾选/批量栏/风险徽标/彩色 diff 与 `IM 提醒`（仅摘要推送，不远程批准）。
- **观测与预算护栏**：`CostTracker` 缓存汇总与增量持久化；`/observability/summary` + 轨迹检查器内观测仪表盘（今日费用/Token/缓存命中/运行状态/预算编辑）；每日费用/Token 预算支持 `warn|block` 并在 runner 内执行。
- **研究与文档延迟**：4 facets 并发、deep_research 接入搜索缓存、多查询 URL 先去重再抓取、in-flight URL 去重、参考文献核验与文档解析/DNS 校验线程化、复用 `reference_check` 避免重复核验、渲染审计缓存。

## 7. 下一步（P2）

- 多模态/GUI 红队矩阵与三平台实测；
- Windows 容器/VM 沙箱升级与企业合规（SSO/RBAC/审计导出/插件 allowlist/SBOM）；
- SDK/插件市场/托管 worker 与公开 v1.32.x 发布通道；
- 设计伙伴访谈/POC 与定价验证。
