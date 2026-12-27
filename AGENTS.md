# Entelechy 项目指令

## 强制规则

### 版本号管理（必须遵守）
- 每次升级/发布/功能交付，必须同步更新版本号，保持**五处**一致：
  - `client/package.json` → `version`
  - `client/src-tauri/tauri.conf.json` → `version`
  - `client/src-tauri/Cargo.toml` → `version`（Rust crate，决定 `.app` 二进制内部版本）
  - `pyproject.toml` → `version`（后端打包元数据）
  - `entelechy/__init__.py` → `__version__`（**后端运行时真实版本源**，`GET /version` 直接读它）
- 每次版本号变更必须同步在 `CHANGELOG.md`（根目录）追加一条记录：版本号、日期、变更内容（新增/修复/破坏性变更）。
- 建议版本号语义：主版本.次版本.修订号（breaking. feature. fix）。
- **发布前必须校验二进制与源码一致**：`.app` 内的 sidecar 可能冻结了旧代码，仅看源码版本号会被误导。启动应用后访问 `GET /version`，确认返回值与 `entelechy/__init__.py` 的 `__version__` 相同。`client/packaging/build_backend.sh` 已内置该校验（版本不一致会以非零码退出）。

### 桌面端发布流程（必须遵守）
- 只跑 `npm run build` **只更新 `dist/`，不会更新已安装的 `.app`**。Tauri 在 `tauri build` 时把 `dist/` 嵌入 Rust 二进制，因此任何前端或后端改动都必须走完整链路：
  1. `CLEAN=1 ./client/packaging/build_backend.sh`（重建 Python sidecar，含版本一致性校验）
  2. `env -u NODE_OPTIONS /usr/local/bin/npm run tauri build`（managed node 与 `NODE_OPTIONS` 冲突，必须 `env -u`）
  3. `./client/packaging/package_dmg.sh`
  4. 用产物覆盖 `/Applications/Entelechy.app` 并重启应用
  - 推荐直接运行 `./scripts/release.sh --version X.Y.Z`，它已包含以上步骤、整包签名校验/修复、带回滚的原子安装，并会通过 `scripts/install_gateway_runtime.sh` 刷新 `~/.entelechy/gateway-venv`（IM 网关统一运行时，不再依赖开发仓库 `.venv`）。
- 跳过第 1 步会导致 `.app` 内仍是旧 sidecar，源码修复不会生效。

## 项目背景
- Entelechy：自进化认知智能体框架。Python 后端（`entelechy/`，FastAPI api_server）+ Tauri v2 Mac 客户端（`client/`）。
- 测试：`tests/` 下 150+ 个测试文件，提交前应保证 `pytest -q` 全量通过；前端 `npm test`。
