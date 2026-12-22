# Entelechy Windows 桌面端打包教程

> 适用版本：0.5.67（后续版本步骤相同，产物版本号随源码变化）
> 目标平台：Windows 10/11 x64
> 预计耗时：首次约 20–40 分钟（取决于网络与机器性能），再次构建约 5–10 分钟

本教程教你在 **Windows 真机** 上从零构建 Entelechy 桌面客户端，产出可双击安装的
`*-setup.exe`（NSIS 安装器）与 `*.msi`。产物内嵌 Python 后端（sidecar），**终端用户
无需安装 Python / Node**。

macOS 的打包流程见 `client/BUILD_AND_DISTRIBUTE.md`；本文是 Windows 的完整操作手册。

---

## 1. 构建原理（30 秒看懂）

```
源码（前端 React + 后端 Python + Rust 外壳）
  ├─ vite build        → 前端静态资源 (client/dist)
  ├─ PyInstaller       → 冻结后端为单文件 exe（sidecar）
  └─ cargo build --release → 编译 Tauri 外壳，把上面两者嵌入
                                ↓
                    NSIS 安装器 + MSI + 裸 exe
```

`client/packaging/package_windows.sh` 把以上全部串成一条命令，并内置两道保障：

- **环境自检**：缺 MSVC / rust / Node / PyInstaller 会直接报错提示，不带着残缺环境硬编；
- **版本一致性门禁**：sidecar 冻结后自动校验「源码版本 = 二进制版本」，
  不一致直接构建失败（防止打包进过期代码）。

---

## 2. 前置准备

### 2.1 获取源码

把整个项目文件夹拷贝到 Windows（含未提交的本地改动，无需 git remote）：

- 推荐路径：`C:\dev\Evoagent`（**路径不要包含中文和空格**，否则构建可能报错）
- 确认根目录下存在 `client/packaging/package_windows.sh`、`pyproject.toml`

### 2.2 安装工具（按顺序）

| 工具 | 下载 | 说明 |
|---|---|---|
| Git for Windows | https://git-scm.com | 提供 Git Bash，打包脚本依赖它 |
| Visual Studio Build Tools | https://visualstudio.microsoft.com/downloads/ | 安装器勾选 **「使用 C++ 的桌面开发」**（自带 MSVC + Windows SDK） |
| Rust | https://rustup.rs | 默认选 MSVC 工具链；装完需有 `x86_64-pc-windows-msvc` target |
| Node.js | https://nodejs.org | 装 LTS 版（≥ 18） |
| Python | https://python.org | 3.10–3.12，安装时**勾选 Add to PATH** |

安装完后，在 **Git Bash** 里验证（每行都应有输出）：

```bash
git --version
node -v
npm -v
python --version
rustc -vV | grep host        # 应显示 x86_64-pc-windows-msvc
rustup target list --installed   # 应包含 x86_64-pc-windows-msvc
```

> MSVC 验证：Rust 安装脚本默认会检测 MSVC 链接器。若 `cargo` 后续报找不到 `link.exe`，
> 回到 Build Tools 安装器确认「使用 C++ 的桌面开发」已勾选，然后**重启 Git Bash**。
> Windows 11 已内置 WebView2 Runtime，无需单独安装；Win10 若缺失，安装器会自动引导下载。

---

## 3. 安装依赖

### 3.1 后端依赖 + PyInstaller

在 Git Bash 中执行（建议在项目根目录）：

```bash
cd /c/dev/Evoagent
python -m pip install --upgrade pip wheel
python -m pip install \
  openai httpx pydantic typer rich aiofiles python-docx \
  eval_type_backport prometheus-client structlog fastapi uvicorn \
  python-multipart beautifulsoup4 aiohttp PyYAML toml psutil \
  PyPDF2 Pillow python-pptx openpyxl pyinstaller
```

> 该清单是桌面端后端的最小完整依赖集（与 CI 一致）。装完后可用
> `python -c "import fastapi, uvicorn, openai, bs4; print('deps ok')"` 快速验证。

### 3.2 前端依赖

```bash
cd client
npm install
cd ..
```

> 首次会下载 Tauri CLI 与前端依赖，视网络 2–10 分钟。`npm install` 只需一次，
> 之后再次打包可跳过。

---

## 4. 一键打包

在 Git Bash 中，回到项目根目录执行：

```bash
cd /c/dev/Evoagent
./client/packaging/package_windows.sh
```

脚本流程（每条都会打印进度）：

```
==> 环境自检（MSVC / rust host / Node / PyInstaller）
==> 冻结后端 sidecar（PyInstaller，含 /health 冒烟 + 版本一致性门禁）
==> npm run tauri build（vite 前端 → Rust release 编译 → NSIS/MSI 打包）
==> 收集产物到 client/dist-windows/
==> PACKAGE_WINDOWS_OK
```

**常用变体**：

```bash
CLEAN=0 ./client/packaging/package_windows.sh   # PyInstaller 增量构建（二次打包更快）
```

---

## 5. 产物与验证

### 5.1 产物位置

| 产物 | 路径 | 用途 |
|---|---|---|
| `*-setup.exe` | `client/dist-windows/` | NSIS 安装器，**分发给用户的主产物** |
| `*.msi` | `client/dist-windows/` | MSI 安装包（企业/组策略分发） |
| `Entelechy-portable.exe` | `client/dist-windows/` | 免安装绿色版（可选） |

原始产物在 `client/src-tauri/target/release/bundle/{nsis,msi}/`。

### 5.2 安装与验证

1. 双击 `*-setup.exe`，若出现 **SmartScreen 警告**（未签名）→ 点「更多信息 → 仍要运行」；
2. 安装完成后启动 Entelechy，确认：
   - 应用能正常打开、后端自动启动（无需手动开终端）；
   - 版本号显示 **0.5.67**（或与当前源码一致）。

> 版本一致性已被脚本门禁保证：如果冻结的 sidecar 与源码版本不符，构建会直接失败，
> 不会产出"假版本"的安装包。

---

## 6. 常见问题（FAQ）

| 现象 | 原因与解决 |
|---|---|
| `!! this script targets Windows` | 没用 Git Bash 跑；右键项目目录 →「Git Bash Here」 |
| `!! host triple is ... expected a *-windows-msvc` | Rust 装了 GNU 工具链；`rustup toolchain install stable-msvc` 并设为 default |
| `cargo: link.exe not found` / 链接失败 | MSVC Build Tools 未装全或 PATH 未刷新；重装「使用 C++ 的桌面开发」后**重启 Git Bash** |
| pip 装包慢/超时 | 换国内镜像：`python -m pip install -i https://pypi.tuna.tsinghua.edu.cn/simple <包>` |
| NSIS 下载超时 | Tauri 首次打包会下载 NSIS 工具；重试一次，或确认网络可访问 GitHub Releases |
| `resource path ... doesn't exist` | sidecar 没构建成功；先单独跑 `./client/packaging/build_backend.sh` 看报错 |
| 安装后打开报「无法启动后端」 | 删除旧安装再装新版；确认安装目录无残留旧 sidecar |

---

## 7. 分发说明

- **未签名**：安装包无代码签名证书，首次运行会有 SmartScreen 提示（内测可接受）。
  正式分发建议购买代码签名证书（OV/EV），或在 CI 中配置 `TAURI_SIGNING_PRIVATE_KEY` 自动签名。
- **杀软误报**：PyInstaller 冻结的 exe 偶尔会被部分杀软误报，属已知现象；
  正式发布可考虑加白名单或换用 Nuitka 等替代方案。
- **自动更新**：当前版本无内置更新器；后续可接入 Tauri Updater 或
  GitHub Releases + 版本检查（见 `client/BUILD_AND_DISTRIBUTE.md` 规划）。

---

*配套参考：`client/packaging/package_windows.sh`、`client/packaging/build_backend.sh`、
`client/src-tauri/tauri.conf.json`（bundle.targets）、`client/BUILD_AND_DISTRIBUTE.md`。*
