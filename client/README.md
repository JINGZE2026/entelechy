# Entelechy 桌面客户端

Entelechy 自进化智能体的正式桌面应用。**双击图标即可运行——不需要终端，不需要预装
Python 或 Node**：后端被冻结成单文件可执行程序内嵌在安装包里，由原生外壳自动拉起与回收。

技术栈：**Tauri v2（Rust）+ React 18 + TypeScript + Vite**，后端为 **FastAPI + PyInstaller**。

---

## 快速开始（终端用户）

1. 下载对应平台安装包：
   - macOS Apple Silicon → `Entelechy_x.y.z_aarch64.dmg`
   - macOS Intel → `Entelechy_x.y.z_x64.dmg`
   - Windows → `Entelechy_x.y.z_x64-setup.exe`
   - Linux → `.AppImage` 或 `.deb`
2. 安装后双击启动。首屏是启动画面，后端就绪后自动进入主界面（通常 2–5 秒）。
3. 首次使用请在 **设置 → 模型** 里选择服务商与模型，并配置 API Key。

> macOS 若提示"已损坏，无法打开"，说明安装包未做公证。执行一次：
> `xattr -cr /Applications/Entelechy.app`

---

## 功能

**对话**
- 多轮会话，SSE 流式输出，逐字呈现
- 随时**中断**生成，保留已输出内容，一键**重试**
- Markdown 渲染 + 代码高亮

**智能体可观测**
- ReAct 循环可视化：思考 → 工具调用 → 观察结果，可展开查看入参与耗时
- 右侧状态面板：运行配置、工具清单（按分类）、技能成功率、Token 与费用

**会话管理**
- 左栏会话列表与历史，点击即载入
- 导出会话为 Markdown / JSON

**项目与文件**
- 内置文件浏览器：目录树、读取、编辑、保存
- 保存前展示行级 **diff** 对比（自实现 LCS，无第三方依赖）

**配置与体验**
- 设置页：服务商 / 模型切换、主题、快捷键一览、版本与更新检查
- 深浅双主题，配置持久化到 `~/.config/entelechy/config.json`
- 命令面板 `⌘K`，系统托盘常驻（显示 / 隐藏 / 退出）

---

## 快捷键

| 快捷键 | 功能 |
|---|---|
| `⌘K` / `Ctrl+K` | 全局唤起 / 隐藏窗口（应用未聚焦时也生效） |
| `⌘K` / `Ctrl+K`（窗口内） | 打开命令面板 |
| `Enter` | 发送 |
| `Shift+Enter` | 换行 |
| `Esc` | 中断生成 / 关闭当前面板 |

---

## 文档

| 文档 | 内容 |
|---|---|
| [ARCHITECTURE.md](./ARCHITECTURE.md) | 三层进程模型、启动时序、目录结构、API 面、安全边界与已知取舍 |
| [BUILD_AND_DISTRIBUTE.md](./BUILD_AND_DISTRIBUTE.md) | 环境准备、后端冻结、三平台打包、签名公证、CI、故障排查 |

---

## 开发者：本地运行

### 方式 A：完整桌面开发模式（推荐）

```bash
cd client
npm install
npm run tauri dev
```

外壳会按 **sidecar → `entelechy serve` → `python3 -m uvicorn`** 三级回退拉起后端，
所以开发机只要装了 `entelechy` 包，无需先冻结 sidecar。

### 方式 B：纯 Web 预览（不需要 Rust）

```bash
# 终端 1：手动起后端
python -m uvicorn entelechy.api_server:create_app --factory --host 127.0.0.1 --port 8000

# 终端 2：起前端
cd client && npm install && npm run dev   # http://localhost:1420
```

浏览器模式下顶栏可手动填写后端地址。

### 方式 C：完整打包验证

```bash
# 1. 冻结后端（约 25 秒）
PYTHON=<venv>/bin/python ./client/packaging/build_backend.sh

# 2. 打包桌面应用
cd client && npm run tauri build
```

细节见 [BUILD_AND_DISTRIBUTE.md](./BUILD_AND_DISTRIBUTE.md)。

---

## 目录结构

```
client/
├── src/                    # React 前端
│   ├── App.tsx             #   顶层状态编排
│   ├── api.ts              #   HTTP/SSE 封装 + Tauri 环境探测
│   ├── lib/                #   图标 / Markdown / 工具函数
│   └── components/         #   Splash / TopBar / Sidebar / ChatPanel /
│                           #   ToolCallCard / StatusPanel / FileBrowser /
│                           #   DiffView / SettingsPanel / CommandPalette / Toast
├── src-tauri/              # Rust 原生外壳
│   ├── src/lib.rs          #   sidecar 生命周期 / 看门狗 / 托盘 / 快捷键
│   ├── capabilities/       #   权限白名单
│   ├── icons/              #   全平台图标
│   └── binaries/           #   sidecar 产物（构建生成，git 忽略）
└── packaging/              # 后端冻结与分发脚本
    ├── backend_entry.py
    ├── entelechy-backend.spec
    ├── build_backend.sh
    └── package_dmg.sh
```

---

## 后端 API（供二次开发）

| 用途 | 方法 & 路径 |
|---|---|
| 健康检查 | `GET /health`（**恒返回 200**，状态见 body 的 `status` / `connected`） |
| 版本 | `GET /version` |
| 流式任务（带轨迹） | `POST /task/stream` |
| 对话 | `POST /chat`（`stream=true` 走 SSE） |
| 会话列表 / 详情 | `GET /history` · `GET /sessions/{id}` |
| 会话导出 | `GET /session/export?session_id=&format=md\|json` |
| 工具 / 技能 / 费用 | `GET /tools` · `GET /skills` · `GET /cost` |
| 模型 | `GET /models` · `POST /model` |
| 配置持久化 | `POST /config/save` |
| 文件系统 | `GET /fs/tree` · `GET /fs/read` · `POST /fs/write` |

SSE 帧：`data: {"type":"...","content":"...","tool":"...","arguments":{...},"cached":bool}\n\n`

---

## 已知限制

- 后端仅监听 `127.0.0.1` 且**无鉴权**，属单机应用设计，切勿暴露公网。
- 桌面版 sidecar 未内置 `pandas / matplotlib / playwright / sentence_transformers`
  等重型可选依赖（体积考量），相关工具在桌面版降级；源码运行模式不受影响。
- 端口固定 `18755`，冲突时用环境变量 `ENTELECHY_PORT` 覆盖。
- 自动更新目前为"版本提示 + 手动下载"，静默更新的接入方式见分发文档第 6 节。
