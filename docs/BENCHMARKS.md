# 跨域评测基线（E1/E4 执行手册）

## 1. 套件结构

`benchmarks/quality_eval.py` 加载 5 个冻结质量套件，共 **30 个任务**，其中 **10 个 holdout**（约 33%）：

| 套件 | 任务数 | holdout | 主要检查 |
| --- | ---: | ---: | --- |
| `document_quality_suite.json` | 6 | 2 | DOCX 章节、字数、表格、关键数字 |
| `data_quality_suite.json` | 6 | 2 | Markdown 报告、PNG 图表、ground truth 总额/库存值、关键实体 |
| `coding_quality_suite.json` | 6 | 2 | 必需文件、符号、pytest 退出码、Python probe |
| `research_quality_suite.json` | 6 | 2 | 章节、字数、`[n]` 引用标记、参考链接 |
| `ppt_quality_suite.json` | 6 | 2 | 页数范围、关键数字、图表/表格 |

完整性校验（CI 与发布流水线执行）：

```bash
python benchmarks/quality_suites.py --check
python benchmarks/eval_gate.py --check --check-quality-suites
python benchmarks/quality_eval.py --dry-run
```

## 2. 运行评测（E1）

```bash
# 全量 30 任务（需要已配置模型；按任务耗时较长，建议单独机器/后台运行）
python benchmarks/quality_eval.py --label 1.30.0

# 只跑 dev 或 holdout
python benchmarks/quality_eval.py --label 1.30.0-holdout --splits holdout

# 冒烟子集
python benchmarks/quality_eval.py --label smoke --tasks coding_fix_add_bug,data_sales_report
```

输出：
- `benchmarks/results/quality_<label>_<timestamp>.json`：完整记分卡（含 split、耗时、token、成本、失败分类、检查明细）
- `benchmarks/results/quality_<label>_<timestamp>.md`：可供发布说明/公开报告使用的 Markdown 摘要

## 3. 记分卡报表（E4）

```bash
python benchmarks/scorecard_report.py --input benchmarks/results/quality_1.30.0_xxx.json
# 输出 JSON 摘要与 Markdown
python benchmarks/scorecard_report.py --input <card.json> --json-out summary.json --md-out report.md
```

报告包含：
- 总体通过率（`status == succeeded` 且 `score >= 0.8` 视为通过）、平均 rubric 分数
- 按 domain 与 split（dev/holdout）的通过率、p50/p95 耗时、平均成本/token/缓存命中率/审批次数
- 失败分类（`failure_category`）：
  - `timeout` / `budget_limit` / `policy_approval` / `model_gateway` / `tool_execution` / `runtime_error` / `quality_gap` / `unknown`
- 失败任务列表与最慢任务 Top5

实时观测：`GET /observability/summary` 汇总今日/累计成本、Token、缓存命中率、预算状态与最近运行，并嵌入桌面端轨迹检查器仪表盘；`GET/POST /config/budget` 管理每日费用/Token 上限与 `warn|block` 护栏。

## 4. 当前状态与待办

- 已完成：30 任务套件、holdout 划分、确定性评分、报表脚本、失败分类、单元测试与 CI dry-run 门禁。
- **待执行**：真实模型全量基线运行（E1）与发布质量卡（需模型额度与较长运行时间；在运行前禁止公布任何基线数字）。
- 基线运行完成后，建议将 `quality_*.json` 复制到 `benchmarks/scorecards/` 并纳入 `eval_gate.py` 回归对比（或新增 `--quality-dir` 参数）。
