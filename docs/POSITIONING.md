# Entelechy 定位与 Hero Workflow（基于 2026-12-28 对标结论）

## 1. 一句话定位

**面向隐私敏感团队的本地优先 Agent 工作台：数据不出本机，关键动作可审批，任务结果可验收，经验可沉淀复用。**

差异化不是“比云端模型更聪明”，而是：
- **本地/自托管**：工作区、记忆、插件、网关均可在本机运行；默认仅监听 `127.0.0.1`。
- **显式策略内核**：单一 `PolicyResolver + HardHarness`，关键动作审批、可暂停/恢复/取消、可审计。
- **可积累的记忆与技能**：情景/显式/画像/技能记忆、保留与硬删除、跨项目授权；越用越贴合团队。
- **可验证交付**：以确定性检查 + 人工 rubric 验收；发布前跑质量套件与评测门禁。

## 2. 首批 ICP（理想客户画像）

| 优先级 | ICP | 核心痛点 | 为什么选 Entelechy |
| --- | --- | --- | --- |
| P0 | 隐私敏感的数据/财务/运营团队（5–50 人） | 销售/经营数据不能上传公有云；报告重复劳动多；AI 输出难验收 | 本地 CSV/Excel/文档处理 + 图表/报告交付 + 审批与审计 |
| P0 | 中小研发团队/独立开发者 | 代码与仓库不便交给外部云 Agent；希望本地修复+测试+可回滚 | 本地代码/终端/测试闭环 + 沙箱与审批 + 私有记忆 |
| P1 | 咨询/研究/方案团队 | 资料敏感、交付物要求引用与结构；长任务需要暂停/恢复 | 本地资料研究 + 引用检查 + DOCX/PPT 交付 + 任务树 |

**非目标（Anti-scope）**：
- 不做泛娱乐聊天陪伴；不追求一次性覆盖所有 IM/社交渠道。
- 不与巨头正面拼通用云模型能力；不默认把用户数据上传云端。
- 暂不投入付费 Apple Developer/Windows 代码签名（保持 ad-hoc/unsigned，明确告知用户）；后续由企业需求驱动。

## 3. 三个 Hero Workflow（15 分钟可验收）

所有任务都对应 `benchmarks/quality_eval.py` 中的确定性验收任务；演示脚本：`scripts/demo_hero_workflows.py`。

### H1. 本地经营数据复盘（Sales Insight）

- **任务 ID**：`data_sales_report`（dev）、`data_anomaly_report`（dev）、`data_region_ranking`（dev）
- **输入**：`benchmarks/fixtures/quality_v1/sales.csv`（144 行，2024-01 至 2025-12）
- **交付**：至少 1 张 PNG 图表 + 中文 Markdown 报告（≥400 字）
- **验收（确定性）**：总额与 ground truth 误差 ≤2%；报告提到 `2025-07`、`华南`、`华东`；图表文件存在
- **演示命令**：
  ```bash
  python scripts/demo_hero_workflows.py --workflow sales --execute
  ```
- **15 分钟演示脚本**：① 展示本地工作区与审批策略 → ② 发起分析任务 → ③ 审批关键动作（如执行 Python/写文件）→ ④ 打开图表与报告 → ⑤ 展示 `quality_eval` 验收结果与 trace/token 摘要。

### H2. 本地代码缺陷修复与测试闭环（Local Code Fix）

- **任务 ID**：`coding_fix_add_bug`（dev）、`coding_add_stats_module`（dev）、`coding_fix_and_add_ops`（holdout）
- **输入**：`coding_calc/` 小仓库（`add` 实现有 bug，测试失败）
- **交付**：修复后的源码 + 新增模块（按任务要求）
- **验收（确定性）**：`pytest -q coding_calc` 退出码 0；`probe_command` 断言通过；不得改测试断言
- **演示命令**：
  ```bash
  python scripts/demo_hero_workflows.py --workflow code --execute
  ```
- **15 分钟演示脚本**：① 展示失败测试 → ② Agent 规划/修改 → ③ 本地沙箱执行 pytest → ④ 展示 diff 与通过结果 → ⑤ 中断/恢复或拒绝危险动作演示。

### H3. 本地资料研究与项目方案（Research & Proposal）

- **任务 ID**：`research_rag_sources`（dev）、`research_agent_sources`（dev）、`doc_project_plan`（dev）
- **输入**：`research_sources/*.md` 离线资料 或 `project_brief.md`
- **交付**：带 `[n]` 引用与可核验链接的 Markdown 报告，或含章节/表格的 DOCX 方案
- **验收（确定性）**：字数、章节、引用标记数、参考链接数达标；DOCX 章节/表格/关键数字达标
- **演示命令**：
  ```bash
  python scripts/demo_hero_workflows.py --workflow research --execute
  ```
- **15 分钟演示脚本**：① 加载本地资料（不上传）→ ② 生成大纲与引用 → ③ 输出 DOCX/Markdown → ④ 检查引用与关键数字 → ⑤ 展示记忆沉淀（下次偏好/事实复用）。

## 4. 信息传递（Messaging）

- 主标题：**你的数据留在本机，Agent 把活干完并接受验收。**
- 三个支撑点：
  1. **本地优先**：文件、记忆、插件与网关可全部本地运行。
  2. **可控审批**：关键动作先问、可中断、可恢复、可审计。
  3. **可验收交付**：每个 hero workflow 都有确定性验收与公开评测报告。

## 5. 商业化假设（均待验证，对应实验 E2）

| 档位 | 假设内容 | 验证指标 |
| --- | --- | --- |
| 开源社区版 | 本地优先核心功能免费，插件/技能可自建 | 安装→首任务转化、周留存、社区贡献 |
| 团队版（订阅） | 策略模板、团队记忆共享、优先更新、IM 审批 | 10 场访谈中 ≥3 愿意付费；5 个 POC 转化 |
| 企业合规包 | 本地审计导出、SSO/RBAC、插件白名单、私有部署支持 | 安全问卷通过率、POC 采购周期 |

> 以上定价/付费意愿为 **C/假设**，必须由 E2 设计伙伴访谈与 POC 验证，禁止在验证前对外承诺。
