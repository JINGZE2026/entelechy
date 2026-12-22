# Entelechy Desktop — 打包与分发

> 架构说明见 [ARCHITECTURE.md](./ARCHITECTURE.md)。
> 本文覆盖：本地开发、后端冻结、三平台安装包构建、签名公证、发布与自动更新。

---

## 0. 构建产物一览

| 平台 | 产物 | 输出路径 |
|---|---|---|
| macOS | `Entelechy.app`、`Entelechy_x.y.z_<arch>.dmg` | `client/src-tauri/target/release/bundle/{macos,dmg}/` |
| Windows | `Entelechy_x.y.z_x64-setup.exe` (NSIS)、`.msi` | `client/src-tauri/target/release/bundle/{nsis,msi}/` |
| Linux | `.deb`、`.AppImage` | `client/src-tauri/target/release/bundle/{deb,appimage}/` |

每个安装包内部都已内嵌 `entelechy-backend` 可执行文件，**终端用户无需安装 Python**。

---

## 1. 环境准备

### 公共

```bash
# Node ≥ 18
node -v

# Rust 工具链（国内建议走 rsproxy 镜像）
export RUSTUP_DIST_SERVER=https://rsproxy.cn
export RUSTUP_UPDATE_ROOT=https://rsproxy.cn/rustup
curl --proto '=https' --tlsv1.2 -sSf https://rsproxy.cn/rustup-init.sh | sh
source "$HOME/.cargo/env"

# Tauri CLI（已在 client/package.json 的 devDependencies 中）
cd client && npm install
```

`~/.cargo/config.toml` 建议加上 crates 镜像，避免拉包超时：

```toml
[source.crates-io]
replace-with = 'rsproxy-sparse'
[source.rsproxy-sparse]
registry = "sparse+https://rsproxy.cn/index/"
```

### 平台专属

| 平台 | 依赖 |
|---|---|
| macOS | Xcode Command Line Tools (`xcode-select --install`) |
| Windows | Visual Studio Build Tools（MSVC + Windows SDK）、WebView2 Runtime（Win11 已内置） |
| Linux | `libwebkit2gtk-4.1-dev libappindicator3-dev librsvg2-dev patchelf build-essential curl wget file libssl-dev` |

### 后端打包环境（独立 venv，避免污染系统 Python）

```bash
python3 -m venv .build-venv
source .build-venv/bin/activate
pip install -U pip wheel
pip install openai httpx pydantic typer rich aiofiles python-docx eval_type_backport \
            prometheus-client structlog fastapi uvicorn python-multipart \
            beautifulsoup4 aiohttp PyYAML toml psutil \
            PyPDF2 Pillow python-pptx openpyxl \
            pyinstaller
```

> **为什么要单独列依赖？** `pyproject.toml` 里没有声明 `fastapi/uvicorn/bs4` 等，
> 但它们是 API 服务与 `entelechy.tools.browser` 的**无保护顶层导入**，缺失会导致
> sidecar 启动即崩溃。上面这份列表是按实际导入图核对出来的最小可运行集。

---

## 2. 步骤一：冻结后端为 sidecar

```bash
# 仓库根目录执行
PYTHON=.build-venv/bin/python ./client/packaging/build_backend.sh

# 发布构建建议全量重建
CLEAN=1 PYTHON=.build-venv/bin/python ./client/packaging/build_backend.sh
```

脚本做四件事：

1. 用 `client/packaging/entelechy-backend.spec` 调 PyInstaller 打成单文件；
2. 读取 `rustc -vV` 的 host triple，把产物重命名为
   `entelechy-backend-<target-triple>`（Tauri sidecar 的**强制命名规范**）；
3. macOS 上做 ad-hoc 签名，避免 Gatekeeper 直接杀掉子进程；
4. 起进程打一次 `/health` 冒烟测试，成功才输出 `SIDECAR_BUILD_OK`。

> 默认走增量构建（约 25 秒）。脚本刻意**不使用** PyInstaller 的 `--clean`：
> 那会连带清空 `~/Library/Application Support/pyinstaller` 的共享 bincache，
> 让本机之后每次构建都变慢。需要干净构建时用 `CLEAN=1`，只删本项目的
> `client/.build/`。

输出示例：

```
==> target triple: aarch64-apple-darwin
==> sidecar ready: client/src-tauri/binaries/entelechy-backend-aarch64-apple-darwin (32M)
==> /health OK: {"status":"degraded","connected":true,...}
SIDECAR_BUILD_OK
```

> `status: degraded` 是正常的——它表示"服务活着但 LLM 未配置密钥"。
> 连通性看 `connected` 字段，不看 HTTP 状态码。

**体积控制**：spec 中显式排除了 `pandas / matplotlib / plotly / playwright /
sentence_transformers / gradio` 等重型可选依赖。若某个业务确实需要，把它从
`excludes` 移到安装列表即可，代价是安装包增大。

---

## 3. 步骤二：构建桌面安装包

```bash
cd client
npm run tauri build
```

流程：`vite build` 产出前端静态资源 → `cargo build --release` 编译外壳 →
Tauri 把 `binaries/entelechy-backend-*` 作为 `externalBin` 嵌入 →
按平台生成安装包。

只出某一种格式：

```bash
npm run tauri build -- --bundles app      # macOS，仅 .app（最快）
npm run tauri build -- --bundles dmg      # macOS
npm run tauri build -- --bundles nsis     # Windows
npm run tauri build -- --bundles appimage # Linux
```

### Windows 一键打包（Git Bash）

`bundle.targets` 已配置 `["app", "nsis", "msi"]`：在 Windows 上直接
`npm run tauri build` 默认产出 NSIS 安装器（`*-setup.exe`）+ MSI + 裸 exe。
推荐用仓库自带的一键脚本（含环境自检与 sidecar 冻结）：

```bash
# 在 Git Bash 中（需 MSVC Build Tools + rustup msvc 工具链 + Node + Python/PyInstaller）
./client/packaging/package_windows.sh          # 完整打包
CLEAN=0 ./client/packaging/package_windows.sh  # PyInstaller 增量构建
```

产物收集到 `client/dist-windows/`；sidecar 版本一致性由
`build_backend.sh` 内置门禁保证（源码与冻结二进制版本不符会直接失败）。

#### Windows 从零打包清单（首次构建照此顺序）

1. **源码**：把整个仓库拷到 Windows（建议路径不含中文/空格，如 `C:\dev\Evoagent`）；
   未提交的本地改动会一并带上，无需 git remote。
2. **前置工具**：
   - Git for Windows（提供 Git Bash）：<https://git-scm.com>
   - Visual Studio Build Tools → 勾选「使用 C++ 的桌面开发」（MSVC + Windows SDK）
   - Rust（默认 MSVC toolchain）：<https://rustup.rs>，装完确认
     `rustup target list --installed` 含 `x86_64-pc-windows-msvc`
   - Node.js ≥ 18（LTS）：<https://nodejs.org>
   - Python 3.10–3.12（勾选 Add to PATH）：<https://python.org>
3. **后端依赖 + PyInstaller**（在 Git Bash 中）：

   ```bash
   cd /c/dev/Evoagent
   python -m pip install --upgrade pip wheel
   python -m pip install openai httpx pydantic typer rich aiofiles python-docx \
     eval_type_backport prometheus-client structlog fastapi uvicorn \
     python-multipart beautifulsoup4 aiohttp PyYAML toml psutil PyPDF2 \
     Pillow python-pptx openpyxl pyinstaller
   ```

4. **前端依赖**：

   ```bash
   cd client && npm install
   ```

5. **一键打包**：

   ```bash
   cd /c/dev/Evoagent
   ./client/packaging/package_windows.sh
   ```

6. **产物**：`client/dist-windows/*-setup.exe`（NSIS）、`*.msi`。安装时若出现
   SmartScreen 警告（未签名），点「更多信息 → 仍要运行」；装完启动，标题栏/关于
   里的版本应为 0.5.67。

### DMG 打包失败时的兜底

Tauri 自带的 `bundle_dmg.sh` 会通过 AppleScript 驱动 Finder 排版 DMG 窗口，
在**无 GUI 会话**（CI runner、沙箱、SSH）下必然失败：

```
failed to bundle project: error running bundle_dmg.sh
```

此时 `.app` 其实已经构建成功，只是 DMG 那一步挂了。用仓库自带的无头打包脚本
即可补出 DMG（纯 `hdiutil`，不碰 Finder，产物同样可签名公证）：

```bash
./client/packaging/package_dmg.sh
# ==> dmg ready: .../bundle/dmg/Entelechy_0.1.0_aarch64.dmg (35M)
```

macOS 通用二进制（同时支持 Intel 与 Apple Silicon）需要**两份 sidecar**：

```bash
# 分别在两种架构下（或用交叉编译）跑 build_backend.sh，得到
#   entelechy-backend-aarch64-apple-darwin
#   entelechy-backend-x86_64-apple-darwin
rustup target add x86_64-apple-darwin aarch64-apple-darwin
npm run tauri build -- --target universal-apple-darwin
```

---

## 4. 步骤三：签名与公证

### macOS

未签名的 `.dmg` 在他人机器上会被 Gatekeeper 拦截（"已损坏，无法打开"）。

```bash
export APPLE_SIGNING_IDENTITY="Developer ID Application: Your Name (TEAMID)"
export APPLE_ID="you@example.com"
export APPLE_PASSWORD="app-specific-password"   # 非 Apple ID 密码
export APPLE_TEAM_ID="TEAMID"
npm run tauri build
```

Tauri 会自动调用 `codesign` 与 `notarytool`。验证：

```bash
spctl -a -vvv -t install "src-tauri/target/release/bundle/macos/Entelechy.app"
xcrun stapler validate "src-tauri/target/release/bundle/dmg/Entelechy_0.1.0_aarch64.dmg"
```

**临时分发（无开发者账号）**：让用户执行
`xattr -cr /Applications/Entelechy.app` 清除隔离属性。仅建议内测使用。

### Windows

```powershell
$env:TAURI_SIGNING_PRIVATE_KEY="<base64 pfx>"
$env:TAURI_SIGNING_PRIVATE_KEY_PASSWORD="<password>"
npm run tauri build
```

无证书时安装包会触发 SmartScreen 警告，用户需点"更多信息 → 仍要运行"。

---

## 5. 步骤四：三平台 CI

仓库已内置 [`.github/workflows/release.yml`](../.github/workflows/release.yml)，
矩阵覆盖 macOS arm64 / macOS x64 / Linux x64 / Windows x64，并在 macOS DMG 步骤
失败时自动回落到 `package_dmg.sh`。核心结构如下：

```yaml
name: release
on:
  push:
    tags: ['v*']
  workflow_dispatch:

jobs:
  build:
    strategy:
      fail-fast: false
      matrix:
        include:
          - { os: macos-latest,   target: aarch64-apple-darwin }
          - { os: macos-13,       target: x86_64-apple-darwin }
          - { os: ubuntu-22.04,   target: x86_64-unknown-linux-gnu }
          - { os: windows-latest, target: x86_64-pc-windows-msvc }
    runs-on: ${{ matrix.os }}
    steps:
      - uses: actions/checkout@v4

      - uses: actions/setup-python@v5
        with: { python-version: '3.12' }
      - uses: actions/setup-node@v4
        with: { node-version: 20, cache: npm, cache-dependency-path: client/package-lock.json }
      - uses: dtolnay/rust-toolchain@stable
        with: { targets: '${{ matrix.target }}' }
      - uses: swatinem/rust-cache@v2
        with: { workspaces: 'client/src-tauri -> target' }

      - name: Linux system deps
        if: startsWith(matrix.os, 'ubuntu')
        run: |
          sudo apt-get update
          sudo apt-get install -y libwebkit2gtk-4.1-dev libappindicator3-dev \
            librsvg2-dev patchelf build-essential curl wget file libssl-dev

      - name: Backend build deps
        run: |
          python -m pip install -U pip wheel
          pip install openai httpx pydantic typer rich aiofiles python-docx \
            eval_type_backport prometheus-client structlog fastapi uvicorn \
            python-multipart beautifulsoup4 aiohttp PyYAML toml psutil \
            PyPDF2 Pillow python-pptx openpyxl pyinstaller

      - name: Freeze backend sidecar (unix)
        if: runner.os != 'Windows'
        run: PYTHON=$(which python) ./client/packaging/build_backend.sh

      - name: Freeze backend sidecar (windows)
        if: runner.os == 'Windows'
        shell: bash
        run: PYTHON=$(which python) SMOKE_PORT=18799 ./client/packaging/build_backend.sh

      - run: npm ci
        working-directory: client

      - uses: tauri-apps/tauri-action@v0
        working-directory: client
        env:
          GITHUB_TOKEN: ${{ secrets.GITHUB_TOKEN }}
          APPLE_SIGNING_IDENTITY: ${{ secrets.APPLE_SIGNING_IDENTITY }}
          APPLE_ID: ${{ secrets.APPLE_ID }}
          APPLE_PASSWORD: ${{ secrets.APPLE_PASSWORD }}
          APPLE_TEAM_ID: ${{ secrets.APPLE_TEAM_ID }}
        with:
          projectPath: client
          args: --target ${{ matrix.target }}
          tagName: ${{ github.ref_name }}
          releaseName: 'Entelechy ${{ github.ref_name }}'
          releaseDraft: true
```

触发方式：

```bash
npm version patch --prefix client   # 或手动改 tauri.conf.json 的 version
git tag v0.1.1 && git push origin v0.1.1
```

> Windows runner 上 `build_backend.sh` 需要 bash（`shell: bash`），
> 脚本已按 `*windows*` triple 自动补 `.exe` 后缀。

---

## 6. 版本与更新

**当前实现（版本提示）**：设置页调用 `GET /version` 取本地版本，再拉
GitHub `releases/latest` 比对，有新版则提示并给出下载链接。零服务端成本。

**升级到静默自动更新**：

1. 生成签名密钥：`npm run tauri signer generate -- -w ~/.tauri/entelechy.key`
2. `tauri.conf.json` 增加：

```json
"plugins": {
  "updater": {
    "active": true,
    "pubkey": "<公钥>",
    "endpoints": ["https://github.com/<org>/<repo>/releases/latest/download/latest.json"]
  }
}
```

3. `Cargo.toml` 加 `tauri-plugin-updater = "2"`，`capabilities` 放行 `updater:default`；
4. CI 环境变量注入 `TAURI_SIGNING_PRIVATE_KEY`，`tauri-action` 会自动产出 `latest.json`。

---

## 7. 发布检查清单

- [ ] `client/src-tauri/tauri.conf.json` 的 `version` 已同步
- [ ] `build_backend.sh` 输出 `SIDECAR_BUILD_OK`
- [ ] `npm run build` 前端零 TS 错误
- [ ] 安装包在**干净机器**（无 Python / 无 Node）双击可启动
- [ ] 关闭所有终端后应用仍正常运行
- [ ] 托盘菜单显示/隐藏/退出正常，退出后无残留 `entelechy-backend` 进程
- [ ] macOS 已公证；Windows 已签名（或已告知用户 SmartScreen 提示）
- [ ] 首次启动 5 秒内 Splash 消失并进入主界面

---

## 8. 故障排查

| 现象 | 原因 | 处理 |
|---|---|---|
| **双击后窗口一闪即退**，日志有 `PluginInitialization("shell", "unknown field 'scope'")` | Tauri v1 写法残留：`tauri.conf.json` 里写了 `plugins.shell.scope` | 删掉该字段，把作用域移到 `capabilities/default.json` 的 `shell:allow-spawn` |
| 启动画面卡住，提示后端连接失败 | sidecar 未打进包 / 命名不含 target triple | 确认 `src-tauri/binaries/entelechy-backend-<triple>` 存在且 `externalBin` 已配置 |
| `ModuleNotFoundError: No module named 'bs4'` 之类 | 该模块是无保护顶层导入但未装进构建环境 | 加进构建 venv，并在 spec 的 `hiddenimports` 里补一条 |
| `failed to run bundle_dmg.sh` | 无 GUI 会话，Finder 脚本失败 | `.app` 已生成，改用 `./client/packaging/package_dmg.sh` |
| macOS 提示"已损坏" | 未签名 + 隔离属性 | 正式签名公证，或临时 `xattr -cr` |
| 端口 18755 被占用 | 其他实例或残留进程 | `ENTELECHY_PORT=18760` 环境变量覆盖 |
| 退出后后端残留 | 极端情况（看门狗被禁用） | 正常退出会双保险回收；确认未设 `ENTELECHY_NO_ORPHAN_WATCHDOG` |
| 看到两个 `entelechy-backend` 进程 | PyInstaller 单文件的 bootloader + 应用进程 | 正常现象，非泄漏 |
| 安装包过大 | 引入了重型可选依赖 | 检查 spec 的 `excludes` 是否被绕过 |

### 验证脚本

```bash
# 一条龙：冻结后端 → 构建 .app → 启动 → 探活 → 强杀 → 检查残留
CLEAN=1 PYTHON=.build-venv/bin/python ./client/packaging/build_backend.sh
(cd client && npm run tauri build -- --bundles app)

APP=client/src-tauri/target/release/bundle/macos/Entelechy.app/Contents/MacOS/entelechy-desktop
"$APP" & PID=$!
sleep 9
curl -s --noproxy '*' http://127.0.0.1:18755/health     # 期望 connected:true
kill -9 $PID; sleep 6
pgrep -fl entelechy-backend || echo "无残留 ✓"
```

> 注意本机若设了 `HTTP_PROXY`，`curl` 会走代理并对未监听端口返回 **502**
> 而不是连接拒绝，容易误判成"后端起来了但报错"。排查时务必加 `--noproxy '*'`。
