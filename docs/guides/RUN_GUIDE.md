# Entelechy 本地运行指南

> 本文档指导你在本地 macOS / Linux / Windows 电脑上从零运行 Entelechy CLI。

---

## 一、环境要求

| 项 | 要求 |
|------|------|
| Python | 3.9 或更高（项目使用 `str \| None` 等新语法，已通过 `eval_type_backport` 兼容 Python 3.9） |
| 网络 | 需联网访问 LLM API（本地模型除外） |
| 磁盘 | 约 200MB 空间（依赖 + 运行时数据） |

验证 Python 版本：

```bash
python3 --version
# 应输出 Python 3.9.x 或更高
```

---

## 二、一行安装（推荐）

### 2.1 从源码安装

```bash
git clone https://github.com/entelechy-ai/entelechy.git
cd entelechy                    # 必须进入项目根目录（包含 pyproject.toml 的目录）
python3 -m pip install -e .
```

> ⚠️ **重要**：必须在项目**根目录**（包含 `pyproject.toml` 的目录）运行 `pip install -e .`，不能进入 `entelechy/` 子目录。
>
> `-e .` 表示「可编辑安装」——修改代码后无需重新安装即可生效。正式发布后可直接 `pip install entelechy`。

### 2.2 添加到 PATH（macOS / Linux）

安装后，如果终端提示 `entelechy` 不在 PATH 中，请添加：

```bash
# 临时（当前终端）
export PATH="$PATH:$HOME/Library/Python/3.9/bin"

# 永久（添加到 ~/.zshrc 或 ~/.bashrc）
echo 'export PATH="$PATH:$HOME/Library/Python/3.9/bin"' >> ~/.zshrc
source ~/.zshrc
```

> 路径中的 `3.9` 替换为你的 Python 版本号。Windows 用户通常无需手动配置 PATH。

### 2.3 验证安装

```bash
entelechy --help
```

应输出：

```
Usage: entelechy [OPTIONS] COMMAND [ARGS]...

Entelechy - Self-Evolving AI CLI

Commands:
  chat     Interactive chat with rich TUI.
  skills   List all skills with metadata table.
  reflect  View reflection logs.
  evolve   Trigger evolution cycle manually.
  config   Show current configuration.
  setup    Run the interactive first-time setup wizard.
  about    显示 Entelechy 的完整品牌档案。
```

---

## 三、交互式配置向导（首次运行）

Entelechy 首次运行会自动检测并引导你配置大模型。支持 **国内外 8 大模型提供商**：

| 编号 | 提供商 | 代表模型 |
|------|--------|---------|
| 1 | 🌐 OpenAI | GPT-4o, GPT-4o-mini |
| 2 | 🌙 Kimi / Moonshot | moonshot-v1-8k, -32k, -128k |
| 3 | 💎 Anthropic / Claude | claude-3-5-sonnet, claude-3-opus |
| 4 | 🔥 DeepSeek | deepseek-chat, deepseek-reasoner |
| 5 | ✨ 通义千问 (Qwen) | qwen-max, qwen-plus, qwen-turbo |
| 6 | 🧠 智谱 AI (GLM) | glm-4, glm-4-flash, glm-4-air |
| 7 | 🎭 **MiniMax** | MiniMax-M3, MiniMax-M2.7, MiniMax-M2.5 |
| 8 | 🫘 **豆包 (火山引擎)** | doubao-seed-2-1-pro, doubao-seed-1-8 |
| 9 | ☁️ Azure OpenAI | gpt-4o, gpt-4-turbo |
| 10 | 🏠 Local / Ollama | llama3, qwen2, mistral, phi4 |

### 方式 A：首次运行自动引导

```bash
entelechy chat
```

如果检测到没有配置，会自动弹出向导：

```
╭────────────────────────────────── 配置提示 ──────────────────────────────────╮
│ ⚠️ 首次运行检测到！                                                          │
│ Entelechy 需要配置大模型连接才能工作。                                       │
╰──────────────────────────────────────────────────────────────────────────────╯
是否立即运行配置向导? [y/n] (y): 
```

### 方式 B：手动运行配置向导

```bash
entelechy setup
```

向导流程（3 步）：

```
🧬 欢迎配置 Entelechy — 自进化 AI 智能体

Step 1/3: 选择模型提供商
  [1] 🌐 OpenAI
  [2] 🌙 Kimi (Moonshot)
  [3] 💎 Anthropic (Claude)
  ...
  请选择: 2

Step 2/3: 配置 API Key
  提供商: Kimi (Moonshot)
  环境变量: KIMI_API_KEY
  ✓ 检测到环境变量已设置
  使用环境变量中的 API Key? [y/n] (y): y

Step 3/3: 选择模型
  [1] moonshot-v1-8k  (推荐)
  [2] moonshot-v1-32k
  [3] moonshot-v1-128k
  请选择 (1): 1

✅ 配置完成！
配置文件已保存到: ~/.config/entelechy/config.json
```

配置文件默认保存在：
- macOS / Linux: `~/.config/entelechy/config.json`
- Windows: `%APPDATA%\entelechy\config.json`

> 💡 提示：向导会自动检测环境变量中的 API Key，如果已设置，直接回车确认即可。

---

## 四、启动运行

### 4.1 交互式对话（主入口）

```bash
entelechy chat
```

首次启动会看到品牌仪式感开场：

```
╔══════════════════════════════════════════════════════════════════╗
║   ████████╗███╗   ██╗████████╗███████╗██╗     ███████╗...      ║
║              The Self-Realizing Agent                            ║
║              潜能成实，智随境生                                   ║
║              From Potential to Actuality.                        ║
╚══════════════════════════════════════════════════════════════════╝

你好。我是 Entelechy。一个正在学习"成为自己"的系统...

【Entelechy 状态】
  · 迭代次数: 0
  · 工具调用: 0
  · 活跃技能: 0

> 
```

### 4.2 其他命令一览

| 命令 | 作用 | 运行方式 |
|------|------|---------|
| `web` | 启动 Gradio Web UI | `entelechy web` |
| `serve` | 启动 FastAPI 服务 | `entelechy serve` |
| `skills` | 列出所有已注册技能 | `entelechy skills` |
| `config` | 查看当前配置 | `entelechy config` |
| `reflect` | 查看反思日志 | `entelechy reflect` |
| `evolve` | 手动触发进化 | `entelechy evolve` |
| `setup` | 重新运行配置向导 | `entelechy setup` |

### 4.3 验证项目完整性（可选）

```bash
python3 -m pytest -v -o addopts=""
```

> 如果未安装 `pytest-cov`，需要加 `-o addopts=""` 跳过覆盖率配置。

---

## 五、切换模型提供商

如果你已经配置了一个提供商，想切换到另一个：

```bash
entelechy setup
```

向导会覆盖现有的 `~/.config/entelechy/config.json`，无需手动编辑。

或者，你可以直接编辑配置文件：

```bash
# macOS / Linux
open ~/.config/entelechy/config.json

# 修改 llm 字段即可
{
  "llm": {
    "provider": "deepseek",
    "model": "deepseek-chat",
    "api_key": "sk-...",
    "base_url": "https://api.deepseek.com/v1"
  }
}
```

---

## 六、常见问题

### Q1: 提示 `command not found: entelechy`

**原因**：`entelechy` 脚本安装目录不在 PATH 中。  
**解决**：

```bash
# 找到安装路径并添加到 PATH
python3 -m site --user-base
# 输出例如: /Users/xxx/Library/Python/3.9
# 脚本在: /Users/xxx/Library/Python/3.9/bin
export PATH="$PATH:/Users/xxx/Library/Python/3.9/bin"
```

### Q2: 报错 `SyntaxError: invalid syntax` 在 `str \| None` 处

**原因**：Python 3.9 不支持原生联合类型语法。  
**解决**：确保 `eval_type_backport>=0.2.0` 已安装（已包含在 `requirements.txt`）。如果仍报错，升级 Python 到 3.10+ 或检查 `__future__` annotations 是否被正确导入。

### Q3: 提示 API Key 缺失

**原因**：配置文件中未设置 API Key，且环境变量也未设置。  
**解决**：

```bash
# 方法 1: 重新运行配置向导
entelechy setup

# 方法 2: 设置环境变量
export KIMI_API_KEY="your-key-here"
```

### Q4: 使用本地模型（Ollama）

**解决**：在 `entelechy setup` 中选择 `[8] Local / Ollama`，默认地址为 `http://localhost:11434/v1`。确保 Ollama 已启动。

---

## 七、项目结构速览

```
entelechy/
├── entelechy/
│   ├── main.py              # CLI 入口（Typer + Rich）
│   ├── setup_wizard.py      # 交互式配置向导
│   ├── config.py            # 配置模型 + 8 大模型提供商预设
│   ├── core/
│   │   └── agent.py         # ReAct 主循环 + 自我认知内核
│   ├── memory/              # 五层记忆架构
│   ├── evolution/           # 三引擎进化系统
│   ├── harness/             # Harness Engineering 合规框架
│   └── market/              # 去中心化技能市场
├── tests/                   # 183 个测试（全部通过）
├── pyproject.toml           # 包定义 + 全局 entelechy 命令
├── requirements.txt         # 依赖清单
└── RUN_GUIDE.md            # 本文件
```

---

## 八、下一步

启动 `chat` 后，尝试以下任务指令：

- `分析当前系统的技能状态` — 触发 `skills` 工具
- `运行一次反思` — 触发 `reflect` 工具
- `触发进化周期` — 触发 `evolve` 工具
- `请介绍你自己` — 观察品牌叙事的自我认知回复

祝使用愉快！Entelechy 正在学习"成为自己"的道路上与你同行。

---

*文档版本：v2.0 | 最后更新：与项目代码同步*
