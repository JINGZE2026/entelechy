# Entelechy Desktop — 架构说明

> 本文档描述 Entelechy 桌面客户端的整体架构、目录结构、进程模型与数据流。
> 打包与分发流程见 [BUILD_AND_DISTRIBUTE.md](./BUILD_AND_DISTRIBUTE.md)。

---

## 1. 设计目标

| 目标 | 落地方式 |
|---|---|
| 双击即用，不依赖终端 | Tauri 原生外壳 + PyInstaller 冻结的后端 sidecar，随应用一同分发 |
| 关闭终端不影响运行 | 后端由应用进程树托管，非终端子进程；应用退出时统一回收 |
| 长期可维护 | 前端 / 外壳 / 后端三层解耦，各自可独立构建与替换 |
| 跨平台 | macOS 本地构建 + GitHub Actions 产出 Windows / Linux 安装包 |

---

## 2. 三层进程模型

```
┌──────────────────────────────────────────────────────────────┐
│  Entelechy.app  (单一进程树，双击启动)                        │
│                                                              │
│  ┌────────────────────────┐      ┌────────────────────────┐  │
│  │  Tauri Shell (Rust)    │      │  WebView (系统内置)     │  │
│  │  ─────────────────────  │      │  ────────────────────  │  │
│  │  • 窗口 / 托盘 / 快捷键 │◀────▶│  React + TypeScript UI │  │
│  │  • sidecar 生命周期     │ IPC  │  (Vite 打包为静态资源) │  │
│  │  • 崩溃看门狗           │ event│                        │  │
│  └───────────┬────────────┘      └───────────┬────────────┘  │
│              │ spawn / kill                  │ HTTP + SSE     │
│              ▼                               ▼                │
│  ┌──────────────────────────────────────────────────────────┐│
│  │  entelechy-backend  (PyInstaller 单文件，127.0.0.1:18755)││
│  │  FastAPI + Uvicorn + Entelechy Agent 内核                 ││
│  └──────────────────────────────────────────────────────────┘│
└──────────────────────────────────────────────────────────────┘
```

三者关系：

- **Tauri Shell** 是唯一的 OS 级进程入口，负责窗口、托盘、全局快捷键，并作为**父进程**托管后端。
- **WebView** 只做渲染与交互，不直接管理进程；后端地址由 Shell 通过事件下发。
- **Backend sidecar** 是冻结后的 Python 可执行文件，仅监听回环地址，不对外暴露端口。

---

## 3. 启动时序

```
用户双击图标
   │
   ├─▶ Tauri setup()
   │      ├─ spawn_backend()  三级回退：
   │      │    ① 内置 sidecar  entelechy-backend --port 18755   ← 正式安装包走这条
   │      │    ② 系统命令      entelechy serve --port 18755      ← 开发机已装包
   │      │    ③ 解释器兜底    python3 -m uvicorn ... --port     ← 源码调试
   │      └─ 异步 wait_for_backend(18755, timeout)
   │
   ├─▶ WebView 加载 → 渲染 <Splash />（启动画面，显示连接进度）
   │
   ├─▶ 后端 /health 返回 200
   │      └─ Shell emit "backend-ready" { url: "http://127.0.0.1:18755" }
   │
   └─▶ 前端收到事件 → setApiBase(url) → 关闭 Splash → 进入主界面
          若超时 → emit "backend-error" → Splash 显示错误与重试入口
```

**崩溃自愈**：Shell 每 10 秒探测一次端口，若后端异常退出则自动重启并重新广播地址。

**退出回收（双保险）**：

1. *Rust 侧*——`RunEvent::ExitRequested` / `RunEvent::Exit` 与托盘"退出"都调用
   `shutdown_backend()`，取出 `AppState.backend` 中的 `CommandChild` 并 kill。
   托盘退出走 `app.exit(0)` 而非 `std::process::exit(0)`，否则会跳过整个清理链路。
2. *Python 侧*——Shell 启动 sidecar 时传入 `--supervisor-pid <自身PID>`；
   sidecar 内部开一个看门狗线程，每 3 秒检查该 PID 是否还存在，消失即 `os._exit(0)`。

第二层是必需的：若 Shell 被 `kill -9`，它根本没有机会回收子进程。
实测 `kill -9` 主进程后，后端在 6 秒内自行退出，端口干净释放。

> PyInstaller 单文件模式下会出现**两个** `entelechy-backend` 进程
> （bootloader + 真实应用），这是正常现象。看门狗会用 `psutil` 向上跳过
> bootloader，定位到真正的监管进程。

---

## 4. 目录结构

```
Evoagent/
├── entelechy/                     # ← Python 智能体内核（后端，被 sidecar 冻结打包）
│   ├── api_server.py              #   FastAPI 应用工厂 create_app()
│   ├── core/                      #   ReAct 循环、执行器、沙箱
│   ├── memory/                    #   五层记忆
│   ├── evolution/                 #   三引擎自进化
│   ├── tools/                     #   工具注册表
│   └── skills/builtin/*/SKILL.md  #   内置技能（作为 data files 打包）
│
└── client/                        # ← 桌面客户端
    ├── index.html                 #   Vite 入口
    ├── package.json               #   前端依赖与脚本
    ├── vite.config.ts
    ├── tsconfig.json
    │
    ├── src/                       # ── 前端（React + TS）
    │   ├── main.tsx               #   挂载点
    │   ├── App.tsx                #   顶层状态编排：会话、连接、主题、面板开关
    │   ├── api.ts                 #   后端 HTTP/SSE 封装 + Tauri 环境探测
    │   ├── types.ts               #   共享类型
    │   ├── styles.css             #   设计系统（双主题 CSS 变量 + 全局样式）
    │   ├── lib/
    │   │   ├── icons.tsx          #   SVG 图标集
    │   │   ├── markdown.tsx       #   Markdown 渲染 + 代码高亮
    │   │   └── util.ts            #   工具函数
    │   └── components/
    │       ├── Splash.tsx         #   启动画面
    │       ├── TopBar.tsx         #   顶栏：文件 / 侧栏 / 设置 / 主题
    │       ├── Sidebar.tsx        #   会话列表与历史
    │       ├── ChatPanel.tsx      #   多轮对话区（流式、中断、重试）
    │       ├── ToolCallCard.tsx   #   工具调用可视化
    │       ├── StatusPanel.tsx    #   运行状态 / 轨迹
    │       ├── FileBrowser.tsx    #   项目文件浏览与编辑
    │       ├── DiffView.tsx       #   行级 diff（内置 LCS，无外部依赖）
    │       ├── SettingsPanel.tsx  #   模型/参数/主题/快捷键/版本
    │       ├── CommandPalette.tsx #   命令面板（⌘K）
    │       └── Toast.tsx          #   全局提示
    │
    ├── src-tauri/                 # ── 原生外壳（Rust）
    │   ├── Cargo.toml             #   tauri v2 + shell / global-shortcut 插件
    │   ├── build.rs
    │   ├── tauri.conf.json        #   窗口、托盘、externalBin、bundle 目标
    │   ├── capabilities/
    │   │   └── default.json       #   权限白名单（shell / 快捷键 / 窗口控制）
    │   ├── icons/                 #   全平台图标（icns / ico / png / Store Logo）
    │   ├── binaries/              #   sidecar 落地目录（构建产物，git 忽略）
    │   │   └── entelechy-backend-<target-triple>
    │   └── src/
    │       ├── main.rs
    │       └── lib.rs             #   sidecar 生命周期、看门狗、托盘、快捷键
    │
    ├── packaging/                 # ── 后端冻结打包
    │   ├── backend_entry.py       #   sidecar 入口（--port / --supervisor-pid / 孤儿看门狗）
    │   ├── entelechy-backend.spec #   PyInstaller 配置（datas / hiddenimports / excludes）
    │   ├── build_backend.sh       #   一键构建 + 按 target triple 命名 + 冒烟测试
    │   └── package_dmg.sh         #   无 GUI 依赖的 DMG 打包（hdiutil，绕开 Finder）
    │
    ├── ARCHITECTURE.md            #   本文档
    ├── BUILD_AND_DISTRIBUTE.md    #   打包与分发
    └── README.md                  #   快速上手
```

---

## 5. 后端 API 面

前端只依赖以下接口，后端可独立演进：

| 方法 | 路径 | 用途 |
|---|---|---|
| GET | `/health` | 健康探测。**始终返回 200**，状态写在 body 的 `status` / `connected` 字段 |
| GET | `/version` | 应用与 API 版本，用于版本提示 |
| POST | `/chat` | 单轮/多轮对话，`stream=true` 时走 SSE |
| GET | `/sessions` `/session/{id}` | 会话列表与历史 |
| GET | `/session/export` | 导出会话（`format=md \| json`） |
| GET | `/tools` | 工具清单，用于工具调用可视化 |
| GET | `/models` · POST `/model` | 模型列表与切换 |
| POST | `/config/save` | 配置持久化到 `~/.config/entelechy/config.json` |
| GET | `/fs/tree` | 目录树（跳过 `.git`/`node_modules`/`__pycache__` 等） |
| GET | `/fs/read` · POST `/fs/write` | 文件读写（带截断与语言推断） |
| POST | `/upload` | 文件上传（多模态解析） |

> **`/health` 始终 200 是刻意设计**：早期版本在 `llm.api_key` 为空时返回 503，
> 前端把任何非 2xx 当作"后端未连接"，导致密钥改用环境变量注入后出现误报。
> 现在健康度细节放在 body 里，连通性与配置完整性被拆成两个正交概念。

---

## 6. 前后端数据流

```
用户输入
  │
  ├─ ChatPanel → api.chatStream(message, sessionId, signal)
  │                 └─ fetch POST /chat  (stream=true, AbortSignal 支持中断)
  │
  ├─ SSE 事件流
  │     ├─ token      → 增量渲染到消息气泡
  │     ├─ tool_call  → 生成 ToolCallCard（参数 / 结果 / 耗时）
  │     ├─ trace      → 更新 StatusPanel 轨迹
  │     └─ done       → 落地消息，刷新会话列表
  │
  └─ 中断：AbortController.abort() → 保留已生成内容 → 显示"重试"按钮
```

**配置持久化**：SettingsPanel 修改 → `POST /config/save` → 写入
`~/.config/entelechy/config.json` → 下次启动后端自动读取。API Key 不落盘到仓库，
支持通过环境变量注入。

**主题**：`data-theme="light|dark"` 挂在 `<html>` 上，CSS 变量整体切换，
选择存于 `localStorage`，与系统主题解耦（用户显式选择优先）。

---

## 7. 安全边界

- 后端 **仅绑定 `127.0.0.1`**，不监听 `0.0.0.0`，外部网络无法访问。
- Tauri `capabilities/default.json` 采用白名单：只放行 `shell` sidecar 调用、
  全局快捷键与窗口显示/隐藏/聚焦，未开放任意命令执行。
- 可执行对象通过 capability 里的 `shell:allow-spawn` 作用域精确限定为
  `entelechy-backend` sidecar 与两个开发期回退命令，避免前端注入任意 shell：

  ```json
  {
    "identifier": "shell:allow-spawn",
    "allow": [
      { "name": "entelechy-backend", "sidecar": true, "args": true },
      { "name": "entelechy", "cmd": "entelechy", "args": true },
      { "name": "python3", "cmd": "python3", "args": true }
    ]
  }
  ```

  > ⚠️ **Tauri v2 迁移坑**：作用域**不能**写在 `tauri.conf.json` 的
  > `plugins.shell.scope`（那是 v1 写法）。v2 里 `plugins.shell` 只认 `open`
  > 字段，写了 `scope` 会在**运行时**（不是编译期）抛
  > `PluginInitialization("shell", "unknown field 'scope', expected 'open'")`
  > 并 panic——表现为双击后窗口一闪即退。作用域必须放进 capabilities。
- 代码执行类工具仍走 `entelechy/core/sandbox.py` 的 Docker / subprocess 双级沙箱。

---

## 8. 已知取舍

| 取舍 | 原因 | 影响 |
|---|---|---|
| sidecar 不打包 `pandas` / `matplotlib` / `playwright` / `sentence_transformers` | 体积（合计 200MB+） | 相关工具在桌面版降级；这些依赖在源码运行模式下仍可用 |
| 不打包 `gradio`（`entelechy/web_ui.py`） | 桌面 UI 已替代 Web UI | `web_ui.py` 从 sidecar 中显式排除 |
| 端口固定 18755（可用 `ENTELECHY_PORT` 覆盖） | 简化前后端握手 | 端口冲突时需手动指定环境变量 |
| macOS 构建为宿主架构（arm64） | 本地构建机为 Apple Silicon | Intel Mac 需 CI 上单独产出 x86_64 包或用 universal 目标 |
