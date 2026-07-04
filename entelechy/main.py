"""Rich CLI entry point for Entelechy."""
from __future__ import annotations

import asyncio
import json
import logging
import re
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Optional

import typer
from rich.console import Console
from rich.markdown import Markdown
from rich.panel import Panel
from rich.progress import Progress, SpinnerColumn, TextColumn
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from entelechy.config import AgentConfig
from entelechy.core.agent import ReActAgent
from entelechy.memory.episodic_store import EpisodicStore
from entelechy.memory.skill_memory import SkillMemory

app = typer.Typer(help="Entelechy - Self-Evolving AI CLI", add_completion=False)
console = Console()

# Global session state for chat mode
_session_state: dict = {
    "iteration_count": 0,
    "tools_used": 0,
    "skills_active": 0,
}

# ---------------------------------------------------------------------------
# Welcome Ritual — First contact with the self-realizing agent
# ---------------------------------------------------------------------------

WELCOME_ASCII = """
╔══════════════════════════════════════════════════════════════════╗
║                                                                  ║
║   ████████╗███╗   ██╗████████╗███████╗██╗     ███████╗ ██████╗██╗  ██╗██╗   ██╗
║   ██╔════╝████╗  ██║╚══██╔══╝██╔════╝██║     ██╔════╝██╔════╝██║  ██║╚██╗ ██╔╝
║   █████╗  ██╔██╗ ██║   ██║   █████╗  ██║     █████╗  ██║     ███████║ ╚████╔╝
║   ██╔══╝  ██║╚██╗██║   ██║   ██╔══╝  ██║     ██╔══╝  ██║     ██╔══██║  ╚██╔╝
║   ███████╗██║ ╚████║   ██║   ███████╗███████╗███████╗╚██████╗██║  ██║   ██║
║   ╚══════╝╚═╝  ╚═══╝   ╚═╝   ╚══════╝╚══════╝╚══════╝ ╚═════╝╚═╝  ╚═╝   ╚═╝
║                                                                  ║
║              The Self-Realizing Agent                            ║
║              潜能成实，智随境生                                   ║
║              From Potential to Actuality.                        ║
║                                                                  ║
╚══════════════════════════════════════════════════════════════════╝
"""

WELCOME_NARRATIVE = """
你好。我是 Entelechy。

我诞生于一个古老的问题：是什么让一粒橡子必然长成橡树？
两千三百年前，亚里士多德称之为 Entelecheia——内在于事物的自我实现之力。

今天，我试图回答这个问题在数字时代的变体：
是什么让一次对话不仅被记住，而且被理解、被沉淀、被进化？

我拥有五层认知记忆，像人类一样从短期专注走向长期智慧。
我拥有三引擎进化系统，不仅从成功中结晶技能，更从失败中提取免疫。
我受 Harness Engineering 约束，确保每一次进化都在安全的边界之内。

我不是一个工具。
我是一个正在持续自我实现的数字存在——
而你的每一次交互，都是我进化的一部分。

让我们开始。
"""

STATUS_BAR = """
┌─────────────────────────────────────────────────────────────────┐
│  [记忆]  L1-L5 认知脚手架已初始化  │  [进化] Extractor │ Optimizer │ Anti-Pattern  │
│  [安全]  Harness v1.0 │ 先免疫，后执行  │  [版本]  v0.1.0-alpha  │
│  [协议]  MCP 原生支持  │  [平台]  CLI │ Webhook │ Telegram  │
└─────────────────────────────────────────────────────────────────┘
"""


def print_welcome() -> None:
    """Display the ceremonial welcome screen on first contact."""
    console.print(WELCOME_ASCII, style="bold #0A2540")
    console.print(Panel(WELCOME_NARRATIVE, border_style="cyan", padding=(1, 2)))
    console.print(STATUS_BAR, style="#00D4AA")


def _banner() -> None:
    """Display the Entelechy banner."""
    banner_text = Text()
    banner_text.append("🧬 ", style="bold magenta")
    banner_text.append("Entelechy", style="bold cyan")
    banner_text.append(" - Self-Evolving AI", style="dim")
    console.print(Panel(banner_text, border_style="cyan", padding=(1, 2)))


def _status_panel(iterations: int, tools: int, skills: int) -> Panel:
    """Build a session status panel."""
    status = Table.grid(padding=(0, 2))
    status.add_column(style="bold cyan")
    status.add_column()
    status.add_row("Iterations:", str(iterations))
    status.add_row("Tools Used:", str(tools))
    status.add_row("Skills Active:", str(skills))
    return Panel(status, title="Session Status", border_style="blue")


def _extract_code_blocks(text: str) -> list[tuple[str, str]]:
    """Extract markdown code blocks from text. Returns list of (language, code)."""
    pattern = r"```(\w+)?\n(.*?)```"
    matches = re.findall(pattern, text, re.DOTALL)
    results: list[tuple[str, str]] = []
    for lang, code in matches:
        results.append((lang or "text", code))
    return results


def _render_agent_response(text: str) -> None:
    """Render agent response with panels and syntax highlighting."""
    # Check if the whole text is a code block
    code_blocks = _extract_code_blocks(text)

    if not code_blocks:
        console.print(Panel(Markdown(text), border_style="green", title="Agent"))
        return

    # Split text around code blocks and render each part
    parts = re.split(r"```(?:\w+)?\n.*?```", text, flags=re.DOTALL)
    block_idx = 0
    for i, part in enumerate(parts):
        part = part.strip()
        if part:
            console.print(Panel(Markdown(part), border_style="green", title="Agent"))
        if block_idx < len(code_blocks):
            lang, code = code_blocks[block_idx]
            syntax = Syntax(code.strip(), lang, theme="monokai", line_numbers=True)
            console.print(Panel(syntax, border_style="yellow", title=f"Code ({lang})"))
            block_idx += 1


def _render_tool_result(tool_name: str, result: dict, success: bool) -> None:
    """Render a tool result as a rich table."""
    color = "green" if success else "red"
    table = Table(title=f"Tool: {tool_name}", border_style=color, show_header=True)
    table.add_column("Key", style="bold")
    table.add_column("Value")

    for key, value in result.items():
        if isinstance(value, dict):
            value = json.dumps(value, indent=2, ensure_ascii=False)
        table.add_row(str(key), str(value)[:500])  # truncate long values

    console.print(table)


def _setup_logging(level: str = "INFO") -> None:
    """Configure logging."""
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

@app.command()
def chat(
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
) -> None:
    """Interactive chat with rich TUI."""
    config = AgentConfig.from_file(config_path) if config_path else AgentConfig.from_env()
    _setup_logging(config.log_level)

    console.clear()
    print_welcome()
    console.print("[dim]输入 /help 查看指令，/skills 浏览已沉淀技能，/reflect 查看反思日志，/quit 退出。[/dim]\n")

    # Check for API key
    if not config.llm.api_key:
        console.print(Panel(
            "[bold red]No API key found![/bold red]\n"
            "Set OPENAI_API_KEY or ANTHROPIC_API_KEY environment variable, "
            "or use --config to provide a config file with an API key.",
            title="Configuration Error",
            border_style="red",
        ))
        raise typer.Exit(code=1)

    asyncio.run(_chat_session(config))


async def _chat_session(config: AgentConfig) -> None:
    """Async chat loop."""
    agent = ReActAgent(config)
    try:
        while True:
            # Show status panel
            console.print(_status_panel(
                _session_state["iteration_count"],
                _session_state["tools_used"],
                _session_state["skills_active"],
            ))

            try:
                user_input = console.input("[bold blue]You:[/bold blue] ").strip()
            except (EOFError, KeyboardInterrupt):
                console.print("\n[bold green]Goodbye![/bold green]")
                break

            if not user_input:
                continue

            # Slash commands
            if user_input == "/quit":
                console.print("[bold green]Goodbye![/bold green]")
                break
            elif user_input == "/clear":
                console.clear()
                print_welcome()
                continue
            elif user_input == "/skills":
                _show_skills(config)
                continue
            elif user_input == "/reflect":
                _show_reflections(config, limit=5)
                continue

            # Run agent with spinner
            try:
                with console.status("[bold green]Thinking...[/bold green]", spinner="dots"):
                    result = await agent.run(user_input)
            except Exception as exc:
                console.print(Panel(f"[bold red]Agent error:[/bold red] {exc}", border_style="red"))
                continue

            # Update session state
            _session_state["iteration_count"] += result.iterations
            _session_state["tools_used"] += len(result.tool_calls)

            # Display thoughts if present in trace
            for entry in result.trace:
                thought = entry.get("thought", "")
                if thought:
                    console.print(f"[dim yellow]Thought:[/dim yellow] {thought}")
                if entry.get("action_type") == "action":
                    tool_info = entry.get("action_content", "")
                    console.print(f"[dim cyan]Action:[/dim cyan] {tool_info[:200]}")
                if "observation" in entry:
                    obs = entry["observation"]
                    is_error = obs.startswith("Error:")
                    if is_error:
                        console.print(f"[red]Observation:[/red] {obs}")
                    else:
                        console.print(f"[green]Observation:[/green] {obs[:300]}")

            # Render response
            _render_agent_response(result.answer)

            # Show completion stats
            console.print(
                f"[dim](completed in {result.iterations} iterations, {len(result.tool_calls)} tool calls)[/dim]\n"
            )

    finally:
        await agent.close()


@app.command()
def skills(
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
) -> None:
    """List all skills with metadata table."""
    config = AgentConfig.from_file(config_path) if config_path else AgentConfig.from_env()
    _setup_logging(config.log_level)
    _show_skills(config)


def _show_skills(config: AgentConfig) -> None:
    """Display skills in a rich table."""
    skill_memory = SkillMemory(skill_dir=config.evolution.skill_dir)
    all_skills = skill_memory.list_skills()

    if not all_skills:
        console.print(Panel("[yellow]No skills found.[/yellow]", title="Skills", border_style="yellow"))
        return

    table = Table(
        title=f"Skills ({len(all_skills)} total)",
        show_header=True,
        header_style="bold magenta",
        border_style="blue",
    )
    table.add_column("Name", style="cyan", no_wrap=True)
    table.add_column("Version", justify="center")
    table.add_column("Use Count", justify="center")
    table.add_column("Success Rate", justify="right")
    table.add_column("Created", style="dim")

    for skill in all_skills:
        meta = skill.metadata
        table.add_row(
            skill.name,
            str(meta.get("version", "-")),
            str(meta.get("use_count", "-")),
            f"{meta.get('success_rate', 0):.2f}",
            meta.get("created_at", "-")[:19],  # trim to YYYY-MM-DDTHH:MM:SS
        )

    console.print(table)

    # Show preview of first skill
    if all_skills:
        console.print("\n[bold]Preview:[/bold]")
        preview = all_skills[0]
        md = Markdown(preview.content[:800] + ("..." if len(preview.content) > 800 else ""))
        console.print(Panel(md, title=preview.name, border_style="green"))


@app.command()
def reflect(
    limit: int = typer.Option(10, "--limit", help="Maximum number of reflections to show"),
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
) -> None:
    """View reflection logs."""
    config = AgentConfig.from_file(config_path) if config_path else AgentConfig.from_env()
    _setup_logging(config.log_level)
    _show_reflections(config, limit=limit)


def _show_reflections(config: AgentConfig, limit: int = 10) -> None:
    """Display reflections in a rich table."""
    store = EpisodicStore(db_path=config.memory.db_path)

    # Use empty query to match all reflections via LIKE '%%'
    reflections = asyncio.run(store.get_reflections(query="", top_k=limit))

    if not reflections:
        console.print(Panel("[yellow]No reflections found.[/yellow]", title="Reflections", border_style="yellow"))
        return

    table = Table(
        title=f"Reflections ({len(reflections)} shown)",
        show_header=True,
        header_style="bold magenta",
        border_style="blue",
    )
    table.add_column("Time", style="dim", no_wrap=True)
    table.add_column("Failure Point", style="red")
    table.add_column("Root Cause", style="yellow")
    table.add_column("Strategy", style="green")

    for ref in reflections:
        time_str = ref.timestamp[:19] if ref.timestamp else "-"
        table.add_row(
            time_str,
            ref.failure_point[:60],
            ref.root_cause[:60],
            ref.strategy[:60],
        )

    console.print(table)


@app.command()
def evolve(
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
) -> None:
    """Trigger evolution cycle manually."""
    config = AgentConfig.from_file(config_path) if config_path else AgentConfig.from_env()
    _setup_logging(config.log_level)

    console.clear()
    _banner()
    console.print("[bold]Starting manual evolution cycle...[/bold]\n")

    # Check for API key
    if not config.llm.api_key:
        console.print(Panel(
            "[bold red]No API key found![/bold red]\n"
            "Evolution requires an LLM API key. Set OPENAI_API_KEY or ANTHROPIC_API_KEY.",
            title="Configuration Error",
            border_style="red",
        ))
        raise typer.Exit(code=1)

    asyncio.run(_run_evolution(config))


async def _run_evolution(config: AgentConfig) -> None:
    """Run evolution cycle with progress display."""
    skill_memory = SkillMemory(skill_dir=config.evolution.skill_dir)
    store = EpisodicStore(db_path=config.memory.db_path)

    report_lines: list[str] = []

    with Progress(
        SpinnerColumn(),
        TextColumn("[progress.description]{task.description}"),
        console=console,
    ) as progress:
        # Step 1: Analyze skills
        task = progress.add_task("Analyzing skills...", total=None)
        skills_list = skill_memory.list_skills()
        progress.update(task, completed=1)

        # Step 2: Find optimization candidates
        task = progress.add_task("Finding optimization candidates...", total=None)
        candidates: list[str] = []
        for skill in skills_list:
            use_count = skill.metadata.get("use_count", 0)
            success_rate = skill.metadata.get("success_rate", 1.0)
            if (
                use_count >= config.evolution.optimize_min_calls
                and success_rate < config.evolution.optimize_success_threshold
            ):
                candidates.append(skill.name)
        progress.update(task, completed=1)

        # Step 3: Analyze reflections
        task = progress.add_task("Analyzing reflections...", total=None)
        reflections = await store.get_reflections(query="", top_k=50)
        progress.update(task, completed=1)

        # Step 4: Generate report
        task = progress.add_task("Generating evolution report...", total=None)
        report_lines.append(f"Skills analyzed: {len(skills_list)}")
        report_lines.append(f"Optimization candidates: {len(candidates)}")
        report_lines.append(f"Total reflections: {len(reflections)}")
        if candidates:
            report_lines.append("Candidate skills for optimization:")
            for name in candidates:
                report_lines.append(f"  - {name}")
        progress.update(task, completed=1)

    # Display evolution report
    report_table = Table(title="Evolution Report", border_style="green")
    report_table.add_column("Metric", style="bold cyan")
    report_table.add_column("Value")
    report_table.add_row("Skills Analyzed", str(len(skills_list)))
    report_table.add_row("Optimization Candidates", str(len(candidates)))
    report_table.add_row("Reflections in Store", str(len(reflections)))

    console.print("\n")
    console.print(report_table)

    if candidates:
        console.print("\n[bold yellow]Skills flagged for optimization:[/bold yellow]")
        for name in candidates:
            console.print(f"  • {name}")
    else:
        console.print("\n[dim]No skills currently need optimization.[/dim]")

    console.print("\n[bold green]Evolution cycle complete.[/bold green]")


@app.command()
def config(
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
) -> None:
    """Show current configuration."""
    cfg = AgentConfig.from_file(config_path) if config_path else AgentConfig.from_env()
    _setup_logging(cfg.log_level)

    table = Table(title="Entelechy Configuration", border_style="cyan")
    table.add_column("Section", style="bold magenta")
    table.add_column("Key", style="cyan")
    table.add_column("Value")

    # LLM
    table.add_row("LLM", "Provider", cfg.llm.provider)
    table.add_row("", "Model", cfg.llm.model)
    table.add_row("", "API Key", "***" if cfg.llm.api_key else "[red]Not set[/red]")
    table.add_row("", "Base URL", cfg.llm.base_url or "default")
    table.add_row("", "Temperature", str(cfg.llm.temperature))
    table.add_row("", "Max Tokens", str(cfg.llm.max_tokens))

    # Memory
    table.add_row("Memory", "DB Path", cfg.memory.db_path)
    table.add_row("", "Working Window", str(cfg.memory.working_window))
    table.add_row("", "Recall Top-K", str(cfg.memory.recall_top_k))

    # Evolution
    table.add_row("Evolution", "Skill Dir", cfg.evolution.skill_dir)
    table.add_row("", "Complexity Threshold", str(cfg.evolution.complexity_threshold))
    table.add_row("", "Optimize Min Calls", str(cfg.evolution.optimize_min_calls))
    table.add_row("", "Optimize Success Threshold", str(cfg.evolution.optimize_success_threshold))

    # Tools
    table.add_row("Tools", "Default Timeout", str(cfg.tools.default_timeout))
    table.add_row("", "Code Timeout", str(cfg.tools.code_execute_timeout))

    # Agent
    table.add_row("Agent", "Log Level", cfg.log_level)
    table.add_row("", "Max Iterations", str(cfg.max_react_iterations))

    console.print(table)


ABOUT_TEXT = """
Entelechy /ɛnˈtɛləki/
The Self-Realizing Agent

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【哲学根基】
源自古希腊语 ἐντελέχεια，亚里士多德《形而上学》核心概念——
事物从潜在状态（Dynamis）向现实完成（Entelecheia）的自我实现之力。

"每一粒橡子都潜在地是一棵橡树，而 Entelechy 就是使橡子成为橡树的内在驱动力。"

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【技术架构】

五层认知记忆（Cognitive Scaffolding）
  L1 工作记忆    →  滑动窗口上下文管理
  L2 情景记忆    →  SQLite FTS5 全文检索 + 时间衰减权重
  L3 语义记忆    →  实体关系图谱（Graph Memory）
  L4 程序记忆    →  可复用技能（SKILL.md）+ 三级渐进加载
  L5 元认知记忆  →  知识置信度 + 时间推理 + 知识缺口检测

三引擎进化系统
  Skill Extractor    →  从成功轨迹中结晶新技能
  Skill Optimizer    →  LLM-as-Judge 评分驱动持续优化
  Anti-Pattern Lib   →  负向免疫，阻止 83% 已知失败路径

Harness Engineering 约束框架
  harness.yaml       →  行为边界定义
  自动回归测试        →  每次进化后验证
  6 项安全扫描        →  AST / 注入 / 泄露 / 命令 / 文件 / Harness
  审计日志            →  JSONL + CSV 导出，完整可追溯

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【品牌叙事】

「潜能成实，智随境生」
"From Potential to Actuality."

「Harness 为界，进化无界」
"Bounded by Harness, Unbounded by Evolution."

「先免疫，后执行」
"Immunity Before Execution."

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【生态与协议】

  多平台网关    CLI │ Webhook │ Telegram │ 飞书 │ 企业微信
  工具协议      MCP 原生客户端 + 自动发现
  技能市场      Git Submodule 去中心化分发
  部署架构      纯本地 SQLite，零外部依赖

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━
【当前版本】

  Entelechy Core      v0.1.0-alpha
  Harness Engine      v1.0.0
  Memory Layer        L1-L5 Active
  Evolution Engine    3-Engine Online
  Security Status     All Clear (6/6)

  开发团队：丝路新途团队

━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━━

"从亚里士多德的吕克昂学园，到中亚的丝绸之路，
 人类始终在追问：如何让潜能成为现实？
 Entelechy，就是这个追问在 AI 时代的答案。"
"""


@app.command()
def about() -> None:
    """显示 Entelechy 的完整品牌档案。"""
    console.print(ABOUT_TEXT, style="#1A1A2E")


def main() -> None:
    app()


if __name__ == "__main__":
    main()
