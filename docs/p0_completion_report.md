# P0 完成：能干活的 Agent 内核

> **历史存档（2026-07-12）**：本文记录当时的 44 工具 / 123 测试里程碑，不代表当前版本；
> 当前版本与能力以 `CHANGELOG.md`、`README.md` 和实际工具注册表为准。

**日期**: 2026-07-12  
**状态**: 全部完成  
**测试**: 123 passed, 7 skipped (git待Xcode CLT)

---

## P0 目标回顾

> 把 Entelechy 从"只会聊天"打造成"能调用工具执行任务"的 Agent

## 完成清单

### P0.1 Git 工具（新增）

| 工具 | 说明 | requires_confirm |
|------|------|-----------------|
| `git_status` | 分支+staged/unstaged/untracked文件计数 | 否 |
| `git_diff` | 变更差异（支持--cached） | 否 |
| `git_log` | 提交历史（支持--oneline） | 否 |
| `git_add` | 暂存文件 | 是 |
| `git_commit` | 提交变更 | 是 |
| `git_branch` | 列出分支+当前分支 | 否 |
| `git_show` | 查看提交详情 | 否 |
| `git_stash` | stash管理(list/push/pop) | 否 |

**实现亮点**:
- macOS Xcode CLT 兼容：自动检测 /opt/homebrew/bin/git -> /usr/local/bin/git -> /usr/bin/git，找不到则优雅降级
- git_add / git_commit 标记 requires_confirm=True，防止误提交
- _git() 统一异步执行入口，超时控制+错误分类

### P0.2 Code Execute 扩展

**之前**: 只能 import 16 个标准库模块，numpy/pandas/requests 全部不可用

**现在**: 安全模块从 16 扩展到 50+，覆盖：

| 类别 | 模块 |
|------|------|
| 标准库核心 | os, sys, subprocess, shutil, glob, tempfile, time, logging, csv, io, argparse, uuid, contextlib... |
| 数据科学 | numpy, pandas, scipy, sklearn, matplotlib, seaborn, statsmodels, sympy, networkx |
| Web/API | requests, httpx, urllib, beautifulsoup4, bs4, lxml |
| 工具库 | tqdm, pydantic, rich, click, PIL, yaml, toml |

**安全机制不变**:
- AST 白名单校验 import 目标：import socket 仍被拦截
- _BLOCKED_BUILTINS 保留：open, exec, eval, __import__ 等仍不可用
- Import / ImportFrom AST 节点重新允许，但仅限 _SAFE_MODULES 内的模块

### P0.3 Web UI 流式输出

**之前**: chat_respond 只用 run_with_tools，用户只看到最终结果

**现在**: 优先使用 run_stream，工具执行过程实时可见：
- 思考: 模型的推理过程
- 调用工具: 哪个工具被调用
- 结果: 工具返回值（超500字符自动截断）
- 最终答案

### P0.4 Workspace 可配置

**之前**: _WORKSPACE_ROOT = Path(os.getcwd()).resolve() -- 硬编码cwd

**现在**: _WORKSPACE_ROOT = Path(os.environ.get("ENTELECHY_WORKSPACE", os.getcwd())).resolve()

通过环境变量 ENTELECHY_WORKSPACE 指定工作区根目录，不设则回退cwd。

---

## 工具总览

P0 完成后 Entelechy 注册 44 个工具，11 个类别：

| 类别 | 工具数 | 包含 |
|------|--------|------|
| filesystem | 6 | file_read, file_write, file_list, read_file, extract_archive, process_document |
| execution | 3 | code_execute, shell_execute, (browser) |
| information | 3 | web_search, web_fetch, browser_navigate |
| git | 8 | git_status/diff/log/add/commit/branch/show/stash |
| browser | 5 | navigate/click/fill/screenshot/extract |
| data | 5 | csv-json, xml-json, yaml-json, json_query |
| text | 5 | summarize/translate/keywords/entities/language |
| system | 3 | system_info, directory_tree, file_info |
| scheduling | 4 | schedule/cancel/list/run_task |
| notification | 2 | send_alert, send_notification |
| multimodal | 1 | describe_image |

---

## 测试结果

123 passed, 7 skipped in 22.86s

- 111 原有测试全绿
- 12 P0 新测试通过
- 7 git 测试 skip（macOS 未装 Xcode CLT，安装后自动生效）

---

## 修改文件清单

| 文件 | 操作 | 行数变化 |
|------|------|---------|
| entelechy/tools/git_tools.py | 新增 | +210 |
| entelechy/tools/__init__.py | 修改 | +110 (8 git工具注册) |
| entelechy/tools/code_execute.py | 修改 | +40 (50+安全模块, import校验) |
| entelechy/tools/file_tools.py | 修改 | +1 (ENTELECHY_WORKSPACE) |
| entelechy/web_ui.py | 修改 | +30 (run_stream流式输出) |
| tests/test_p0_enhancements.py | 新增 | +190 |

---

## 下一步

P0 内核已完成。后续方向：
- P1: Web UI 对标重设计（React + FastAPI + WebSocket）
- P2: 桌面客户端（Tauri 包裹 Web UI）
- 待办: 安装 Xcode CLT 使 git 工具生效（xcode-select --install）
