"""Rich CLI entry point for Entelechy."""
from __future__ import annotations

import asyncio
import json
import logging
import os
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
from rich.prompt import Confirm
from rich.syntax import Syntax
from rich.table import Table
from rich.text import Text

from entelechy.config import AgentConfig, PROVIDER_PRESETS
from entelechy import __version__
from entelechy.core.native_agent import NativeAgent
from entelechy.memory.episodic_store import EpisodicStore
from entelechy.memory.session_manager import SessionManager
from entelechy.memory.skill_memory import SkillMemory
from entelechy.setup_wizard import is_first_run, run_wizard
import signal

logger = logging.getLogger(__name__)

app = typer.Typer(help="Entelechy - Self-Evolving AI CLI", add_completion=False)
console = Console()

# Global session state for chat mode
_session_state: dict = {
    "iteration_count": 0,
    "tools_used": 0,
    "skills_active": 0,
    "attachments": [],  # List of Attachment objects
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

def get_status_bar() -> str:
    return f"""
┌─────────────────────────────────────────────────────────────────┐
│  [记忆]  L1-L5 认知层已优化  │  [进化] Extractor │ Optimizer  │
│  [安全]  Harness │ 每一次交互，都是进化  │  [版本]  v{__version__}  │
│  [协议]  MCP 原生支持  │  [平台]  CLI │ Web │ 丝路新途团队开发出品  │
└─────────────────────────────────────────────────────────────────┘
"""


def print_welcome() -> None:
    """Display the ceremonial welcome screen on first contact."""
    # Use bright_white for maximum visibility on both dark and light terminals
    console.print(WELCOME_ASCII, style="bold bright_white")
    # White panel with bright white border for high contrast
    console.print(Panel(
        WELCOME_NARRATIVE,
        border_style="bright_white",
        padding=(1, 2),
        title=f"[bright_white]Entelechy v{__version__}[/bright_white]",
        title_align="center",
    ))
    console.print(get_status_bar(), style="bright_white")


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
        console.print(Panel(Markdown(text), border_style="green", title="Entelechy"))
        return

    # Split text around code blocks and render each part
    parts = re.split(r"```(?:\w+)?\n.*?```", text, flags=re.DOTALL)
    block_idx = 0
    for i, part in enumerate(parts):
        part = part.strip()
        if part:
            console.print(Panel(Markdown(part), border_style="green", title="Entelechy"))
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
    """Configure logging with noisy libraries suppressed."""
    logging.basicConfig(
        level=getattr(logging, level),
        format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
    )
    # Suppress noisy HTTP libraries in chat mode — use ERROR to prevent any output
    for noisy in ("httpx", "urllib3", "httpcore", "openai", "anthropic"):
        logging.getLogger(noisy).setLevel(logging.ERROR)
    # Also suppress gradio's own logging if present
    logging.getLogger("gradio").setLevel(logging.WARNING)
    logging.getLogger("uvicorn").setLevel(logging.WARNING)
    # Suppress entelechy startup noise only when the user explicitly wants WARNING+
    # (at INFO level we keep entelechy's own INFO logs visible for observability)
    if level in ("WARNING", "ERROR", "CRITICAL"):
        logging.getLogger("entelechy").setLevel(logging.WARNING)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------

@app.command()
def chat(
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
    skip_wizard: bool = typer.Option(False, "--skip-wizard", help="Skip first-run wizard"),
    resume: Optional[str] = typer.Option(None, "--resume", help="Resume a session by ID"),
) -> None:
    """Interactive chat with rich TUI."""
    if config_path:
        config = AgentConfig.from_file(config_path)
    else:
        if not skip_wizard and is_first_run():
            console.print(Panel(
                "[yellow]⚠️ 首次运行检测到！[/yellow]\n"
                "Entelechy 需要配置大模型连接才能工作。",
                title="配置提示",
                border_style="yellow",
            ))
            if Confirm.ask("是否立即运行配置向导?", default=True):
                run_wizard()
            else:
                console.print("[dim]跳过向导，使用默认配置...[/dim]")
        config = AgentConfig.load_default()
    _setup_logging(config.log_level)

    console.clear()
    print_welcome()
    console.print("[dim]指令: /help /skills /reflect /task /quit  —  自由对话模式: 实时流式响应  |  任务模式: 自动检测工具调用[/dim]\n")

    # Check for API key (skip for local provider)
    if not config.llm.api_key and config.llm.provider != "local":
        console.print(_api_key_error_panel())
        raise typer.Exit(code=1)

    asyncio.run(_chat_session(config, resume))


async def _chat_session(config: AgentConfig, resume_session_id: str | None = None) -> None:
    """Async chat loop with session persistence."""
    agent = NativeAgent(config)
    session_mgr = SessionManager(config.memory.db_path)

    # Wire up interactive permission confirmation for CLI
    async def _cli_confirm(tool_name: str, arguments: dict) -> bool:
        """Ask user for permission in CLI when a tool requires confirmation."""
        from rich.panel import Panel
        from rich.json import JSON as RichJSON
        console.print(Panel(
            f"[bold yellow]Tool requires confirmation:[/bold yellow] {tool_name}\n"
            f"[dim]Arguments:[/dim] {json.dumps(arguments, ensure_ascii=False)[:200]}",
            title="🔒 Permission Request",
            border_style="yellow",
        ))
        try:
            answer = console.input("[bold]Allow? [y/N]: [/bold]").strip().lower()
            return answer in ("y", "yes", "是")
        except (EOFError, KeyboardInterrupt):
            return False

    agent.executor.set_confirm_callback(_cli_confirm)

    # Create or resume session
    if resume_session_id:
        session = session_mgr.get_session(resume_session_id)
        if session is None:
            console.print(f"[red]Session {resume_session_id} not found. Starting new session.[/red]")
            session_id = session_mgr.create_session()
        else:
            session_id = resume_session_id
            console.print(f"[dim]Resuming session: {session.title} ({session.message_count} messages)[/dim]")
            # Show previous messages briefly
            prev_msgs = session_mgr.get_messages(session_id, limit=6)
            if prev_msgs:
                console.print("[dim]Recent context:[/dim]")
                for m in prev_msgs:
                    role_label = "User" if m.role == "user" else "Entelechy"
                    console.print(f"  [dim]{role_label}: {m.content[:60]}{'...' if len(m.content) > 60 else ''}[/dim]")
    else:
        session_id = session_mgr.create_session()

    try:
        while True:
            # Show status panel with session info
            session_info = session_mgr.get_session(session_id)
            msg_count = session_info.message_count if session_info else 0
            status = Table.grid(padding=(0, 2))
            status.add_column(style="bold cyan")
            status.add_column()
            status.add_row("Session:", f"{session_id} ({msg_count} msgs)")
            status.add_row("Iterations:", str(_session_state["iteration_count"]))
            status.add_row("Tools Used:", str(_session_state["tools_used"]))
            console.print(Panel(status, title="Session Status", border_style="blue"))

            try:
                user_input = console.input("[bold blue]User:[/bold blue] ").strip()
            except (EOFError, KeyboardInterrupt):
                console.print("\n[bold green]Goodbye![/bold green]")
                break

            if not user_input:
                continue

            # Slash commands
            if user_input == "/help":
                help_text = """\n[bold cyan]Entelechy 命令速查[/bold cyan]\n\n"
"  [bold]/quit[/bold]     — 退出对话\n"
"  [bold]/clear[/bold]    — 清屏并重新显示欢迎页\n"
"  [bold]/skills[/bold]   — 列出所有已沉淀技能\n"
"  [bold]/reflect[/bold]  — 查看反思日志\n"
"  [bold]/attach[/bold] <文件路径> — 附加文件（图片/PDF/文本）\n"
"  [bold]/task[/bold] <描述> — 强制使用 ReAct 工具模式执行任务\n"
"  [bold]/save[/bold]     — 保存当前会话状态为检查点\n"
"  [bold]/trace[/bold]    — 查看最近的执行追踪\n"
"  [bold]/dag[/bold]      — DAG任务编排模式\n"
"  [bold]/perm[/bold]     — 查看当前权限模式\n"
"  [bold]/perm[/bold] <suggest|auto_edit|full_auto|plan> — 切换权限模式\n"
"  [bold]/index[/bold]    — 索引当前代码库\n"
"  [bold]/sandbox[/bold]  — 查看沙箱状态\n"
"  [bold]/skills2[/bold]  — 管理技能生态\n"
"  [bold]/sessions[/bold] — 列出已保存的会话\n"
"  [bold]/load[/bold] <id> — 加载历史会话\n"
"\n"
"[bold cyan]对话模式说明[/bold cyan]\n"
"  • [green]自由对话模式[/green]：问候、闲聊、简单提问 → 实时流式响应\n"
"  • [yellow]任务模式[/yellow]：分析、执行、工具调用 → ReAct 循环 + 工具\n"
"  • 系统自动判断，也可用 /task 强制切换\n"
                """
                console.print(help_text)
                continue
            elif user_input == "/quit":
                console.print(f"[bold green]Goodbye! Session {session_id} saved.[/bold green]")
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
            elif user_input == "/save":
                await _save_checkpoint(agent, session_id)
                continue
            elif user_input == "/trace":
                _show_trace(agent)
                continue
            elif user_input == "/dag":
                console.print("[dim yellow]用法: /dag <任务1> | <任务2>  — 用 | 分隔并行任务，> 分隔依赖[/dim yellow]")
                console.print("[dim]示例: /dag 获取数据 > 分析数据 | 发送报告[/dim]")
                continue
            elif user_input.startswith("/dag "):
                await _run_dag(agent, user_input[5:].strip(), session_mgr, session_id)
                continue
            elif user_input == "/perm":
                _show_permissions(agent)
                continue
            elif user_input.startswith("/perm "):
                _set_permission_mode(agent, user_input[6:].strip())
                continue
            elif user_input == "/index":
                _index_repository(agent)
                continue
            elif user_input == "/sandbox":
                _sandbox_status(agent)
                continue
            elif user_input == "/skills2":
                _manage_skills(agent)
                continue
            elif user_input == "/sessions":
                _list_sessions(agent)
                continue
            elif user_input.startswith("/load "):
                _load_session(agent, user_input[6:].strip())
                continue
            elif user_input.startswith("/attach "):
                file_path = user_input[8:].strip()
                try:
                    from entelechy.multimodal import MultimodalProcessor
                    processor = MultimodalProcessor()
                    attachment = processor.process(file_path)
                    _session_state["attachments"].append(attachment)
                    console.print(f"[green]✓ Attached:[/green] {attachment.filename} ({attachment.mime_type})")
                    if attachment.text_content and len(attachment.text_content) < 200:
                        console.print(f"[dim]Content preview: {attachment.text_content[:100]}...[/dim]")
                except Exception as exc:
                    console.print(f"[red]Failed to attach file: {exc}[/red]")
                continue
            elif user_input == "/attach":
                console.print("[dim yellow]用法: /attach <文件路径>  — 支持图片、PDF、文本文件[/dim yellow]")
                continue
            elif user_input == "/task":
                console.print("[dim yellow]用法: /task <任务描述>  — 强制使用 ReAct 工具模式[/dim yellow]")
                continue
            elif user_input.startswith("/task "):
                task_input = user_input[6:].strip()
                full_input = _build_prompt_with_attachments(task_input)
                session_mgr.add_message(session_id, "user", full_input)
                await _run_react(agent, full_input, session_mgr, session_id, use_native_tools=True)
                continue

            # Save user message (with attachments if any)
            full_input = _build_prompt_with_attachments(user_input)
            session_mgr.add_message(session_id, "user", full_input)

            # Decide mode: streaming chat (default) vs ReAct (tools needed)
            try:
                if agent._needs_tools(full_input):
                    await _run_react(agent, full_input, session_mgr, session_id, use_native_tools=True)
                else:
                    await _run_stream(agent, full_input, session_mgr, session_id)
            except Exception as exc:
                console.print(Panel(f"[bold red]Agent error:[/bold red] {exc}", border_style="red"))
                continue

    finally:
        await agent.close()


def _build_prompt_with_attachments(user_input: str) -> str:
    """Append any attached files to the user prompt."""
    from entelechy.multimodal import MultimodalProcessor
    processor = MultimodalProcessor()
    attachments = _session_state.get("attachments", [])
    if not attachments:
        return user_input
    parts = [user_input]
    for att in attachments:
        parts.append(processor.format_for_llm(att))
    # Clear attachments after use
    _session_state["attachments"] = []
    return "\n".join(parts)


async def _run_stream(agent: NativeAgent, user_input: str, session_mgr: SessionManager, session_id: str) -> None:
    """Stream mode for simple conversation — real-time typing effect."""
    console.print("[bold green]Entelechy:[/bold green] ", end="")
    buffer = ""
    async for chunk in agent.chat_stream(user_input):
        buffer += chunk
        console.print(chunk, end="")
    console.print("\n")
    # Save assistant response
    session_mgr.add_message(session_id, "assistant", buffer)

    # SkillHub: recommend skills for tasks that might benefit from them
    try:
        rec_text = await agent.get_skill_recommendations(user_input, style="cli")
        if rec_text:
            console.print(rec_text)
    except Exception:
        pass


async def _run_react(agent: NativeAgent, user_input: str, session_mgr: SessionManager, session_id: str, use_native_tools: bool = False) -> None:
    """ReAct mode for tool-requiring tasks."""
    try:
        with console.status("[bold green]Thinking...[/bold green]", spinner="dots"):
            if use_native_tools and agent.use_native_tools:
                result = await agent.run_with_tools(user_input)
            else:
                result = await agent.run(user_input)
    except Exception as exc:
        console.print(Panel(f"[bold red]Agent error:[/bold red] {exc}", border_style="red"))
        return

    # Update session state
    _session_state["iteration_count"] += result.iterations
    _session_state["tools_used"] += len(result.tool_calls)

    # Display trace only when relevant (tools used, errors, or multi-step)
    if result.iterations > 1 or result.tool_calls or any(
        e.get("observation", "").startswith("Error:") for e in result.trace
    ):
        for entry in result.trace:
            thought = entry.get("thought", "")
            if thought:
                console.print(f"[dim yellow]Thought:[/dim yellow] {thought[:150]}")

            # Handle both classic ReAct and native tool calling trace formats
            if entry.get("action_type") == "action":
                # Classic ReAct format
                tool_info = entry.get("action_content", "")
                console.print(f"[dim cyan]Action:[/dim cyan] {tool_info[:120]}")
            elif entry.get("tool_name"):
                # Native tool calling format
                tool_name = entry["tool_name"]
                args = entry.get("arguments", {})
                if isinstance(args, dict):
                    query = args.get("query", args.get("url", json.dumps(args, ensure_ascii=False)[:80]))
                else:
                    query = str(args)[:80]
                console.print(f"[dim cyan]Action:[/dim cyan] {tool_name}({query})")

            if "observation" in entry:
                obs = entry["observation"]
                is_error = isinstance(obs, str) and obs.startswith("Error:")
                if is_error:
                    console.print(f"[red]Observation:[/red] {obs}")
                else:
                    # Try to parse observation as JSON for cleaner display
                    try:
                        obs_data = json.loads(obs) if isinstance(obs, str) else obs
                        if isinstance(obs_data, dict):
                            if "results" in obs_data:
                                results = obs_data["results"]
                                n = len(results) if isinstance(results, list) else 0
                                console.print(f"[green]Observation:[/green] 搜索返回 {n} 条结果")
                                for i, r in enumerate(results[:3] if isinstance(results, list) else []):
                                    title = r.get("title", "")[:60]
                                    console.print(f"  [dim]{i+1}. {title}[/dim]")
                            elif "content" in obs_data and "url" in obs_data:
                                # web_fetch result
                                content_len = len(str(obs_data.get("content", "")))
                                console.print(f"[green]Observation:[/green] 获取网页成功 ({content_len} 字符)")
                            elif "error" in obs_data:
                                console.print(f"[red]Observation:[/red] {obs_data['error']}")
                            else:
                                console.print(f"[green]Observation:[/green] {json.dumps(obs_data, ensure_ascii=False)[:200]}")
                        elif isinstance(obs_data, list):
                            console.print(f"[green]Observation:[/green] 返回 {len(obs_data)} 条结果")
                        else:
                            console.print(f"[green]Observation:[/green] {str(obs_data)[:200]}")
                    except (json.JSONDecodeError, TypeError):
                        console.print(f"[green]Observation:[/green] {str(obs)[:200]}")

    # Render response
    _render_agent_response(result.answer)

    # Save assistant response
    session_mgr.add_message(session_id, "assistant", result.answer)

    # Show completion stats
    console.print(
        f"[dim](completed in {result.iterations} iterations, {len(result.tool_calls)} tool calls)[/dim]"
    )

    # SkillHub: recommend skills that could help with this type of task
    try:
        rec_text = await agent.get_skill_recommendations(user_input, style="cli")
        if rec_text:
            console.print(rec_text)
    except Exception:
        pass  # Non-blocking — recommendations are optional
    console.print()  # spacing


@app.command()
def skills(
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
) -> None:
    """List all skills with metadata table."""
    config = AgentConfig.from_file(config_path) if config_path else AgentConfig.load_default()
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
    config = AgentConfig.from_file(config_path) if config_path else AgentConfig.load_default()
    _setup_logging(config.log_level)
    _show_reflections(config, limit=limit)


def _show_reflections(config: AgentConfig, limit: int = 10) -> None:
    """Display reflections in a rich table."""
    try:
        store = EpisodicStore(db_path=config.memory.db_path)
        # Use empty query to match all reflections via LIKE '%%'
        reflections = asyncio.run(store.get_reflections(query="", top_k=limit))
    except (OSError, sqlite3.Error) as exc:
        console.print(Panel(
            f"[yellow]Unable to read reflection database:[/yellow] {exc}",
            title="Reflections",
            border_style="yellow",
        ))
        return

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
def history(
    limit: int = typer.Option(10, "--limit", help="Maximum number of sessions to show"),
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
) -> None:
    """List recent chat sessions."""
    config = AgentConfig.from_file(config_path) if config_path else AgentConfig.load_default()
    _setup_logging(config.log_level)
    session_mgr = SessionManager(config.memory.db_path)
    sessions = session_mgr.list_sessions(limit=limit)

    if not sessions:
        console.print(Panel("[yellow]No sessions found.[/yellow]", title="History", border_style="yellow"))
        return

    table = Table(
        title=f"Chat Sessions ({len(sessions)} shown)",
        show_header=True,
        header_style="bold magenta",
        border_style="blue",
    )
    table.add_column("ID", style="cyan", no_wrap=True)
    table.add_column("Title", style="white")
    table.add_column("Messages", justify="right")
    table.add_column("Created", style="dim")
    table.add_column("Updated", style="dim")

    for sess in sessions:
        table.add_row(
            sess.id,
            sess.title[:40],
            str(sess.message_count),
            sess.created_at[:10] + " " + sess.created_at[11:16],
            sess.updated_at[:10] + " " + sess.updated_at[11:16],
        )

    console.print(table)
    console.print("\n[dim]To resume a session: entelechy chat --resume <ID>[/dim]")


@app.command()
def evolve(
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
) -> None:
    """Trigger evolution cycle manually."""
    config = AgentConfig.from_file(config_path) if config_path else AgentConfig.load_default()
    _setup_logging(config.log_level)

    console.clear()
    _banner()
    console.print("[bold]Starting manual evolution cycle...[/bold]\n")

    # Check for API key (skip for local provider)
    if not config.llm.api_key and config.llm.provider != "local":
        console.print(_api_key_error_panel())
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
    cfg = AgentConfig.from_file(config_path) if config_path else AgentConfig.load_default()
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


@app.command()
def setup() -> None:
    """Run the interactive first-time setup wizard."""
    run_wizard()


@app.command()
def key(
    action: str = typer.Argument("show", help="show | set | rm"),
    provider: Optional[str] = typer.Option(None, "--provider", "-p", help="Provider id (defaults to the configured one)"),
    value: Optional[str] = typer.Option(None, "--value", help="API key; omit to be prompted securely"),
) -> None:
    """Manage API keys in the OS keychain.

    Keys stored here are visible to both the CLI and the desktop app. That
    matters because GUI apps launched from Finder/Dock never see shell
    exports — an env var in ~/.zshrc simply does not reach them.

    \b
    entelechy key show
    entelechy key set --provider agnes
    entelechy key rm  --provider agnes
    """
    from entelechy import secrets_store

    cfg = AgentConfig.load_default()
    target = provider or cfg.llm.provider

    if action == "show":
        table = Table(title=f"API Keys — 存储后端: {secrets_store.backend_name()}")
        table.add_column("Provider", style="cyan")
        table.add_column("Keychain", style="green")
        table.add_column("环境变量", style="yellow")
        table.add_column("当前使用", style="magenta")
        for name, preset in PROVIDER_PRESETS.items():
            stored = secrets_store.get_secret(name)
            env_key = preset.get("env_key")
            env_val = os.getenv(env_key) if env_key else None
            if not stored and not env_val:
                continue
            table.add_row(
                name,
                secrets_store.mask(stored) or "—",
                f"{env_key}={secrets_store.mask(env_val)}" if env_val else "—",
                "✓" if name == cfg.llm.provider else "",
            )
        if table.row_count == 0:
            console.print(Panel(
                "尚未配置任何 API Key。\n\n"
                f"运行 [bold]entelechy key set --provider {target}[/bold] 添加，"
                "或在桌面客户端的设置页填写。",
                title="未配置",
                border_style="yellow",
            ))
        else:
            console.print(table)
        return

    if action == "set":
        secret = value or typer.prompt(f"输入 {target} 的 API Key", hide_input=True)
        if not secret.strip():
            console.print("[red]空值，已取消[/red]")
            raise typer.Exit(code=1)
        backend = secrets_store.set_secret(target, secret.strip())
        console.print(
            f"[green]✓[/green] 已保存 {target} 的密钥到 "
            f"[bold]{secrets_store.backend_name()}[/bold] ({backend})"
        )
        return

    if action == "rm":
        if secrets_store.delete_secret(target):
            console.print(f"[green]✓[/green] 已删除 {target} 的密钥")
        else:
            console.print(f"[yellow]{target} 没有已存储的密钥[/yellow]")
        return

    console.print(f"[red]未知操作 '{action}'，可用: show / set / rm[/red]")
    raise typer.Exit(code=1)


def _api_key_error_panel() -> Panel:
    """Consistent, actionable guidance when no credential can be resolved."""
    return Panel(
        "[bold red]未找到 API Key[/bold red]\n\n"
        "任选一种方式配置：\n"
        "  1. [bold]entelechy key set[/bold]     — 存入系统钥匙串（CLI 与桌面端共用，推荐）\n"
        "  2. [bold]entelechy setup[/bold]       — 交互式配置向导\n"
        "  3. 打开 [bold]Entelechy 桌面端[/bold] → 设置 → 模型服务，填写后自动保存到钥匙串\n\n"
        "[dim]提示：写在 ~/.zshrc 里的环境变量对从 Dock 启动的桌面应用不可见，\n"
        "所以钥匙串是唯一能让两端同时生效的方式。[/dim]",
        title="需要配置",
        border_style="yellow",
    )


@app.command()
def web(
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
    port: int = typer.Option(7860, "--port", help="Port to run the web server on"),
    share: bool = typer.Option(False, "--share", help="Create a public Gradio share link"),
) -> None:
    """Launch the Gradio Web UI."""
    try:
        from entelechy.web_ui import launch_web_ui
    except ImportError as exc:
        console.print(Panel(
            "[bold red]Gradio is not installed![/bold red]\n\n"
            "Please install web dependencies:\n"
            "  pip install -r requirements-web.txt\n\n"
            f"Error: {exc}",
            title="Missing Dependency",
            border_style="red",
        ))
        raise typer.Exit(code=1)

    console.print(Panel(
        f"[bold green]🧬 Launching Entelechy Web UI[/bold green]\n\n"
        f"Port: [cyan]{port}[/cyan]\n"
        f"Share: [cyan]{'Yes' if share else 'No'}[/cyan]\n\n"
        f"Open your browser to: [bold]http://localhost:{port}[/bold]",
        title="Web UI",
        border_style="green",
    ))
    launch_web_ui(config_path=config_path, share=share, port=port)


@app.command()
def serve(
    port: int = typer.Option(8000, "--port", help="Port to run the API server on"),
    host: str = typer.Option("127.0.0.1", "--host", help="Host to bind the API server to"),
) -> None:
    """Launch the FastAPI REST server."""
    try:
        from entelechy.api_server import serve as _serve
    except ImportError as exc:
        console.print(Panel(
            "[bold red]FastAPI is not installed![/bold red]\n\n"
            "Please install API dependencies:\n"
            "  pip install -r requirements-api.txt\n\n"
            f"Error: {exc}",
            title="Missing Dependency",
            border_style="red",
        ))
        raise typer.Exit(code=1)

    console.print(Panel(
        f"[bold green]🚀 Launching Entelechy API Server[/bold green]\n\n"
        f"URL: [bold]http://{host}:{port}[/bold]\n"
        f"Docs: [bold]http://{host}:{port}/docs[/bold]\n\n"
        f"Endpoints:\n"
        f"  POST /chat   — Conversational chat\n"
        f"  POST /task   — ReAct task execution\n"
        f"  GET  /skills — List skills\n"
        f"  GET  /history— List sessions\n"
        f"  GET  /config — Configuration\n"
        f"  POST /evolve — Trigger evolution",
        title="API Server",
        border_style="green",
    ))

    # Start gateways alongside the API server if enabled.
    # Gateways are best-effort: if they fail to start, the API server must
    # still come up so clients (web/desktop) can connect.
    if getattr(AgentConfig.load_default(), "gateway_enabled", False):
        try:
            asyncio.run(_start_gateways_alongside_api(host, port))
        except KeyboardInterrupt:  # pragma: no cover - clean shutdown
            pass
        except Exception as exc:  # pragma: no cover - defensive
            console.print(
                f"[yellow]⚠️ Gateway startup failed ({type(exc).__name__}: {exc}); "
                f"serving API only.[/yellow]"
            )
            _serve(host=host, port=port)
    else:
        _serve(host=host, port=port)


async def _start_gateways_alongside_api(host: str, port: int) -> None:
    """Start both the API server and gateway listeners concurrently.

    Uvicorn (the API server) blocks forever, so it is run in a worker thread
    while the gateway polling loops run in the current event loop.
    """
    from entelechy.gateway.init_gateways import init_gateways
    from entelechy.api_server import serve as _api_serve

    config = AgentConfig.load_default()
    agent = NativeAgent(config)
    registry = agent.gateway_registry

    if registry is None:
        _api_serve(host=host, port=port)
        return

    await init_gateways(agent)
    active = registry.list_gateways()
    if not active:
        _api_serve(host=host, port=port)
        return

    console.print(Panel(
        f"[bold cyan]Gateways also active:[/bold cyan] {', '.join(active)}",
        title="🧬 Gateway Mode",
        border_style="cyan",
    ))
    await registry.start_all()

    listen_task = asyncio.create_task(registry.listen_all())
    try:
        # Blocking Uvicorn server runs in a thread; the gateway listen loop
        # keeps running concurrently in the event loop above.
        await asyncio.to_thread(_api_serve, host=host, port=port)
    finally:
        listen_task.cancel()
        try:
            await listen_task
        except asyncio.CancelledError:
            pass
        await agent.close()


@app.command()
def task(
    description: str = typer.Argument(..., help="Task description to execute"),
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
    auto_confirm: bool = typer.Option(False, "--auto-confirm", "-y", help="Skip all confirmation prompts"),
) -> None:
    """Execute a structured task with planning and step-by-step execution."""
    if config_path:
        config = AgentConfig.from_file(config_path)
    else:
        config = AgentConfig.load_default()
    _setup_logging(config.log_level)

    # Check for API key (skip for local provider)
    if not config.llm.api_key and config.llm.provider != "local":
        console.print(_api_key_error_panel())
        raise typer.Exit(code=1)

    asyncio.run(_run_task(config, description, auto_confirm))


async def _run_task(config: AgentConfig, description: str, auto_confirm: bool) -> None:
    """Run a task with the TaskEngine."""
    from entelechy.core.task_engine import TaskEngine

    agent = NativeAgent(config)

    # Set up confirmation callback
    async def _cli_confirm(task_id: str, step_id: str, context: dict) -> bool:
        console.print(Panel(
            f"[bold yellow]步骤需要确认[/bold yellow]\n"
            f"任务: {context.get('task_description', 'N/A')}\n"
            f"步骤 ({context.get('step_number', '?')}/{context.get('total_steps', '?')}): {context.get('step_description', 'N/A')}",
            title="🔒 确认请求",
            border_style="yellow",
        ))
        try:
            answer = console.input("[bold]允许执行? [y/N]: [/bold]").strip().lower()
            return answer in ("y", "yes", "是")
        except (EOFError, KeyboardInterrupt):
            return False

    # Set up progress callback
    async def _progress_callback(task_id: str, step) -> None:
        from entelechy.core.task_engine import StepStatus
        status_icon = {
            StepStatus.PENDING: "⏳",
            StepStatus.IN_PROGRESS: "▶️",
            StepStatus.COMPLETED: "✅",
            StepStatus.FAILED: "❌",
            StepStatus.WAITING_CONFIRMATION: "⏸️",
            StepStatus.SKIPPED: "⏭️",
        }.get(step.status, "❓")
        console.print(f"  {status_icon} {step.description[:60]}")

    try:
        engine = TaskEngine(agent)
        if not auto_confirm:
            engine.add_confirmation_callback(_cli_confirm)
        engine.add_progress_callback(_progress_callback)

        # Create task
        with console.status("[bold green]正在规划任务...[/bold green]", spinner="dots"):
            task = await engine.create_task(description, auto_confirm=auto_confirm)

        console.print(Panel(
            f"[bold cyan]任务已创建[/bold cyan]: {task.description}\n"
            f"步骤数: {len(task.plan)}",
            title=f"任务 {task.id}",
            border_style="cyan",
        ))

        # Display plan
        console.print("\n[bold]执行计划:[/bold]")
        for i, step in enumerate(task.plan, 1):
            console.print(f"  {i}. {step.description}")

        console.print("")

        # Execute task
        with console.status("[bold green]正在执行任务...[/bold green]", spinner="dots"):
            completed_task = await engine.execute_task(task.id)

        # Display results
        summary = engine.get_task_summary(completed_task.id)

        console.print(Panel(
            f"[bold]状态:[/bold] {completed_task.status.value}\n"
            f"[bold]进度:[/bold] {summary['progress']}\n"
            f"[bold]完成:[/bold] {summary['completed_steps']} | "
            f"[bold]失败:[/bold] {summary['failed_steps']} | "
            f"[bold]跳过:[/bold] {summary['skipped_steps']}",
            title="任务完成",
            border_style="green" if completed_task.status.value == "completed" else "yellow",
        ))

        # Display step results
        console.print("\n[bold]执行结果:[/bold]")
        for step in completed_task.plan:
            from entelechy.core.task_engine import StepStatus
            if step.status == StepStatus.COMPLETED and step.result:
                result_text = step.result.get("answer", "") if isinstance(step.result, dict) else str(step.result)
                console.print(Panel(
                    result_text[:500],
                    title=f"✅ {step.description[:40]}",
                    border_style="green",
                ))
            elif step.status == StepStatus.FAILED:
                console.print(Panel(
                    f"[red]错误: {step.error}[/red]",
                    title=f"❌ {step.description[:40]}",
                    border_style="red",
                ))
            elif step.status == StepStatus.SKIPPED:
                console.print(f"[dim]⏭️ 跳过: {step.description}[/dim]")

    finally:
        await agent.close()




@app.command()
def swarm(
    query: str = typer.Argument(..., help="Task for the swarm to solve"),
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
) -> None:
    """Launch Agent Swarm to collaboratively solve a complex task."""
    try:
        from entelechy.swarm.orchestrator import SwarmOrchestrator
    except ImportError as exc:
        console.print(Panel(
            f"[bold red]Swarm module error: {exc}[/bold red]",
            title="Error",
            border_style="red",
        ))
        raise typer.Exit(code=1)

    if config_path:
        config = AgentConfig.from_file(config_path)
    else:
        config = AgentConfig.load_default()

    console.print(Panel(
        f"[bold green]🐝 Entelechy Swarm[/bold green]\n\n"
        f"Task: {query}\n"
        f"Specialists: researcher | analyst | writer | critic",
        title="Swarm Mode",
        border_style="green",
    ))

    asyncio.run(_run_swarm(config, query))


@app.command("eval")
def eval_agent(
    cases: Path = typer.Argument(..., exists=True, readable=True, help="JSON/JSONL 任务评测集"),
    output: Path = typer.Option(Path("benchmark-report.json"), "--output", "-o", help="JSON 报告路径"),
    repeat: int = typer.Option(1, min=1, max=20, help="每个用例重复次数"),
    max_concurrent: int = typer.Option(1, min=1, max=16, help="最大并发 Agent 数"),
    auto_confirm: bool = typer.Option(False, "--auto-confirm", help="允许评测用例执行需确认工具"),
    mock: bool = typer.Option(False, "--mock", help="使用离线确定性桩 Agent（CI 冒烟，不发网络请求）"),
) -> None:
    """运行任务级 Agent 评测，并生成可用于 CI 对比的 JSON 报告。"""
    from entelechy.eval.agent_benchmark import AgentBenchmark, MockEvalAgent, load_cases

    config = AgentConfig.load_default()
    suite = load_cases(cases)

    def factory():
        if mock:
            return MockEvalAgent()
        agent = NativeAgent(config)
        if auto_confirm:
            async def approve(_tool: str, _arguments: dict) -> bool:
                return True
            agent.executor.set_confirm_callback(approve)
        return agent

    async def run_suite():
        runner = AgentBenchmark(factory, max_concurrent=max_concurrent)
        return await runner.run(suite, repeat=repeat)

    report = asyncio.run(run_suite())
    report.write_json(output)
    summary = report.summary()
    table = Table(title="Entelechy Agent Eval")
    table.add_column("Cases")
    table.add_column("Passed")
    table.add_column("Pass rate")
    table.add_column("Mean score")
    table.add_column("P95 latency")
    table.add_row(
        str(summary["total"]), str(summary["passed"]),
        f"{summary['pass_rate']:.1%}", f"{summary['mean_score']:.3f}",
        f"{summary['latency_p95']:.2f}s",
    )
    console.print(table)
    console.print(f"[dim]报告：{output.resolve()}[/dim]")
    if summary["pass_rate"] < 1.0:
        raise typer.Exit(code=1)


async def _run_swarm(config: AgentConfig, query: str) -> None:
    from entelechy.swarm.orchestrator import SwarmOrchestrator
    orchestrator = SwarmOrchestrator(config)
    try:
        with console.status("[bold green]Swarm planning...[/bold green]", spinner="dots"):
            plan = await orchestrator.plan(query)
        console.print(f"[dim]Planned specialists: {' → '.join(plan)}[/dim]\n")

        task = await orchestrator.execute(query)

        console.print("\n[bold cyan]═══ Swarm Execution Results ═══[/bold cyan]\n")
        for i, result in enumerate(task.results, 1):
            console.print(Panel(
                result["answer"],
                title=f"[{i}] {result['specialist'].upper()} — "
                      f"{result['iterations']} iterations, {result['tools']} tools",
                border_style="blue",
            ))

        # Final synthesis
        console.print("\n[bold green]═══ Final Synthesis ═══[/bold green]")
        final_answer = task.results[-1]["answer"] if task.results else "No results"
        console.print(final_answer)

    finally:
        await orchestrator.close()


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


# ---------------------------------------------------------------------------
# New feature helpers
# ---------------------------------------------------------------------------

async def _save_checkpoint(agent: NativeAgent, session_id: str) -> None:
    """Save current agent state as a checkpoint."""
    from entelechy.core.checkpoint import CheckpointManager
    import tempfile
    checkpoint_dir = tempfile.gettempdir() + "/entelechy_checkpoints"
    mgr = CheckpointManager(checkpoint_dir=checkpoint_dir)
    try:
        cid = await mgr.save(agent, session_id=session_id, label="manual")
        console.print(f"[green]✓ Checkpoint saved:[/green] {cid}")
    except Exception as exc:
        console.print(f"[red]Failed to save checkpoint: {exc}[/red]")


def _show_trace(agent: NativeAgent) -> None:
    """Display the most recent execution trace."""
    trace = agent.tracer.to_dict()
    if not trace.get("spans"):
        console.print("[dim yellow]No trace data available yet.[/dim yellow]")
        return

    table = Table(
        title=f"Execution Trace ({trace['trace_id']})",
        show_header=True,
        header_style="bold magenta",
        border_style="blue",
    )
    table.add_column("Span", style="cyan")
    table.add_column("Duration", justify="right")
    table.add_column("Status")
    table.add_column("Events", justify="center")
    table.add_column("Attributes", style="dim", max_width=40)

    for span in trace["spans"]:
        dur = f"{span['duration_ms']:.1f}ms" if span.get("duration_ms") is not None else "..."
        status_style = "green" if span["status"] == "ok" else "red"
        attrs = ", ".join(f"{k}={v}" for k, v in span.get("attributes", {}).items()) if span.get("attributes") else "-"
        table.add_row(
            span["name"],
            dur,
            f"[{status_style}]{span['status']}[/{status_style}]",
            str(len(span.get("events", []))),
            attrs[:40],
        )

    console.print(table)
    total = trace.get("total_duration_ms")
    if total:
        console.print(f"[dim]Total: {total:.1f}ms | Spans: {len(trace['spans'])}[/dim]")


async def _run_dag(agent: NativeAgent, dag_input: str, session_mgr: SessionManager, session_id: str) -> None:
    """Parse and execute a DAG task from user input.

    Simple syntax:
    - "task1 | task2" → parallel execution
    - "task1 > task2" → sequential dependency
    - "task1 > task2 | task3" → task1 runs first, then task2 and task3 in parallel
    """
    from entelechy.core.dag import DAG

    # Parse the DAG specification
    dag = DAG()
    steps = [s.strip() for s in dag_input.split(">")]

    if len(steps) < 2:
        console.print("[dim yellow]DAG 需要至少两个任务用 > 连接[/dim yellow]")
        return

    all_deps: list[str] = []
    for i, step in enumerate(steps):
        # Split parallel tasks within this step
        parallel = [s.strip() for s in step.split("|") if s.strip()]

        for task_desc in parallel:
            name = f"step_{i}_{task_desc[:10].replace(' ', '_')}"
            # Each task uses the agent's run method
            _agent = agent
            _session_mgr = session_mgr
            _session_id = session_id

            async def _make_handler(t_desc: str):
                async def _handler(**kwargs):
                    result = await _agent.run_with_tools(t_desc) if _agent.use_native_tools else await _agent.run(t_desc)
                    return result.answer
                return _handler

            handler = await _make_handler(task_desc)
            deps = all_deps.copy()  # Depend on all tasks from previous step
            dag.add_node(name, handler=handler, depends_on=deps)

        # All tasks in this step become dependencies for next step
        all_deps = [f"step_{i}_{t[:10].replace(' ', '_')}" for t in parallel]

    errors = dag.validate()
    if errors:
        console.print(f"[red]DAG validation error: {'; '.join(errors)}[/red]")
        return

    console.print(f"[cyan]Executing DAG: {len(dag._nodes)} nodes across {len(steps)} steps[/cyan]")

    try:
        with console.status("[bold green]Executing DAG...[/bold green]", spinner="dots"):
            results = await dag.execute()

        # Display results
        for name, node in results.items():
            from entelechy.core.dag import NodeStatus
            if node.status == NodeStatus.SUCCESS:
                console.print(f"[green]✓[/green] {name}: {str(node.result)[:100]}")
            elif node.status == NodeStatus.FAILED:
                console.print(f"[red]✗[/red] {name}: {node.error}")
            elif node.status == NodeStatus.SKIPPED:
                console.print(f"[yellow]⊘[/yellow] {name}: skipped")
    except Exception as exc:
        console.print(f"[red]DAG execution failed: {exc}[/red]")


def main() -> None:
    app()


def _show_permissions(agent) -> None:
    """Show current permission status."""
    from rich.table import Table
    status = agent.permissions.get_status()
    table = Table(title="Permission Status")
    table.add_column("Key", style="cyan")
    table.add_column("Value", style="green")
    for k, v in status.items():
        table.add_row(k, str(v))
    console.print(table)
    console.print("[dim]Change mode: /perm suggest | /perm auto_edit | /perm full_auto | /perm plan[/dim]")


def _set_permission_mode(agent, mode_str: str) -> None:
    """Change the permission mode."""
    from entelechy.core.permissions import PermissionMode
    mode_map = {
        "suggest": PermissionMode.SUGGEST,
        "auto_edit": PermissionMode.AUTO_EDIT,
        "full_auto": PermissionMode.FULL_AUTO,
        "plan": PermissionMode.PLAN,
    }
    mode = mode_map.get(mode_str.lower())
    if mode:
        agent.permissions.set_mode(mode)
        console.print(f"[green]✓ Permission mode set to: {mode.value}[/green]")
        if mode == PermissionMode.FULL_AUTO:
            console.print("[bold red]⚠ FULL_AUTO mode: All actions auto-approved within sandbox![/bold red]")
    else:
        console.print(f"[red]Unknown mode: {mode_str}. Use: suggest, auto_edit, full_auto, plan[/red]")


def _index_repository(agent) -> None:
    """Index the current codebase for deep understanding."""
    from entelechy.core.code_indexer import CodeIndexer
    import os
    workspace = getattr(agent.config, 'workspace', os.getcwd())
    indexer = CodeIndexer(workspace)
    with console.status("[bold green]Indexing repository..."):
        stats = indexer.index_repository()
    overview = indexer.get_repository_overview()
    console.print(f"[green]✓ Repository indexed[/green]")
    console.print(f"  Files: {overview['total_files']} | Symbols: {overview['total_symbols']} | Lines: {overview['total_lines']}")
    # Store indexer on agent for future use
    agent._code_indexer = indexer


def _sandbox_status(agent) -> None:
    """Show sandbox health and configuration."""
    import asyncio
    from rich.table import Table
    async def _check():
        return await agent.sandbox.health_check()
    health = asyncio.run(_check())
    table = Table(title="Sandbox Status")
    table.add_column("Key", style="cyan")
    table.add_column("Value", style="green")
    for k, v in health.items():
        table.add_row(k, str(v))
    console.print(table)
    if health.get("docker_available"):
        console.print("[green]✓ Docker isolation available[/green]")
    else:
        console.print("[yellow]⚠ Docker not available — using subprocess isolation[/yellow]")
        console.print("[dim]Install Docker for full sandbox isolation[/dim]")


def _manage_skills(agent) -> None:
    """Manage the skill ecosystem."""
    from entelechy.core.skill_manager import SkillManager
    import os
    workspace = getattr(agent.config, 'workspace', os.getcwd())
    mgr = SkillManager(workspace)
    skills = mgr.get_skill_list()
    if not skills:
        console.print("[dim]No skills installed. Use skill directories with SKILL.md files.[/dim]")
        return
    from rich.table import Table
    table = Table(title="Installed Skills")
    table.add_column("Name", style="cyan")
    table.add_column("Version", style="green")
    table.add_column("Description")
    table.add_column("Triggers", style="dim")
    for s in skills:
        table.add_row(s["name"], s["version"], s["description"][:50], ", ".join(s.get("triggers", [])))
    console.print(table)


def _list_sessions(agent) -> None:
    """List saved sessions."""
    from entelechy.core.session_persistence import SessionPersistence
    from rich.table import Table
    import datetime
    persist = SessionPersistence()
    sessions = persist.list_sessions()
    if not sessions:
        console.print("[dim]No saved sessions found.[/dim]")
        return
    table = Table(title="Saved Sessions")
    table.add_column("ID", style="cyan")
    table.add_column("Updated", style="green")
    table.add_column("Messages", style="yellow")
    table.add_column("Model")
    table.add_column("Tags", style="dim")
    for s in sessions[:20]:  # Show latest 20
        updated = datetime.datetime.fromtimestamp(s.updated_at).strftime("%m-%d %H:%M")
        table.add_row(s.session_id, updated, str(s.message_count), s.model, ", ".join(s.tags[:3]))
    console.print(table)
    console.print("[dim]Use /load <session_id> to restore a session[/dim]")


def _load_session(agent, session_id: str) -> None:
    """Load a saved session into the agent's conversation history."""
    from entelechy.core.session_persistence import SessionPersistence
    persist = SessionPersistence()
    data = persist.load_session(session_id)
    if data is None:
        console.print(f"[red]Session '{session_id}' not found.[/red]")
        return
    messages = SessionPersistence.deserialize_messages(data.get("messages", []))
    agent._conversation_history = messages
    meta = data.get("meta", {})
    console.print(f"[green]✓ Session loaded:[/green] {session_id} ({len(messages)} messages)")
    console.print(f"[dim]Model: {meta.get('model', '?')} | Created: {meta.get('created_at', '?')}[/dim]")


# ---------------------------------------------------------------------------
# SkillHub commands — search & browse skills
# ---------------------------------------------------------------------------

@app.command()
def skillhub(
    action: str = typer.Argument("search", help="Action: search, browse, recommend"),
    query: str = typer.Argument("", help="Search query or skill slug"),
    limit: int = typer.Option(10, "--limit", "-n", help="Number of results"),
    category: str = typer.Option("", "--category", "-c", help="Filter by category"),
    api_key: Optional[str] = typer.Option(None, "--api-key", help="SkillHub API key"),
) -> None:
    """Search and browse skills from SkillHub (skillhub.cn).

    Examples:
        entelechy skillhub search "PDF processing"
        entelechy skillhub browse --category development
        entelechy skillhub recommend "写一篇公众号文章"
    """
    import asyncio as _asyncio
    from entelechy.market.skillhub_client import SkillHubClient, SearchMethod
    from entelechy.market.skill_recommender import SkillRecommender

    if not query and action != "browse":
        console.print("[red]Please provide a search query.[/red]")
        console.print("[dim]Usage: entelechy skillhub search 'your query'[/dim]")
        raise typer.Exit(1)

    client = SkillHubClient(api_key=api_key)

    if action == "search":
        async def _do_search():
            result = await client.search(query, limit=limit, category=category or None)
            if not result.skills:
                console.print(f"[yellow]No skills found for '{query}'[/yellow]")
                console.print("[dim]Try different keywords or visit https://skillhub.cn[/dim]")
                return
            console.print(Panel(
                f"Found {result.total} skills for '{query}' (via {result.source})",
                title="SkillHub Search",
                border_style="cyan",
            ))
            for i, s in enumerate(result.skills, 1):
                score_str = f"  ★{s.score:.1f}" if s.score else ""
                dl_str = f"  ↓{s.downloads}" if s.downloads else ""
                cat_str = f"  [{s.category}]" if s.category else ""
                console.print(f"  [bold]{i}. {s.display_name}[/bold]{score_str}{dl_str}{cat_str}")
                if s.description:
                    console.print(f"     [dim]{s.description[:80]}[/dim]")
                console.print(f"     [cyan]Install: {client.get_install_command(s)}[/cyan]")

        _asyncio.run(_do_search())

    elif action == "browse":
        async def _do_browse():
            result = await client.catalog(
                limit=limit,
                category=category or None,
            )
            if not result.skills:
                console.print("[yellow]No skills found. Try with an API key for full access.[/yellow]")
                console.print("[dim]Get your key at https://www.skillhub.club[/dim]")
                return
            console.print(Panel(
                f"SkillHub Catalog ({result.total} total)",
                title="SkillHub Browse",
                border_style="cyan",
            ))
            for i, s in enumerate(result.skills, 1):
                console.print(f"  [bold]{i}. {s.display_name}[/bold]  ★{s.score:.1f}  ↓{s.downloads}")
                if s.description:
                    console.print(f"     [dim]{s.description[:80]}[/dim]")

        _asyncio.run(_do_browse())

    elif action == "recommend":
        recommender = SkillRecommender(api_key=api_key, max_recommendations=limit)

        async def _do_recommend():
            recs = await recommender.recommend(query)
            if not recs:
                console.print(f"[yellow]No recommendations for '{query}'[/yellow]")
                return
            text = recommender.format_recommendations(recs, style="cli")
            console.print(text)

        _asyncio.run(_do_recommend())

    else:
        console.print(f"[red]Unknown action: {action}[/red]")
        console.print("[dim]Use: search, browse, or recommend[/dim]")
        raise typer.Exit(1)


@app.command()
def otel(
    action: str = typer.Argument("status", help="Action: status, flush, dashboards, metrics"),
    output_dir: str = typer.Option(".", "--output", "-o", help="Output directory for dashboards"),
) -> None:
    """OpenTelemetry observability management.

    Examples:
        entelechy otel status
        entelechy otel flush
        entelechy otel dashboards --output ./grafana
        entelechy otel metrics
    """
    import asyncio as _asyncio
    from entelechy.core.otel import OtelManager, OtelConfig, OtelDashboard

    cfg = AgentConfig.load_default()
    otel_cfg = OtelConfig(
        enabled=cfg.otel_enabled,
        endpoint=cfg.otel_endpoint,
        metrics_endpoint=cfg.otel_metrics_endpoint,
        sample_rate=cfg.otel_sample_rate,
        trace_agent_runs=cfg.otel_trace_runs,
    )
    mgr = OtelManager(otel_cfg)

    if action == "status":
        status = mgr.get_status()
        table = Table(title="OpenTelemetry Status")
        table.add_column("Key", style="cyan")
        table.add_column("Value", style="green")
        for k, v in status.items():
            table.add_row(k, str(v))
        console.print(table)
        if not status.get("enabled"):
            console.print("[yellow]Observability is disabled. Set otel_enabled=true in config to enable.[/yellow]")

    elif action == "flush":
        async def _do_flush():
            results = await mgr.flush()
            traces_ok = results.get("traces") is not None
            metrics_ok = results.get("metrics") is not None
            if traces_ok or metrics_ok:
                console.print("[green]Flush complete.[/green]")
                if traces_ok:
                    console.print("  Traces exported")
                if metrics_ok:
                    console.print("  Metrics exported")
            else:
                console.print("[dim]Nothing to flush (buffers empty).[/dim]")

        _asyncio.run(_do_flush())

    elif action == "dashboards":
        import os
        os.makedirs(output_dir, exist_ok=True)
        dashboards = {
            "agent_performance": OtelDashboard.agent_performance_dashboard(),
            "evolution": OtelDashboard.evolution_dashboard(),
            "resource": OtelDashboard.resource_dashboard(),
        }
        for name, dash in dashboards.items():
            path = os.path.join(output_dir, f"{name}_dashboard.json")
            with open(path, "w") as f:
                json.dump(dash, f, indent=2)
            console.print(f"[green]Written:[/green] {path}")
        console.print(f"\n[dim]Import these JSON files into Grafana to get pre-configured dashboards.[/dim]")

    elif action == "metrics":
        summary = mgr.get_metric_summary()
        if not summary:
            console.print("[dim]No metrics collected yet.[/dim]")
            return
        table = Table(title="Metrics Summary")
        table.add_column("Metric", style="cyan")
        table.add_column("Kind", style="yellow")
        table.add_column("Value", style="green")
        table.add_column("Count", style="dim")
        for name, agg in summary.items():
            kind = agg.get("kind", "?")
            if kind == "counter":
                table.add_row(name, kind, f"{agg.get('sum', 0):.1f}", str(agg.get("count", 0)))
            elif kind == "histogram":
                table.add_row(name, kind, f"avg={agg.get('avg', 0):.1f} p95={agg.get('p95', 0):.1f}", str(agg.get("count", 0)))
            else:
                table.add_row(name, kind, f"{agg.get('last_value', 0):.1f}", str(agg.get("count", 0)))
        console.print(table)

    else:
        console.print(f"[red]Unknown action: {action}[/red]")
        console.print("[dim]Use: status, flush, dashboards, or metrics[/dim]")
        raise typer.Exit(1)


# ---------------------------------------------------------------------------
# Daemon Command — long-running agent with platform gateways
# ---------------------------------------------------------------------------

async def _run_daemon(
    config: AgentConfig,
    gateways: list[str] | None = None,
    list_only: bool = False,
) -> None:
    """Core daemon loop: init agent → init gateways → listen forever."""
    from entelechy.gateway.init_gateways import init_gateways

    agent = NativeAgent(config)
    registry = agent.gateway_registry

    if registry is None:
        console.print("[red]GatewayRegistry not initialized on agent — cannot start daemon[/red]")
        await agent.close()
        return

    # Initialize all configured gateways
    await init_gateways(agent)

    # Filter to requested gateways if --gateways specified
    if gateways:
        registered = registry.list_gateways()
        for name in registered:
            if name not in gateways and name != "cli":
                registry.unregister(name)
                console.print(f"[dim]Skipping gateway: {name}[/dim]")

    active = registry.list_gateways()
    if not active:
        console.print("[bold red]No gateways registered![/bold red]")
        console.print("[dim]Configure at least one platform in config.json or environment variables:[/dim]")
        console.print("[dim]  Feishu:   FEISHU_APP_ID + FEISHU_APP_SECRET[/dim]")
        console.print("[dim]  WeCom:    WECOM_CORP_ID + WECOM_SECRET[/dim]")
        console.print("[dim]  WeChat:   WECHAT_BRIDGE_URL or WECHAT_BRIDGE_MODE=wcferry[/dim]")
        console.print("[dim]  Telegram: TELEGRAM_BOT_TOKEN[/dim]")
        await agent.close()
        return

    if list_only:
        table = Table(title="Configured Gateways")
        table.add_column("Platform", style="cyan")
        table.add_column("Status", style="green")
        for name in active:
            table.add_row(name, "ready")
        console.print(table)
        await agent.close()
        return

    # Display startup banner
    gw_table = Table(title="🧬 Entelechy Daemon — Active Gateways")
    gw_table.add_column("Platform", style="bold cyan")
    gw_table.add_column("Status", style="green")
    for name in active:
        gw_table.add_row(name, "● listening")
    console.print(gw_table)
    console.print(Panel(
        "[bold green]Agent is running as a daemon[/bold green]\n\n"
        "Messages from configured platforms will be dispatched to the agent automatically.\n"
        "Press [bold]Ctrl+C[/bold] to gracefully shut down.",
        title="🚀 Entelechy Daemon",
        border_style="green",
    ))

    # Start all gateway listeners
    await registry.start_all()

    # Graceful shutdown via signal
    shutdown_event = asyncio.Event()

    def _signal_handler() -> None:
        shutdown_event.set()

    loop = asyncio.get_running_loop()
    for sig in (signal.SIGINT, signal.SIGTERM):
        try:
            loop.add_signal_handler(sig, _signal_handler)
        except NotImplementedError:
            pass  # Windows

    # Run listen loop in background, auto-restart on crash
    while True:
        listen_task = asyncio.create_task(registry.listen_all())
        shutdown_task = asyncio.create_task(shutdown_event.wait())

        done, pending = await asyncio.wait(
            [listen_task, shutdown_task],
            return_when=asyncio.FIRST_COMPLETED,
        )

        # Cancel pending tasks
        for t in pending:
            t.cancel()
            try:
                await t
            except asyncio.CancelledError:
                pass

        # If shutdown triggered, exit
        if shutdown_task in done:
            console.print("\n[yellow]Shutting down daemon...[/yellow]")
            await agent.close()
            console.print("[bold green]Daemon stopped. Goodbye![/bold green]")
            return

        # If listen_task finished/crashed, log and restart
        if listen_task in done:
            exc = listen_task.exception()
            if exc:
                logger.error("Gateway listeners crashed: %s", exc)
                console.print(f"[bold red]Gateway listeners crashed: {exc}[/bold red]")
            else:
                logger.warning("Gateway listeners exited unexpectedly, restarting...")
            console.print("[yellow]Restarting listeners in 15 seconds...[/yellow]")
            await asyncio.sleep(15)
            # Re-init gateways for a fresh start
            try:
                await init_gateways(agent)
                registry = agent.gateway_registry
            except Exception as init_exc:
                logger.error("Gateway re-init failed: %s", init_exc)
                console.print(f"[bold red]Gateway re-init failed: {init_exc}[/bold red]")
                await asyncio.sleep(30)


@app.command()
def gateways(
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
) -> None:
    """Interactive gateway configuration & launch.

    Opens a menu-driven interface to configure, test, and start
    platform gateways (Feishu, WeCom, WeChat, Telegram).

    Examples:
        entelechy gateways       # Open gateway configuration menu
    """
    _gateway_wizard(config_path)


def _gateway_wizard(config_path: Optional[str]) -> None:
    """Interactive gateway configuration and launch wizard."""
    import json
    from rich.prompt import Prompt, IntPrompt
    from entelechy.config import get_config_dir, ensure_config_dir

    config = AgentConfig.from_file(config_path) if config_path else AgentConfig.load_default()
    config_dir = ensure_config_dir()
    config_file = config_dir / "config.json"

    # Load existing config dict (to preserve fields not in AgentConfig)
    if config_file.exists():
        with open(config_file, "r", encoding="utf-8") as f:
            raw_cfg = json.load(f)
    else:
        raw_cfg = {}

    # Ensure top-level keys exist with correct types
    # Typed fields first (bool / int) — must NOT default to ""
    raw_cfg.setdefault("gateway_enabled", True)
    raw_cfg.setdefault("gateway_feishu_port", 8081)
    raw_cfg.setdefault("gateway_wecom_port", 8082)
    raw_cfg.setdefault("gateway_wechat_port", 8083)
    # String fields
    for key in ("gateway_feishu_app_id", "gateway_feishu_app_secret", "gateway_feishu_mode",
                "gateway_feishu_verification_token", "gateway_feishu_encrypt_key",
                "gateway_wecom_corp_id", "gateway_wecom_agent_id", "gateway_wecom_secret",
                "gateway_wecom_token", "gateway_wecom_encoding_aes_key",
                "gateway_wechat_bridge_mode", "gateway_wechat_bridge_url",
                "gateway_wechat_bridge_secret",
                "gateway_wechat_ilink_account_id", "gateway_wechat_ilink_token",
                "gateway_wechat_ilink_base_url", "gateway_wechat_ilink_home_channel",
                "gateway_telegram_bot_token",
                "gateway_webhook_host"):
        raw_cfg.setdefault(key, "")
    raw_cfg.setdefault("gateway_feishu_mode", "ws")
    raw_cfg.setdefault("gateway_wechat_bridge_mode", "ilink")

    while True:
        console.print()
        console.print(Panel(
            "[bold cyan]🧬 Entelechy Gateway 配置中心[/bold cyan]\n\n"
            "配置、测试和启动平台网关。选择一个平台进行设置：",
            border_style="cyan",
        ))

        # Build status table
        table = Table(title="Gateway 状态", border_style="dim")
        table.add_column("序号", style="bold", width=4)
        table.add_column("平台", style="cyan")
        table.add_column("状态", style="green")
        table.add_column("模式", style="yellow")
        table.add_column("关键配置", style="dim")

        # Feishu
        feishu_ok = bool(raw_cfg.get("gateway_feishu_app_id") and raw_cfg.get("gateway_feishu_app_secret"))
        feishu_mode = raw_cfg.get("gateway_feishu_mode", "ws")
        feishu_hint = f"app_id={raw_cfg.get('gateway_feishu_app_id', '')[:6]}..." if feishu_ok else "未配置"
        table.add_row("1", "飞书 / Feishu", "✅ 已配置" if feishu_ok else "❌ 未配置",
                       feishu_mode, feishu_hint)

        # WeCom
        wecom_ok = bool(raw_cfg.get("gateway_wecom_corp_id") and raw_cfg.get("gateway_wecom_secret"))
        wecom_hint = f"corp_id={raw_cfg.get('gateway_wecom_corp_id', '')[:6]}..." if wecom_ok else "未配置"
        table.add_row("2", "企业微信 / WeCom", "✅ 已配置" if wecom_ok else "❌ 未配置",
                       "webhook", wecom_hint)

        # WeChat
        wechat_ok = bool(
            raw_cfg.get("gateway_wechat_bridge_url")
            or raw_cfg.get("gateway_wechat_bridge_mode") == "wcferry"
            or raw_cfg.get("gateway_wechat_bridge_mode") == "ilink"
            or raw_cfg.get("gateway_wechat_ilink_account_id")
        )
        wechat_mode = raw_cfg.get("gateway_wechat_bridge_mode", "ilink")
        wechat_hint = "已配置" if wechat_ok else "未配置"
        if wechat_mode == "ilink" and raw_cfg.get("gateway_wechat_ilink_account_id"):
            wechat_hint = f"ilink:{raw_cfg['gateway_wechat_ilink_account_id'][:8]}..."
        table.add_row("3", "个人微信 / WeChat", "✅ 已配置" if wechat_ok else "❌ 未配置",
                       wechat_mode, wechat_hint)

        # Telegram
        tg_ok = bool(raw_cfg.get("gateway_telegram_bot_token"))
        tg_hint = f"token={raw_cfg.get('gateway_telegram_bot_token', '')[:8]}..." if tg_ok else "未配置"
        table.add_row("4", "Telegram", "✅ 已配置" if tg_ok else "❌ 未配置",
                       "polling", tg_hint)

        # Actions
        table.add_row("", "", "", "", "")
        configured_count = sum([feishu_ok, wecom_ok, wechat_ok, tg_ok])
        table.add_row("5", "🚀 启动 Daemon", f"({configured_count} 个已配置)", "", "启动所有已配置网关")
        table.add_row("6", "❌ 退出", "", "", "")

        console.print(table)

        choice = Prompt.ask("\n选择操作", choices=["1", "2", "3", "4", "5", "6"], default="6")

        if choice == "6":
            console.print("[dim]再见！[/dim]")
            return

        elif choice == "1":
            _configure_feishu(console, raw_cfg)

        elif choice == "2":
            _configure_wecom(console, raw_cfg)

        elif choice == "3":
            _configure_wechat(console, raw_cfg)

        elif choice == "4":
            _configure_telegram(console, raw_cfg)

        elif choice == "5":
            # Save config first
            _save_gateway_config(raw_cfg, config_file, console)
            console.print()
            console.print(Panel(
                f"[bold green]配置已保存[/bold green]\n\n"
                f"配置文件: [cyan]{config_file}[/cyan]\n"
                f"已配置网关: {configured_count} 个\n\n"
                f"正在启动 daemon...",
                title="🚀 启动 Entelechy Daemon",
                border_style="green",
            ))
            # Launch daemon
            try:
                asyncio.run(_run_daemon(
                    AgentConfig.from_file(str(config_file)),
                ))
            except KeyboardInterrupt:
                console.print("[bold green]Daemon 已停止[/bold green]")
            return


def _configure_feishu(console: Console, raw_cfg: dict) -> None:
    """Interactive Feishu gateway configuration."""
    from rich.prompt import Prompt, Confirm

    console.print(Panel(
        "[bold cyan]飞书 / Feishu 网关配置[/bold cyan]\n\n"
        "飞书支持两种连接模式：\n"
        "  [bold]ws[/bold] (推荐): WebSocket 长连接，无需公网 IP，本地开发首选\n"
        "  [bold]webhook[/bold]: HTTP 回调，需要公网 IP 或内网穿透\n\n"
        "准备工作：\n"
        "  1. 前往 [bold]https://open.feishu.cn[/bold] 创建企业自建应用\n"
        "  2. 获取 App ID 和 App Secret\n"
        "  3. 在「事件与回调」中选择长连接或配置回调 URL\n"
        "  4. 订阅 [bold]im.message.receive_v1[/bold] 事件",
        border_style="cyan",
    ))

    app_id = Prompt.ask("App ID", default=raw_cfg.get("gateway_feishu_app_id", ""))
    app_secret = Prompt.ask("App Secret", default=raw_cfg.get("gateway_feishu_app_secret", ""))

    raw_cfg["gateway_feishu_app_id"] = app_id
    raw_cfg["gateway_feishu_app_secret"] = app_secret

    _mode_map = {"1": "ws", "2": "webhook"}
    _default_mode_key = "1" if raw_cfg.get("gateway_feishu_mode", "ws") == "ws" else "2"
    console.print("  [bold]1[/bold]. WebSocket 长连接（推荐，无需公网IP）")
    console.print("  [bold]2[/bold]. Webhook 回调（需公网IP或内网穿透）")
    mode_key = Prompt.ask("选择连接模式", choices=["1", "2"], default=_default_mode_key)
    mode = _mode_map[mode_key]
    raw_cfg["gateway_feishu_mode"] = mode

    if mode == "webhook":
        token = Prompt.ask("Verification Token (可留空)", default=raw_cfg.get("gateway_feishu_verification_token", ""))
        encrypt = Prompt.ask("Encrypt Key (可留空)", default=raw_cfg.get("gateway_feishu_encrypt_key", ""))
        raw_cfg["gateway_feishu_verification_token"] = token
        raw_cfg["gateway_feishu_encrypt_key"] = encrypt

    console.print("[green]✓ 飞书网关配置完成[/green]")


def _configure_wecom(console: Console, raw_cfg: dict) -> None:
    """Interactive WeCom gateway configuration."""
    from rich.prompt import Prompt

    console.print(Panel(
        "[bold cyan]企业微信 / WeCom 网关配置[/bold cyan]\n\n"
        "准备工作：\n"
        "  1. 前往 [bold]https://work.weixin.qq.com[/bold] 创建自建应用\n"
        "  2. 获取 Corp ID、Agent ID 和 Secret\n"
        "  3. 配置接收消息的回调 URL（需要公网 IP）",
        border_style="cyan",
    ))

    corp_id = Prompt.ask("Corp ID", default=raw_cfg.get("gateway_wecom_corp_id", ""))
    agent_id = Prompt.ask("Agent ID", default=raw_cfg.get("gateway_wecom_agent_id", ""))
    secret = Prompt.ask("Secret", default=raw_cfg.get("gateway_wecom_secret", ""))
    token = Prompt.ask("Callback Token (可留空)", default=raw_cfg.get("gateway_wecom_token", ""))
    aes_key = Prompt.ask("EncodingAESKey (可留空)", default=raw_cfg.get("gateway_wecom_encoding_aes_key", ""))

    raw_cfg["gateway_wecom_corp_id"] = corp_id
    raw_cfg["gateway_wecom_agent_id"] = agent_id
    raw_cfg["gateway_wecom_secret"] = secret
    raw_cfg["gateway_wecom_token"] = token
    raw_cfg["gateway_wecom_encoding_aes_key"] = aes_key

    console.print("[green]✓ 企业微信网关配置完成[/green]")


def _configure_wechat(console: Console, raw_cfg: dict) -> None:
    """Interactive WeChat (personal) gateway configuration."""
    from rich.prompt import Prompt

    console.print(Panel(
        "[bold cyan]个人微信 / WeChat 网关配置[/bold cyan]\n\n"
        "支持三种桥接模式：\n"
        "  [bold]ilink[/bold] (推荐): 微信官方 iLink Bot API，扫码即用，无需额外服务\n"
        "  [bold]webhook[/bold]: 通过外部桥接服务转发消息\n"
        "  [bold]wcferry[/bold]: 通过 WeChatFerry 本地桥接（仅 Windows）",
        border_style="cyan",
    ))


def _configure_wechat_ilink(console: Console, raw_cfg: dict) -> None:
    """Interactive iLink binding flow with QR code generation and polling."""
    import glob, os, json as _json, time

    from rich.prompt import Prompt, Confirm
    from rich.progress import Progress, SpinnerColumn, TextColumn

    # Step 1: Check for saved accounts
    accounts_dir = os.path.expanduser("~/.config/entelechy/weixin_accounts")
    saved = glob.glob(os.path.join(accounts_dir, "*.json")) if os.path.isdir(accounts_dir) else []
    if saved:
        latest = max(saved, key=os.path.getmtime)
        with open(latest, "r", encoding="utf-8") as f:
            acc = _json.load(f)
        console.print(f"[dim]已发现绑定账号: {acc.get('account_id', '')[:8]}...[/dim]")
        use_saved = Confirm.ask("使用已绑定的账号？", default=True)
        if use_saved:
            raw_cfg["gateway_wechat_ilink_account_id"] = acc.get("account_id", "")
            raw_cfg["gateway_wechat_ilink_token"] = acc.get("token", "")
            raw_cfg["gateway_wechat_ilink_base_url"] = acc.get("base_url", "https://ilinkai.weixin.qq.com")
            raw_cfg["gateway_wechat_ilink_home_channel"] = acc.get("home_channel", "")
            console.print("[green]✓ 个人微信网关配置完成（使用已绑定账号）[/green]")
            return

    # Step 2: Ask for manual credentials or proceed to QR binding
    console.print("\n[bold]iLink 绑定方式：[/bold]")
    console.print("  [bold]1[/bold]. 扫码绑定（推荐，自动获取凭证）")
    console.print("  [bold]2[/bold]. 手动输入 Account ID 和 Token")
    bind_choice = Prompt.ask("选择绑定方式", choices=["1", "2"], default="1")

    if bind_choice == "2":
        account_id = Prompt.ask("iLink Account ID", default=raw_cfg.get("gateway_wechat_ilink_account_id", ""))
        token = Prompt.ask("iLink Token", default=raw_cfg.get("gateway_wechat_ilink_token", ""))
        home_channel = Prompt.ask("Home Channel (可留空)", default=raw_cfg.get("gateway_wechat_ilink_home_channel", ""))
        raw_cfg["gateway_wechat_ilink_account_id"] = account_id
        raw_cfg["gateway_wechat_ilink_token"] = token
        raw_cfg["gateway_wechat_ilink_home_channel"] = home_channel
        console.print("[green]✓ 个人微信网关配置完成[/green]")
        return

    # Step 3: Interactive QR code binding loop
    base_url = raw_cfg.get("gateway_wechat_ilink_base_url", "https://ilinkai.weixin.qq.com") or "https://ilinkai.weixin.qq.com"
    _ILINK_HEADERS = {
        "iLink-App-Id": "bot",
        "iLink-App-ClientVersion": "66048",
    }

    while True:
        try:
            import httpx
        except ImportError:
            console.print("[red]需要 httpx 库，请运行: pip install httpx[/red]")
            return

        # Generate QR code
        console.print("\n[dim]正在获取二维码...[/dim]")
        try:
            resp = httpx.get(
                f"{base_url}/ilink/bot/get_bot_qrcode?bot_type=3",
                headers=_ILINK_HEADERS,
                timeout=10.0,
            )
            qr_data = _json.loads(resp.text)
        except Exception as exc:
            console.print(f"[red]获取二维码失败: {exc}[/red]")
            retry = Confirm.ask("重试？", default=True)
            if retry:
                continue
            return

        qrcode_value = qr_data.get("qrcode", "")
        qrcode_img = qr_data.get("qrcode_img_content", "")
        if not qrcode_value:
            console.print(f"[red]二维码数据异常: {qr_data}[/red]")
            retry = Confirm.ask("重试？", default=True)
            if retry:
                continue
            return

        scan_url = f"https://liteapp.weixin.qq.com/q/7GiQu1?qrcode={qrcode_value}&bot_type=3"

        console.print()
        console.print(Panel(
            f"[bold green]📱 请使用微信扫描以下链接绑定[/bold green]\n\n"
            f"[bold cyan]{scan_url}[/bold cyan]\n\n"
            f"[dim]提示：在微信中打开此链接，或截图后用微信扫一扫识别[/dim]",
            title="🧬 iLink 微信绑定",
            border_style="green",
        ))

        if qrcode_img:
            console.print(f"[dim]二维码图片: {qrcode_img}[/dim]")

        # Poll for binding status
        console.print("[dim]等待扫码中...（每5秒检查一次）[/dim]")
        bound = False
        poll_start = time.time()
        max_poll_seconds = 120  # 2 minutes per QR code

        with Progress(
            SpinnerColumn(),
            TextColumn("[progress.description]{task.description}"),
            console=console,
            transient=True,
        ) as progress:
            task = progress.add_task("等待扫码...", total=None)
            while time.time() - poll_start < max_poll_seconds:
                import time as _t
                _t.sleep(5)
                try:
                    status_resp = httpx.get(
                        f"{base_url}/ilink/bot/get_qrcode_status?qrcode={qrcode_value}",
                        headers=_ILINK_HEADERS,
                        timeout=10.0,
                    )
                    status_data = _json.loads(status_resp.text)
                except Exception:
                    continue

                status = status_data.get("status")
                if status == "confirmed":
                    # Binding succeeded!
                    account_id = status_data.get("ilink_bot_id", "")
                    token = status_data.get("bot_token", "")
                    new_base_url = status_data.get("baseurl", "")
                    user_id = status_data.get("ilink_user_id", "")

                    raw_cfg["gateway_wechat_ilink_account_id"] = account_id
                    raw_cfg["gateway_wechat_ilink_token"] = token
                    if new_base_url:
                        raw_cfg["gateway_wechat_ilink_base_url"] = new_base_url
                        base_url = new_base_url

                    # Save credentials to disk
                    os.makedirs(accounts_dir, exist_ok=True)
                    account_file = os.path.join(accounts_dir, f"{account_id}.json")
                    with open(account_file, "w", encoding="utf-8") as f:
                        _json.dump({
                            "account_id": account_id,
                            "token": token,
                            "base_url": new_base_url or base_url,
                            "user_id": user_id,
                            "home_channel": raw_cfg.get("gateway_wechat_ilink_home_channel", ""),
                            "created_at": time.time(),
                        }, f, indent=2, ensure_ascii=False)

                    progress.update(task, description="[green]✓ 绑定成功！[/green]")
                    bound = True
                    break

                elif status == "expired":
                    progress.update(task, description="[yellow]二维码已过期[/yellow]")
                    break

                elif status == "scaned":
                    progress.update(task, description="[cyan]已扫码，等待确认...[/cyan]")

                elif status == "scaned_but_redirect":
                    redirect = status_data.get("redirect_host", "")
                    if redirect:
                        base_url = redirect
                    redirect_token = status_data.get("bot_token", "")
                    if redirect_token:
                        _ILINK_HEADERS["iLink-Bot-Token"] = redirect_token
                    progress.update(task, description="[cyan]已扫码(重定向)，等待确认...[/cyan]")

        if bound:
            console.print()
            console.print(Panel(
                f"[bold green]✓ 微信绑定成功！[/bold green]\n\n"
                f"Account ID: [cyan]{account_id[:8]}...[/cyan]\n"
                f"凭证已自动保存",
                border_style="green",
            ))
            console.print("[green]✓ 个人微信网关配置完成[/green]")
            return

        # QR expired or timeout — ask user what to do
        console.print()
        console.print("[bold]1[/bold]. 重新生成二维码（继续绑定）")
        console.print("[bold]2[/bold]. 跳过（启动 daemon 时再绑定）")
        retry_choice = Prompt.ask("二维码已过期或超时，选择操作", choices=["1", "2"], default="1")
        if retry_choice == "1":
            continue  # regenerate QR code
        else:
            console.print("[dim]已跳过绑定，启动 daemon 时将自动生成二维码[/dim]")
            return

    _mode_map = {"1": "ilink", "2": "webhook", "3": "wcferry"}
    _cur_mode = raw_cfg.get("gateway_wechat_bridge_mode", "ilink")
    _default_mode_key = {"ilink": "1", "webhook": "2", "wcferry": "3"}.get(_cur_mode, "1")
    console.print("  [bold]1[/bold]. iLink Bot API（推荐，扫码即用，无需额外服务）")
    console.print("  [bold]2[/bold]. Webhook（通过外部桥接服务转发消息）")
    console.print("  [bold]3[/bold]. WeChatFerry（仅 Windows，本地桥接）")
    mode_key = Prompt.ask("选择桥接模式", choices=["1", "2", "3"], default=_default_mode_key)
    mode = _mode_map[mode_key]
    raw_cfg["gateway_wechat_bridge_mode"] = mode

    if mode == "ilink":
        _configure_wechat_ilink(console, raw_cfg)

    elif mode == "webhook":
        url = Prompt.ask("Bridge URL", default=raw_cfg.get("gateway_wechat_bridge_url", ""))
        raw_cfg["gateway_wechat_bridge_url"] = url

        secret = Prompt.ask("Auth Secret (可留空)", default=raw_cfg.get("gateway_wechat_bridge_secret", ""))
        raw_cfg["gateway_wechat_bridge_secret"] = secret

    console.print("[green]✓ 个人微信网关配置完成[/green]")


def _configure_telegram(console: Console, raw_cfg: dict) -> None:
    """Interactive Telegram gateway configuration."""
    from rich.prompt import Prompt

    console.print(Panel(
        "[bold cyan]Telegram 网关配置[/bold cyan]\n\n"
        "准备工作：\n"
        "  1. 在 Telegram 中找 [bold]@BotFather[/bold] 创建 Bot\n"
        "  2. 获取 Bot Token",
        border_style="cyan",
    ))

    token = Prompt.ask("Bot Token", default=raw_cfg.get("gateway_telegram_bot_token", ""))
    raw_cfg["gateway_telegram_bot_token"] = token

    console.print("[green]✓ Telegram 网关配置完成[/green]")


def _save_gateway_config(raw_cfg: dict, config_file: Path, console: Console) -> None:
    """Save gateway config back to config.json, merging with existing."""
    import json

    # Read existing file to preserve non-gateway settings
    existing = {}
    if config_file.exists():
        try:
            with open(config_file, "r", encoding="utf-8") as f:
                existing = json.load(f)
        except (json.JSONDecodeError, OSError):
            pass

    # Merge gateway fields into existing
    # Skip empty-string values for bool/int fields to avoid Pydantic validation errors
    _BOOL_KEYS = {"gateway_enabled"}
    _INT_KEYS = {"gateway_feishu_port", "gateway_wecom_port", "gateway_wechat_port"}
    gateway_keys = [k for k in raw_cfg if k.startswith("gateway_")]
    for key in gateway_keys:
        val = raw_cfg[key]
        if val == "" and (key in _BOOL_KEYS or key in _INT_KEYS):
            # Don't overwrite existing valid value with empty string
            if key in existing and existing[key] != "":
                continue
            # Skip writing empty string for typed fields altogether
            continue
        existing[key] = val

    config_file.parent.mkdir(parents=True, exist_ok=True)
    with open(config_file, "w", encoding="utf-8") as f:
        json.dump(existing, f, indent=2, ensure_ascii=False)

    try:
        import os
        os.chmod(config_file, 0o600)
    except (OSError, AttributeError):
        pass

    console.print(f"[dim]配置已保存: {config_file}[/dim]")


@app.command()
def daemon(
    config_path: Optional[str] = typer.Option(None, "--config", help="Path to config file"),
    gateways: Optional[str] = typer.Option(
        None, "--gateways", "-g",
        help="Comma-separated list of gateways to enable (e.g. feishu,wecom). Default: all configured.",
    ),
    list_gateways: bool = typer.Option(
        False, "--list", "-l",
        help="List configured gateways and exit.",
    ),
    log_level: str = typer.Option("INFO", "--log-level", help="Log level: DEBUG, INFO, WARNING"),
) -> None:
    """Run Entelechy as a long-lived daemon with platform gateways.

    Starts the agent and listens for messages on all configured platforms
    (Feishu, WeCom, WeChat, Telegram). The agent processes each incoming
    message through its ReAct loop and sends the response back.

    Examples:
        entelechy daemon                          # Start with all configured gateways
        entelechy daemon --gateways feishu,wecom  # Only start Feishu and WeCom
        entelechy daemon --list                   # Show which gateways are configured
        entelechy daemon --log-level DEBUG        # Verbose logging
    """
    _setup_logging(log_level)

    if config_path:
        config = AgentConfig.from_file(config_path)
    else:
        config = AgentConfig.load_default()

    # Check API key
    if not config.llm.api_key and config.llm.provider != "local":
        console.print(_api_key_error_panel())
        raise typer.Exit(code=1)

    gw_list = [g.strip() for g in gateways.split(",")] if gateways else None

    import time as _time
    while True:
        try:
            asyncio.run(_run_daemon(config, gateways=gw_list, list_only=list_gateways))
        except KeyboardInterrupt:
            console.print("[bold green]Daemon interrupted. Goodbye![/bold green]")
            break
        except Exception as exc:
            console.print(f"[bold red]Daemon crashed: {exc}[/bold red]")
            console.print("[yellow]Restarting in 30 seconds...[/yellow]")
            _time.sleep(30)
        else:
            if list_gateways:
                # --list is a one-shot inspection: exit instead of restarting.
                break
            console.print("[yellow]Daemon exited normally. Restarting in 10 seconds...[/yellow]")
            _time.sleep(10)


if __name__ == "__main__":
    main()


# ── Service (LaunchAgent / systemd) ──────────────────────────────────────────

_PLIST_NAME = "com.entelechy.daemon"
_PLIST_DIR = Path.home() / "Library" / "LaunchAgents"
_SYSTEMD_DIR = Path("/etc/systemd/system")


def _get_launch_agent_plist_path() -> Path:
    return _PLIST_DIR / f"{_PLIST_NAME}.plist"


def _entelechy_bin() -> str:
    """Locate the entelechy CLI: prefer the project venv, then PATH."""
    import shutil

    proj_venv = Path(__file__).resolve().parent.parent / ".venv" / "bin" / "entelechy"
    if proj_venv.exists():
        return str(proj_venv)
    return shutil.which("entelechy") or "/usr/local/bin/entelechy"


# Secrets that may be migrated out of a legacy plist's EnvironmentVariables
# into the OS keychain. The account name is exactly what the runtime reads
# (llm provider id, or the gateway account names in init_gateways.py).
_LEGACY_ENV_TO_ACCOUNT = {
    "AGNES_API_KEY": "agnes",
    "OPENAI_API_KEY": "openai",
    "ANTHROPIC_API_KEY": "anthropic",
    "DEEPSEEK_API_KEY": "deepseek",
    "KIMI_API_KEY": "kimi",
    "DASHSCOPE_API_KEY": "dashscope",
    "ZHIPU_API_KEY": "zhipu",
    "MINIMAX_API_KEY": "minimax",
    "ARK_API_KEY": "ark",
    "FEISHU_APP_SECRET": "feishu",
    "WECOM_SECRET": "wecom",
    "TELEGRAM_BOT_TOKEN": "telegram",
    "WECHAT_ILINK_TOKEN": "wechat_ilink",
}


def _migrate_legacy_plist_secrets(plist_path: Path) -> None:
    """Move secrets embedded in a legacy plist's EnvironmentVariables into the
    OS keychain, then back up the legacy plist.

    Early plists (written before the keychain integration) hard-coded API keys
    and app secrets in plain text with default 644 permissions — readable by
    any local user. The LaunchAgent environment does not inherit the shell, so
    the keychain is the correct home for these values; config loading already
    falls back to ``secrets_store.get_secret``.
    """
    import plistlib

    if not plist_path.exists():
        return
    try:
        with open(plist_path, "rb") as f:
            data = plistlib.load(f)
    except Exception as exc:  # pragma: no cover - defensive
        logger.warning("Cannot parse legacy plist %s: %s", plist_path, exc)
        return
    env = data.get("EnvironmentVariables") or {}
    migrated: list[str] = []
    for var, account in _LEGACY_ENV_TO_ACCOUNT.items():
        value = env.get(var)
        if not value:
            continue
        try:
            from entelechy.secrets_store import get_secret, set_secret

            if get_secret(account):
                continue  # keychain already has a value — never overwrite
            set_secret(account, str(value))
            migrated.append(f"{var} -> keychain[{account}]")
        except Exception as exc:  # pragma: no cover - defensive
            logger.warning("keychain migration of %s failed: %s", var, exc)
    if not migrated:
        return
    import time as _time

    backup = plist_path.with_name(f"{plist_path.stem}.legacy-{_time.strftime('%Y%m%d-%H%M%S')}.bak")
    backup.write_bytes(plist_path.read_bytes())
    console.print(
        f"[yellow]Migrated {len(migrated)} secret(s) to the macOS keychain "
        f"(never stored in the plist again):[/yellow]"
    )
    for m in migrated:
        console.print(f"  [dim]• {m}[/dim]")
    console.print(f"[dim]Legacy plist backed up to: {backup}[/dim]")


def _generate_launch_agent_plist() -> str:
    """Generate a macOS LaunchAgent plist for entelechy daemon.

    Secrets are deliberately NOT embedded here — the daemon resolves them from
    config.json + the OS keychain (launchd does not inherit shell env vars).
    """
    import plistlib

    log_path = Path.home() / ".config" / "entelechy" / "daemon.log"
    plist_data = {
        "Label": _PLIST_NAME,
        "ProgramArguments": [_entelechy_bin(), "daemon"],
        "WorkingDirectory": str(Path.home()),
        "StandardOutPath": str(log_path),
        "StandardErrorPath": str(log_path),
        "RunAtLoad": True,
        # Crash-loop protection: at least 10s between auto-restarts.
        "ThrottleInterval": 10,
        "KeepAlive": True,
        "ProcessType": "Background",
        "EnvironmentVariables": {"PATH": "/usr/local/bin:/usr/bin:/bin"},
    }
    return plistlib.dumps(plist_data).decode("utf-8")


def _generate_systemd_unit() -> str:
    """Generate a systemd unit file for entelechy daemon."""
    import shutil
    entelechy_bin = shutil.which("entelechy") or "/usr/local/bin/entelechy"
    config_path = Path.home() / ".config" / "entelechy" / "config.json"
    unit = f"""[Unit]
Description=Entelechy AI Agent Daemon
After=network-online.target
Wants=network-online.target

[Service]
Type=simple
ExecStart={entelechy_bin} daemon
WorkingDirectory={Path.home()}
Restart=always
RestartSec=5
Environment=PATH=/opt/anaconda3/bin:/usr/local/bin:/usr/bin:/bin

[Install]
WantedBy=multi-user.target
"""
    return unit


@app.command()
def service(
    action: str = typer.Argument(
        ..., help="Action: install, uninstall, start, stop, status, log"
    ),
) -> None:
    """Manage Entelechy as a system service (auto-start on boot).

    macOS uses LaunchAgent; Linux uses systemd.

    Actions:
        install   — Register and enable the service (auto-start on login)
        uninstall — Remove the service
        start     — Start the service now
        stop      — Stop the service now
        status    — Check if the service is running
        log       — Tail the daemon log
    """
    import platform
    import subprocess

    is_macos = platform.system() == "Darwin"

    if action == "install":
        if is_macos:
            plist_content = _generate_launch_agent_plist()
            plist_path = _get_launch_agent_plist_path()
            # Security: before overwriting, move any plaintext secrets that a
            # legacy plist embedded into EnvironmentVariables into the keychain.
            _migrate_legacy_plist_secrets(plist_path)
            _PLIST_DIR.mkdir(parents=True, exist_ok=True)
            plist_path.write_text(plist_content, encoding="utf-8")
            # Load and start
            subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
            result = subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True, text=True)
            if result.returncode == 0:
                console.print(Panel(
                    f"[bold green]✓ Service installed and started[/bold green]\n\n"
                    f"plist: [cyan]{plist_path}[/cyan]\n"
                    f"Will auto-start on login.\n"
                    f"Use [bold]entelechy service status[/bold] to check.",
                    title="🧬 Entelechy Service",
                    border_style="green",
                ))
            else:
                console.print(Panel(
                    f"[bold red]✗ Failed to load service[/bold red]\n\n{result.stderr}",
                    title="🧬 Entelechy Service",
                    border_style="red",
                ))
        else:
            # Linux — systemd
            unit_content = _generate_systemd_unit()
            unit_path = _SYSTEMD_DIR / "entelechy.service"
            try:
                unit_path.write_text(unit_content, encoding="utf-8")
            except PermissionError:
                console.print("[bold red]Need sudo to install systemd unit. Run:[/bold red]")
                console.print(f"  sudo tee {unit_path} <<< '{unit_content}'")
                raise typer.Exit(code=1)
            subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
            subprocess.run(["systemctl", "enable", "entelechy"], capture_output=True)
            subprocess.run(["systemctl", "start", "entelechy"], capture_output=True)
            console.print(Panel(
                "[bold green]✓ Service installed and started[/bold green]\n\n"
                f"unit: [cyan]{unit_path}[/cyan]\n"
                "Use [bold]entelechy service status[/bold] to check.",
                title="🧬 Entelechy Service",
                border_style="green",
            ))

    elif action == "uninstall":
        if is_macos:
            plist_path = _get_launch_agent_plist_path()
            if plist_path.exists():
                subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
                plist_path.unlink()
                console.print("[bold green]✓ Service uninstalled[/bold green]")
            else:
                console.print("[dim]Service not installed[/dim]")
        else:
            subprocess.run(["systemctl", "stop", "entelechy"], capture_output=True)
            subprocess.run(["systemctl", "disable", "entelechy"], capture_output=True)
            unit_path = _SYSTEMD_DIR / "entelechy.service"
            if unit_path.exists():
                try:
                    unit_path.unlink()
                except PermissionError:
                    console.print(f"[bold red]Need sudo: sudo rm {unit_path}[/bold red]")
                    raise typer.Exit(code=1)
            subprocess.run(["systemctl", "daemon-reload"], capture_output=True)
            console.print("[bold green]✓ Service uninstalled[/bold green]")

    elif action == "start":
        if is_macos:
            plist_path = _get_launch_agent_plist_path()
            if not plist_path.exists():
                console.print("[bold red]Service not installed. Run: entelechy service install[/bold red]")
                raise typer.Exit(code=1)
            subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
            result = subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True, text=True)
            if result.returncode == 0:
                console.print("[bold green]✓ Service started[/bold green]")
            else:
                console.print(f"[bold red]✗ Failed: {result.stderr}[/bold red]")
        else:
            subprocess.run(["systemctl", "start", "entelechy"], capture_output=True)
            console.print("[bold green]✓ Service started[/bold green]")

    elif action == "restart":
        if is_macos:
            plist_path = _get_launch_agent_plist_path()
            if not plist_path.exists():
                console.print("[bold red]Service not installed. Run: entelechy service install[/bold red]")
                raise typer.Exit(code=1)
            subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
            result = subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True, text=True)
            if result.returncode == 0:
                console.print("[bold green]✓ Service restarted[/bold green]")
            else:
                console.print(f"[bold red]✗ Failed: {result.stderr}[/bold red]")
        else:
            subprocess.run(["systemctl", "restart", "entelechy"], capture_output=True)
            console.print("[bold green]✓ Service restarted[/bold green]")

    elif action == "restart":
        if is_macos:
            plist_path = _get_launch_agent_plist_path()
            if not plist_path.exists():
                console.print("[bold red]Service not installed. Run: entelechy service install[/bold red]")
                raise typer.Exit(code=1)
            subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
            result = subprocess.run(["launchctl", "load", str(plist_path)], capture_output=True, text=True)
            if result.returncode == 0:
                console.print("[bold green]✓ Service restarted[/bold green]")
            else:
                console.print(f"[bold red]✗ Failed: {result.stderr}[/bold red]")
        else:
            subprocess.run(["systemctl", "restart", "entelechy"], capture_output=True)
            console.print("[bold green]✓ Service restarted[/bold green]")

    elif action == "stop":
        if is_macos:
            plist_path = _get_launch_agent_plist_path()
            subprocess.run(["launchctl", "unload", str(plist_path)], capture_output=True)
            console.print("[bold green]✓ Service stopped[/bold green]")
        else:
            subprocess.run(["systemctl", "stop", "entelechy"], capture_output=True)
            console.print("[bold green]✓ Service stopped[/bold green]")

    elif action == "status":
        if is_macos:
            plist_path = _get_launch_agent_plist_path()
            installed = plist_path.exists()
            # Check if loaded
            result = subprocess.run(
                ["launchctl", "list", _PLIST_NAME],
                capture_output=True, text=True,
            )
            running = result.returncode == 0 and "PID" in result.stdout
            if installed and running:
                # Extract PID
                pid_line = [l for l in result.stdout.splitlines() if "PID" in l]
                pid = pid_line[0].split("=")[-1].strip().rstrip(";") if pid_line else "?"
                console.print(Panel(
                    f"[bold green]● Running[/bold green] (PID {pid})\n"
                    f"plist: {plist_path}",
                    title="🧬 Entelechy Service",
                    border_style="green",
                ))
            elif installed:
                console.print(Panel(
                    "[bold yellow]● Installed but not running[/bold yellow]\n"
                    f"plist: {plist_path}\n"
                    "Run [bold]entelechy service start[/bold] to start.",
                    title="🧬 Entelechy Service",
                    border_style="yellow",
                ))
            else:
                console.print(Panel(
                    "[dim]● Not installed[/dim]\n"
                    "Run [bold]entelechy service install[/bold] to set up.",
                    title="🧬 Entelechy Service",
                    border_style="dim",
                ))
        else:
            subprocess.run(["systemctl", "status", "entelechy", "--no-pager"])

    elif action == "log":
        log_path = Path.home() / ".config" / "entelechy" / "daemon.log"
        if not log_path.exists():
            console.print(f"[dim]No log file at {log_path}[/dim]")
            console.print("[dim]Start the service first: entelechy service start[/dim]")
            raise typer.Exit(code=0)
        # Tail last 50 lines
        result = subprocess.run(
            ["tail", "-n", "50", str(log_path)],
            capture_output=True, text=True,
        )
        if result.stdout:
            console.print(Panel(result.stdout, title="🧬 Entelechy Daemon Log", border_style="dim"))
        else:
            console.print("[dim]Log is empty[/dim]")

    else:
        console.print(f"[bold red]Unknown action: {action}[/bold red]")
        console.print("Valid actions: install, uninstall, start, stop, status, log")
        raise typer.Exit(code=1)
