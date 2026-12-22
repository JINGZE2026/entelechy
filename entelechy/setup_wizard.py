"""Interactive first-time setup wizard for Entelechy."""
from __future__ import annotations

import json
import os
from pathlib import Path

from rich.console import Console
from rich.panel import Panel
from rich.prompt import Confirm, Prompt
from rich.table import Table

from entelechy.config import PROVIDER_PRESETS, get_config_dir

console = Console()


def is_first_run() -> bool:
    """Check if this is the first run (no config file exists)."""
    config_path = get_config_dir() / "config.json"
    return not config_path.exists()


def _show_provider_menu() -> str:
    """Display provider selection menu and return chosen provider key."""
    console.print("\n")
    console.print(
        Panel(
            "🧬 欢迎配置 Entelechy — 自进化 AI 智能体\n\n"
            "首次运行需要配置大模型连接。支持国内外主流模型，选择最适合你的即可。",
            title="首次配置向导",
            border_style="cyan",
            padding=(1, 2),
        )
    )

    console.print("\n[bold]Step 1/3: 选择模型提供商[/bold]\n")

    table = Table(show_header=False, border_style="dim")
    table.add_column("编号", style="bold cyan", justify="right")
    table.add_column("提供商", style="white")
    table.add_column("代表模型", style="dim")

    providers = list(PROVIDER_PRESETS.keys())
    for i, key in enumerate(providers, 1):
        preset = PROVIDER_PRESETS[key]
        table.add_row(
            f"[{i}]",
            f"{preset['emoji']} {preset['name']}",
            ", ".join(preset["models"][:2]),
        )

    console.print(table)

    choices = [str(i) for i in range(1, len(providers) + 1)]
    choice = Prompt.ask("请选择", choices=choices, show_choices=False)
    return providers[int(choice) - 1]


def _ask_api_key(provider: str) -> str | None:
    """Ask for API key, with env fallback."""
    preset = PROVIDER_PRESETS[provider]
    env_key = preset["env_key"]

    console.print("\n[bold]Step 2/3: 配置 API Key[/bold]")
    console.print(f"  提供商: [cyan]{preset['name']}[/cyan]")
    if env_key:
        console.print(f"  环境变量: [dim]{env_key}[/dim]")

    # Try to read from environment
    env_value = os.getenv(env_key) if env_key else None
    if env_value:
        console.print("  [green]✓ 检测到环境变量已设置[/green]")
        if Confirm.ask("  使用环境变量中的 API Key?", default=True):
            return env_value

    if provider == "local":
        console.print("  [dim]本地模型无需 API Key，按 Enter 跳过[/dim]")
        return None

    api_key = Prompt.ask("  请输入 API Key", password=True)
    return api_key if api_key else None


def _ask_model(provider: str) -> str:
    """Ask user to select a model."""
    preset = PROVIDER_PRESETS[provider]
    models = preset["models"]
    default = preset.get("default_model", models[0])

    console.print("\n[bold]Step 3/3: 选择模型[/bold]")
    console.print("  可用模型:\n")

    for i, model in enumerate(models, 1):
        marker = "  (推荐)" if model == default else ""
        console.print(f"    [{i}] {model}{marker}")

    choice = Prompt.ask(
        "  请选择",
        choices=[str(i) for i in range(1, len(models) + 1)],
        default=str(models.index(default) + 1),
        show_choices=False,
    )
    return models[int(choice) - 1]


def _ask_base_url(provider: str) -> str | None:
    """Ask for custom base URL."""
    preset = PROVIDER_PRESETS[provider]
    default_url = preset["base_url"]

    if provider == "local":
        custom = Prompt.ask(
            "  本地模型地址",
            default=default_url,
        )
        return custom

    if provider == "azure":
        console.print("  [yellow]Azure 需要填写完整的部署 URL[/yellow]")
        custom = Prompt.ask(
            "  Azure OpenAI 部署 URL",
            default=default_url,
        )
        return custom

    # Other providers use default URL
    return default_url


def run_wizard() -> Path:
    """Run the interactive first-time setup wizard. Returns path to saved config."""
    provider = _show_provider_menu()
    api_key = _ask_api_key(provider)
    model = _ask_model(provider)
    base_url = _ask_base_url(provider)

    config = {
        "llm": {
            "provider": provider,
            "model": model,
            "api_key": api_key,
            "base_url": base_url,
            "temperature": 0.7,
            "max_tokens": 4096,
            "timeout": 60.0,
            "retries": 3,
        },
        "memory": {
            "working_window": 10,
            "db_path": str(get_config_dir() / "entelechy.db"),
            "recall_top_k": 5,
            "time_decay_hours": 168.0,
        },
        "evolution": {
            "skill_dir": str(get_config_dir() / "skills"),
            "complexity_threshold": 0.6,
            "optimize_min_calls": 3,
            "optimize_success_threshold": 0.8,
        },
        "tools": {
            "default_timeout": 30.0,
            "code_execute_timeout": 30.0,
            "code_allowed_commands": ["python", "python3", "pip"],
            "require_confirm_for": ["code_execute", "file_write", "file_delete"],
        },
        "log_level": "INFO",
        "max_react_iterations": 15,
    }

    config_dir = get_config_dir()
    config_dir.mkdir(parents=True, exist_ok=True)
    config_path = config_dir / "config.json"

    with open(config_path, "w", encoding="utf-8") as f:
        json.dump(config, f, indent=2, ensure_ascii=False)

    # Set file permissions (non-Windows)
    try:
        os.chmod(config_path, 0o600)
    except (OSError, AttributeError):
        pass

    console.print("\n")
    console.print(
        Panel(
            f"[bold green]✅ 配置完成！[/bold green]\n\n"
            f"配置文件已保存到: [cyan]{config_path}[/cyan]\n\n"
            f"提供商: [white]{PROVIDER_PRESETS[provider]['name']}[/white]\n"
            f"模型: [white]{model}[/white]\n"
            f"{'API Key: ✓ 已配置' if api_key else 'API Key: ✗ 未配置（本地模型无需）'}\n\n"
            f"现在运行: [bold cyan]entelechy chat[/bold cyan]",
            title="配置成功",
            border_style="green",
            padding=(1, 2),
        )
    )

    return config_path
