# 行业基准评测（Industry Benchmarks）

Entelechy 对标顶级编码 Agent 的**可复现数字**入口。目标是让"能力"不再是自述，
而是有公开基准、有口径、有失败分析的分数。

## 覆盖与状态（2026-09-14，机器：macOS，无 Docker，github 直连被网络拦截）

| 基准 | 数据获取 | 执行 | 本机状态 |
|---|---|---|---|
| SWE-bench Verified 子集 | HF 镜像 ✓（500 条全量可下） | 本机原生 venv + pytest | **可跑**（demo 已通；真实子集需 github clone） |
| GAIA 子集 | gated，需 `HF_TOKEN` | 问答式，无需容器 | 可跑（demo 已通；真实数据需 token） |
| τ-bench | 需 `pip install git+...`（github 被拦） | 自带模拟环境 | 循环已验证（demo）；真实环境待装包 |
| Terminal-Bench | 官方 CLI | **必须 Docker** | 本机不可跑（有 Docker 的机器上可用） |

## 目录

```
benchmarks/industry/
├── bench_data.py          # 数据准备：SWE/GAIA 子集下载 + 离线 demo 套件
├── envs.py                # 每 repo 的 clone + venv 缓存（SWE 执行环境）
├── score.py               # 确定性打分：F2P/P2P、GAIA 归一化匹配
├── run_swe.py             # SWE-bench 子集 runner（agent 修 bug → 测试门禁）
├── run_gaia.py            # GAIA 子集 runner
├── run_tau.py             # τ-bench 桥接（安装门禁）
├── run_terminal_bench.py  # Terminal-Bench（Docker 门禁）
├── demo_repo/             # 离线 demo 的微型 bug 仓库（含缺陷与测试）
└── demo/                  # 生成的 demo 实例（swe_demo.jsonl / gaia_demo.jsonl）
```

## 快速开始

```bash
# 1) 生成离线 demo 套件（无网络）
.venv/bin/python benchmarks/industry/bench_data.py --demo

# 2) SWE 管线冒烟（真实 LLM 修 bug → 测试门禁 → 打分）
.venv/bin/python benchmarks/industry/run_swe.py --demo --max-instances 2

# 3) GAIA 管线冒烟
.venv/bin/python benchmarks/industry/run_gaia.py --demo

# 4) τ-bench 循环冒烟（--mock 不耗额度、离线验证循环；去掉 --mock 用真实模型）
.venv/bin/python benchmarks/industry/run_tau.py --demo --mock --max-episodes 2
```

## 首轮实测（2026-09-14，模型 agnes-3.0-flash，temperature 0.2）

| 管线 | 套件 | 结果 | 说明 |
|---|---|---|---|
| SWE-bench | demo（2 实例） | **2/2 resolved（100%）** | agent 真实读代码→file_write 改 `calc.py`→shell 跑 pytest→F2P 全过+P2P 无回归 |
| GAIA | demo（3 实例） | **3/3 matched（100%）** | L1×2 + L2×1；001 答"110 minutes"按数字前缀容差命中 |
| τ-bench | demo（2 集，mock LLM） | 2/2 done，reward=1 | 观测→JSON 工具调用→env 步进回路正常；真实 LLM 版因 agnes 免费额度 429 暂未跑通，可稍后重试 |

> demo 数字只证明管线正确性，不是能力成绩；真实成绩必须用全量子集 + 固定模型 + seed，见下方命令。

## 跑真实 SWE-bench Verified 子集

```bash
# 下载确定性子集（默认 10 条，--seed 固定可复现；HF 直连被拦时默认走 hf-mirror）
.venv/bin/python benchmarks/industry/bench_data.py --swe --max-instances 10

# 限制单一仓库（同一 clone + venv 服务多条实例，节省磁盘与时间）
.venv/bin/python benchmarks/industry/bench_data.py --swe --repo-filter pytest-dev/pytest --max-instances 6

# 执行（需要能 clone github.com 的网络；base_commit 检出 + 每仓库独立 venv）
.venv/bin/python benchmarks/industry/run_swe.py --suite cache/swe_subset.jsonl --out out
```

产物：`out/swe_results.jsonl`（逐实例全量）、`out/swe_summary.json`、`out/swe_report.md`。

## 跑真实 GAIA

```bash
export HF_TOKEN=hf_xxx   # 需在 HF 申请 gaia-benchmark/GAIA 访问权
.venv/bin/python benchmarks/industry/bench_data.py --gaia --max-instances 15
.venv/bin/python benchmarks/industry/run_gaia.py --suite cache/gaia_subset.jsonl --out out
```

## 评分口径（可复核）

- **SWE**：`resolved = 全部 FAIL_TO_PASS 通过 且 抽样的 PASS_TO_PASS（≤5）无回归`；
  逐测试独立执行，环境失败（clone/venv/补丁）的实例标记 `env_error` 不计入分子分母
  （与 SWE-bench 官方处理一致）。gold patch 只用于参考，绝不喂给 agent。
- **GAIA**：归一化精确匹配（大小写、标点、数字格式容差）。
- **τ-bench**：官方 evaluator 按所装版本对轨迹打分。
- 所有报告标注：子集大小、模型（默认读 `~/.config/entelechy/config.json`，本机 agnes-3.0-flash）、日期；
  只有全量子集 + 固定模型 + 固定 seed 的数字才可对外引用，demo 数字仅证明管线。

## 环境约束与诚实声明

- 本机 github.com 直连超时 → 真实 SWE 子集的 repo clone 无法执行；**管线已用离线 demo
  套件全链路验证**（agent 改代码 → 测试门禁 → resolved 判定）。
- 本机无 Docker → Terminal-Bench 不可运行（runner 会明确报错）。
- 本机 HF 直连被拦，已内置 `HF_ENDPOINT=https://hf-mirror.com` 兜底。
- 评测时自动关闭两样产品防护以便测量模型真实行为（与 `run_self_evolution_bench.py`
  同一原则）：内置注入防护（identity-lock 正则）与工具确认闸门（PermissionMode.FULL_AUTO
  + 清除 `requires_confirm`）；评测只作用于一次性 checkout，不触碰真实工作区。
- agnes 免费档有速率限制（429）：连续大批评测会触发，等额度恢复或换付费 key 后重跑。
- 每次跑真实基准都请记录：模型版本、子集 seed/大小、日期、机器环境，再对外引用。
