# 桌面平台支持（Windows / Linux GA）

自 1.29.0 起，Windows 与 Linux 桌面构建进入 **GA（正式支持）**：每个 `v*` 标签都会由 `.github/workflows/release.yml` 在对应原生 runner 上构建、测试并上传安装包。

## 支持矩阵

| 平台 | 架构 | 产物 | 状态 | 自动更新 |
| --- | --- | --- | --- | --- |
| macOS 11+ | Apple Silicon (arm64) | `.app` / `.dmg` | 正式支持（ad-hoc 签名） | 支持（需 1.29.0+） |
| macOS 11+ | Intel (x86_64) | `.app` / `.dmg` | 正式支持（ad-hoc 签名） | 支持（需 1.29.0+） |
| Windows 10/11 | x64 | NSIS `*-setup.exe` / `.msi` | **GA** | 支持（NSIS 安装器） |
| Linux (Debian/Ubuntu 22.04+) | x64 | `.deb` | **GA** | 手动覆盖安装（见下） |

## Windows

- 安装包：优先使用 `Entelechy_<version>_x64-setup.exe`（NSIS，按机器安装）；企业分发可用 `.msi`。
- 运行依赖：Windows 10/11 自带或自动安装 WebView2 Runtime；首次启动会解压内置 Python sidecar，无需单独安装 Python/Node。
- 代码签名：当前未购买代码签名证书，SmartScreen 可能提示“未知发布者”，选择“仍要运行”即可；这不影响更新包 Minisign 验签。
- 界面自动化依赖 `pyautogui` / PowerShell 原生能力，首次使用屏幕/键鼠工具时按系统提示授权。
- 沙箱：Windows 使用受限子进程 + 环境白名单执行本地插件与代码工具；不提供 macOS Seatbelt / Linux bwrap 同级内核隔离（详见安全说明）。

## Linux

- 安装包：`Entelechy_<version>_amd64.deb`（Ubuntu 22.04 / Debian 12 构建，glibc 2.35+）。
- 安装：

  ```bash
  sudo apt install ./Entelechy_1.29.0_amd64.deb
  ```

- 运行依赖（`apt` 会自动解析声明依赖，手动环境可确认）：

  ```bash
  sudo apt install libwebkit2gtk-4.1-0 libgtk-3-0 libayatana-appindicator3-1 \
    librsvg2-2 bubblewrap libssl3
  ```

- 沙箱：检测到 `bubblewrap` 时，代码/终端/插件工具在 bwrap 文件系统与网络限制下运行；缺失时降级并显式报告隔离完整性。
- 自动更新：Tauri updater 在 Linux 上以 AppImage 为主要更新载体；本仓库 CI 为保证确定性仅产出 `deb`（AppImage 打包依赖在线下载 linuxdeploy，曾出现 503）。因此 Linux 用户通过发布页重新下载 `deb` 覆盖安装；后续可恢复 AppImage 构建以启用应用内更新。
- 托盘：依赖 AppIndicator 支持；无 AppIndicator 的精简桌面环境可继续使用窗口与快捷启动。

## 构建与验证

CI 中每个平台都会执行：

1. 安装后端与构建依赖、编译 VS Code 扩展；
2. Linux runner 运行完整 `pytest -q`；
3. PyInstaller 冻结 sidecar；
4. `tsc --noEmit`、`npm test`；
5. `tauri build --target <triple> --bundles <bundles>`，产出签名更新包与 `latest.json`。

本地验证对应平台构建：

```bash
# Windows (x64)
cd client && npm run tauri build -- --target x86_64-pc-windows-msvc --bundles nsis,msi

# Linux (x64)
cd client && npm run tauri build -- --target x86_64-unknown-linux-gnu --bundles deb
```

需要预先完成 `client/packaging/build_backend.sh` 以生成 `src-tauri/backend/` sidecar。

## 已知限制

- 未配置 Apple Developer / Windows Authenticode 付费签名；macOS 首次打开需右键“打开”，Windows 可能触发 SmartScreen 提示。
- Linux 仅 `deb`；AppImage、ARM64 Linux、Windows ARM64 尚未提供。
- 更新通道依赖 GitHub Releases 可访问性；离线环境可关闭检查或手动安装新包。
