# 桌面自动更新通道（Tauri Updater）

Entelechy 1.29.0 起，桌面客户端接入 Tauri v2 官方 `tauri-plugin-updater`，通过 GitHub Releases 上签名的 `latest.json` 分发更新。

## 安全模型

- **默认不上传任何信息**；检查更新只向 `https://github.com/JINGZE2026/entelechy/releases/latest/download/latest.json` 发起只读请求。
- **更新包必须通过 Minisign 公钥验签**，公钥固化在 `client/src-tauri/tauri.conf.json` 的 `plugins.updater.pubkey`；验签失败会中止安装。
- 更新包签名与 Apple Developer / Windows 代码签名相互独立。Apple 签名仍按既定决策保持 ad-hoc / unsigned。
- 发布签名私钥只保存在本机 `~/.config/entelechy/updater.key`（权限 `0600`）或 GitHub Actions Secret 中，**绝不提交到仓库**。

## 密钥与 CI 配置

1. 生成密钥（仅首次；已有密钥时不要覆盖）：

   ```bash
   npx tauri signer generate --ci -w ~/.config/entelechy/updater.key
   ```

   将 `~/.config/entelechy/updater.key.pub` 的内容写入 `tauri.conf.json` 的 `plugins.updater.pubkey`。

2. 把私钥配置到仓库 Secrets（`JINGZE2026/entelechy`）：

   ```bash
   gh secret set TAURI_SIGNING_PRIVATE_KEY --repo JINGZE2026/entelechy < ~/.config/entelechy/updater.key
   ```

   如密钥设置了密码，再设置 `TAURI_SIGNING_PRIVATE_KEY_PASSWORD`。

3. 触发 `.github/workflows/release.yml`（推送 `v*` 标签或手动运行）。`tauri-action` 会：

   - 为 macOS（`.app.tar.gz`）、Windows（NSIS）生成签名更新包与 `.sig`；
   - 生成/合并 `latest.json` 并附加到 Release（`includeUpdaterJson: true`）；
   - 将安装包与更新产物作为 Actions artifact 上传。

4. **发布**该 Draft Release。`/releases/latest/download/latest.json` 只对已发布（非草稿/非预发布）的最新版本生效。

## 本地发布

`scripts/release.sh` 会自动使用 `TAURI_SIGNING_PRIVATE_KEY_PATH`（默认 `~/.config/entelechy/updater.key`）签名更新产物。缺少密钥时会明确报错，避免产出无法被客户端验签的包。

## 客户端行为

- 设置 → 服务与高级 → 关于 → 检查更新：优先调用原生命令 `check_native_update`。
- 发现新版本时显示“立即更新”，调用 `install_native_update` 下载、验签、安装并自动重启（Windows 由 NSIS 安装器接管重启）。
- 原生 updater 不可用（例如开发模式或旧构建）时回退到 GitHub Releases API 只读查询，此时仅提示前往发布页手动下载。
- 从 1.28.0 及更早版本升级到 1.29.0 需要首次手动安装；之后可在应用内完成更新。
- Linux 的 `deb` 包按系统包管理器方式安装，当前自动更新通道以 macOS / Windows 为主；Linux 用户可通过发布页下载新 `deb` 覆盖安装。

## 故障排查

| 现象 | 可能原因 | 处理 |
| --- | --- | --- |
| 检查更新提示离线/失败 | Release 仍是 Draft，或仓库/网络不可达 | 发布 Release 后重试；确认 `latest.json` 可公开访问 |
| 更新安装失败（签名错误） | 构建使用私钥与客户端公钥不匹配 | 重新用当前 `updater.key` 构建并上传 Secret |
| CI 打包失败提示缺少私钥 | 未配置 `TAURI_SIGNING_PRIVATE_KEY` | 按上文步骤设置 Secret |
| 本地 `release.sh` 报缺少 updater key | `~/.config/entelechy/updater.key` 不存在 | 生成密钥并同步公钥与 Secret |
