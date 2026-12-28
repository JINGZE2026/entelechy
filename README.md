# Entelechy

Entelechy 是一个面向复杂任务的自进化认知智能体框架，包含 Python/FastAPI 后端和 Tauri v2 桌面客户端。

## 快速开始

```bash
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -U pip
python -m pip install -e '.[dev]'
python -m uvicorn entelechy.api_server:create_app --factory --host 127.0.0.1 --port 8000
```

桌面客户端开发模式：

```bash
cd client
npm install
npm run tauri dev
```

客户端发布构建需要 Node 18+、Rust、Xcode Command Line Tools，以及独立的 PyInstaller 环境。完整的 sidecar、签名、公证和 CI 流程见 [`client/BUILD_AND_DISTRIBUTE.md`](client/BUILD_AND_DISTRIBUTE.md)。

### 下载与平台支持

- **macOS**（arm64 / x64）：`.dmg`（ad-hoc 签名，首次打开需右键 → 打开）
- **Windows 10/11 x64（GA）**：NSIS `*-setup.exe` / `.msi`
- **Linux x64（GA）**：`.deb`（Debian / Ubuntu 22.04+）
- 平台细节与依赖见 [`docs/PLATFORMS.md`](docs/PLATFORMS.md)；应用内自动更新通道见 [`docs/UPDATER.md`](docs/UPDATER.md)。

### 隐私与诊断

崩溃与匿名质量遥测**默认关闭**，不会上传任何数据。可在 设置 → 服务与高级 → 隐私与诊断 中显式开启：仅在本机 `~/.config/entelechy/telemetry_events.jsonl`（权限 `0600`，最多 200 条）记录脱敏后的崩溃/质量事件；关闭开关会立即清空本地记录并重置匿名标识。

### 定位、Hero Workflow 与评测

- 产品定位、首批 ICP 与 3 个 15 分钟可验收工作流见 [`docs/POSITIONING.md`](docs/POSITIONING.md)。
- 跨域评测（30 任务 / 10 holdout、失败分类、成本延迟报表）见 [`docs/BENCHMARKS.md`](docs/BENCHMARKS.md)。
- Harness v2（DeepSeek Flash 接入、按任务工具包 1.3k–2.2k schema tokens、领域工作流指导与冒烟结果）见 [`docs/HARNESS_V2.md`](docs/HARNESS_V2.md)。
- 快速演示卡片：`python scripts/demo_hero_workflows.py --list`；执行：`python scripts/demo_hero_workflows.py --workflow sales --execute`。

## 核心能力

- 流式 ReAct 对话、工具调用、会话和记忆
- 后台任务、并行子代理、DAG 编排、检查点续跑
- 技能市场、技能安全扫描和沙箱执行
- 浏览器自动化、文件处理、定时任务和消息网关
- Tauri 桌面客户端与 FastAPI 本地 API

## 测试

```bash
pytest -q
```

## 发布（本地桌面）

版本同步点统一由 `scripts/bump_version.py` 维护，发布流水线为 `scripts/release.sh`：

```bash
python scripts/bump_version.py --check            # 仅校验所有版本同步点一致（CI 也会运行）
scripts/release.sh --version 1.31.2               # 升版本 → 测试 → 构建 → 冒烟 → 安装
scripts/release.sh --dry-run                      # 只打印发布计划
scripts/release.sh --skip-smoke --skip-install    # 只构建产物
```

发布前需在 `CHANGELOG.md` 写入目标版本的 `## [x.y.z] - 日期` 条目。流水线依次执行：版本同步校验、后端 pytest、前端 typecheck / vitest / lint / build、冻结 sidecar、`Entelechy.app`、VS Code 扩展编译与 VSIX 打包、打包桌面冒烟（`client/e2e/final_packaged_smoke.py`），并安装到 `/Applications/Entelechy.app`、重载 LaunchAgents、安装 VSIX、启动应用并校验 `/health` 与版本号。

后端默认只监听 `127.0.0.1`。不要在未配置鉴权和网络策略的情况下暴露到公网。
