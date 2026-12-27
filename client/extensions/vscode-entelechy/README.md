# Entelechy VS Code 扩展

在 VS Code 内直接对话并驱动 **Entelechy 自进化认知智能体**，对标 Codex / Claude Code 的 IDE 集成入口。

## 功能

- **聊天面板**（`Entelechy: 打开聊天面板`）：输入任务 → 后端 `POST /task/stream` SSE 流式渲染回答、工具调用与错误；支持「断开输出」（仅断流，任务仍在后台运行）与「取消任务」（显式取消后端 Run）。
- **持久审批**：工具副作用默认走后端持久审批（不再默认 `auto_confirm=true`）；面板显示审批卡（允许一次 / 拒绝 / 查看 Diff），审批后按 `run_id` + `seq` 继续订阅同一 Run；重开面板会从 `/approvals/pending` 恢复待审批任务。
- **内联 Diff 预览**：审批参数包含文件路径与内容时，可点击「查看 Diff」用 VS Code 原生 diff 视图查看修改前后内容。
- **选中代码派任务**（`Entelechy: 运行选中代码任务`）：自动附带文件路径、相对路径、语言、选区行号、选中代码与 ±12 行上下文，并约定副作用操作等待用户显式确认、复杂改动先给计划。
- **状态检查**（`Entelechy: 检查服务器状态` / 状态栏指示器）：实时显示后端在线状态、LLM 配置就绪与否、后端版本与当前地址。
- **连续会话**：面板内多轮对话复用同一个 `session_id`，上下文连续。

## 前置条件

1. 启动 Entelechy 后端：桌面应用默认 sidecar `http://127.0.0.1:18755`，或 `entelechy serve`（默认 `http://127.0.0.1:8000`）。扩展默认留空自动探测这两个端口。
2. （推荐）在桌面端或 `config.json` 中配置好 LLM API Key——`/health` 会提示 `needs_setup`。

## 使用

1. `npm install`（安装 dev 依赖）→ `npm run compile` 产出 `out/`。
2. 在 VS Code 中：`扩展` 面板 → `…` → `从 VSIX 安装` / `开发主机中加载`（F5 调试）选择本目录。
3. 点击活动栏左侧的 Entelechy 图标，或命令面板运行 `Entelechy: 打开聊天面板`。

## 配置

| 配置项 | 默认值 | 说明 |
|---|---|---|
| `entelechy.serverUrl` | 空（自动探测） | 后端地址；留空或 `auto` 自动探测 `18755`（桌面）与 `8000`（CLI），也可显式填写 |
| `entelechy.project` | `vscode` | 会话项目分组 |
| `entelechy.attachWorkspaceFolder` | `true` | 是否把当前工作区根目录作为 `folder` 传给后端 |

## 架构

```
src/extension.ts  入口：命令注册、状态栏、选中代码上下文组装
src/client.ts     REST/SSE 客户端（/health /version /task /task/stream）
src/panel.ts      WebviewPanel：聊天 UI 与消息协议
media/main.js     Webview 前端（流式渲染、中止、重连）
media/style.css   Webview 样式（跟随 VS Code 主题变量）
media/icon.svg    活动栏图标
```

消息协议（扩展 ↔ Webview）：`send / abort / cancel / approvalDecision / previewDiff / retryConnection / status / approval / approvals / approvalResult / run / runStatus / user / assistant / tool / meta / error / running / idle / aborted`。

Plan 审批延后：复杂改动的计划确认暂不在扩展内单独实现，先以「不默认自动确认 + 工具审批卡 + 委派前约定先给计划」承接；完整 plan 审批 UI 留待后续阶段。

## 打包发布

```bash
npm install -g @vscode/vsce   # 或 npx @vscode/vsce
npm run package               # 生成 entelechy-vscode-1.28.0.vsix
```

## 与后端的安全边界

- 只连本地回环地址（默认 127.0.0.1）；远程设备访问由后端 `X-Device-Token` 机制另行管控，扩展不承载该机制。
- Webview 启用 CSP（`default-src 'none'`），只允许本扩展 media 资源与脚本。
- 任务文本原样传给本地后端；涉及敏感代码请自行判断。
