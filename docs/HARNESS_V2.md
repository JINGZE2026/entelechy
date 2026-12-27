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

## 3. 实测冒烟（DeepSeek Flash + v2，2026-12-28）

| 任务 | 域/split | 结果 | 耗时 | tokens | 说明 |
| --- | --- | --- | ---: | ---: | --- |
| data_sales_report | data/dev | 1.0 | 107.2s | (修复前 0) | 生成 PNG 图表 + 报告，总额校验通过 |
| coding_fix_add_bug | coding/dev | 1.0 | 46.1s | — | pytest 与修复校验通过 |
| ppt_quarterly_review | ppt/dev | 1.0 | 100.3s | 39,623 | 12 页，含原生 chart/table，按 task pack 自动导出 |
| doc_project_plan | document/dev | 1.0 | 128.1s | 50,644 | DOCX 章节/表格/关键数字校验通过 |
| data_inventory_report | data/holdout | 1.0 | 35.8s | 11,524 | 新库存 fixture，ground truth 对账通过 |
| research_rag_sources | research/dev | 1.0 | 160.9s | 37,929 | 本地资料引用报告通过（含一次目录读取错误后自修复） |

> 对比参考：旧 dots 配置的 capability scorecard 中 data_sales 为 252.6s / 0.833，research_rag 为 1281.8s 且 `budget_exceeded`；任务与评分口径不完全相同，仅作方向性参考。完整 30 任务基线仍待运行。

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

## 5. 下一步（v2.1）

- 运行 30 任务完整基线（含 10 holdout），发布前后对比；
- PPT/DOCX 渲染级视觉 QA（转图片检查溢出/重叠/空白页）；
- PTC/代码模式：让模型用脚本一次编排多工具，进一步减少往返；
- 将质量门禁与工具包扩展到 CLI/子代理/后台任务路径。
