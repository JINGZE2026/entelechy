"""Entelechy configuration management using Pydantic BaseModel."""
from __future__ import annotations

import logging
import os
import platform
from dataclasses import dataclass
from pathlib import Path
from typing import Literal

logger = logging.getLogger(__name__)

from pydantic import BaseModel, Field, field_validator


# -----------------------------------------------------------------------------
# Provider presets for popular LLM services (domestic + international)
# -----------------------------------------------------------------------------

PROVIDER_PRESETS: dict[str, dict] = {
    # 自部署托管代理：客户端使用设备令牌，不需要用户自备上游 API Key。
    # 必须先部署 entelechy.proxy 并通过 ENTELECHY_PROXY_URL 指向真实地址；
    # 未配置时不再伪装成本机 8787 可直接使用。
    "entelechy": {
        "emoji": "🌀",
        "name": "Entelechy 托管（需自部署代理）",
        "base_url": os.getenv("ENTELECHY_PROXY_URL", "").rstrip("/"),
        "models": ["entelechy-auto"],
        "default_model": "entelechy-auto",
        "env_key": "ENTELECHY_PROXY_DEVICE_TOKEN",
    },
    "openai": {
        "emoji": "🌐",
        "name": "OpenAI",
        "base_url": "https://api.openai.com/v1",
        "models": ["gpt-5.6-sol", "gpt-5.5", "gpt-5.4-mini", "gpt-5.4-nano"],
        "default_model": "gpt-5.5",
        "env_key": "OPENAI_API_KEY",
    },
    "dots": {
        "emoji": "🔹",
        "name": "Dots (askdiandian)",
        "base_url": "https://note3-prev-api.askdiandian.com/v1",
        "models": ["dots3-note-prev"],
        "default_model": "dots3-note-prev",
        "env_key": "DOTS_API_KEY",
    },
    "kimi": {
        "emoji": "🌙",
        "name": "Kimi (Moonshot)",
        "base_url": "https://api.moonshot.cn/v1",
        "models": ["kimi-k3"],
        "default_model": "kimi-k3",
        "env_key": "KIMI_API_KEY",
    },
    "anthropic": {
        "emoji": "💎",
        "name": "Anthropic (Claude)",
        "base_url": "https://api.anthropic.com/v1",
        "models": ["claude-opus-5", "claude-sonnet-5", "claude-fable-5", "claude-haiku-4-5"],
        "default_model": "claude-sonnet-5",
        "env_key": "ANTHROPIC_API_KEY",
    },
    "deepseek": {
        "emoji": "🔥",
        "name": "DeepSeek",
        "base_url": "https://api.deepseek.com/v1",
        "models": ["deepseek-flash", "deepseek-chat", "deepseek-v4-pro", "deepseek-v4-flash"],
        "default_model": "deepseek-v4-flash",
        "env_key": "DEEPSEEK_API_KEY",
    },
    "qwen": {
        "emoji": "✨",
        "name": "通义千问 (Qwen)",
        "base_url": "https://dashscope.aliyuncs.com/compatible-mode/v1",
        "models": [
            "qwen3.7-max", "qwen3.7-plus", "qwen3.7-flash",
            "qwen3.8-max-preview", "qwen3.6-flash", "qwen3.6-plus",
            "qwen3.5-plus", "qwen3.5-flash", "qwen-long",
            "qwen3-coder-plus", "qwen3-coder-flash",
        ],
        "default_model": "qwen3.7-plus",
        "env_key": "DASHSCOPE_API_KEY",
    },
    "glm": {
        "emoji": "🧠",
        "name": "智谱 AI (GLM)",
        "base_url": "https://open.bigmodel.cn/api/paas/v4",
        "models": ["glm-5.2", "glm-5"],
        "default_model": "glm-5",
        "env_key": "ZHIPU_API_KEY",
    },
    "minimax": {
        "emoji": "🎭",
        "name": "MiniMax",
        "base_url": "https://api.minimaxi.com/v1",
        "models": ["MiniMax-M3", "MiniMax-M2.7", "MiniMax-M2.5"],
        "default_model": "MiniMax-M3",
        "env_key": "MINIMAX_API_KEY",
    },
    "doubao": {
        "emoji": "🫘",
        "name": "豆包 (火山引擎)",
        "base_url": "https://ark.cn-beijing.volces.com/api/v3",
        "models": [
            "doubao-seed-2-1-pro", "doubao-seed-1-8", "doubao-seed-1-5-pro",
            "doubao-seed-evolving", "doubao-seed-2.0-lite",
            "doubao-seed-2.0-mini", "doubao-seed-2.1-turbo",
        ],
        "default_model": "doubao-seed-2-1-pro",
        "env_key": "ARK_API_KEY",
    },
    "hunyuan": {
        "emoji": "🐧",
        "name": "腾讯混元 (Hunyuan / Hy3)",
        # TokenHub OpenAI-compatible endpoint (Bearer auth). Verify before use.
        "base_url": "https://api.hunyuan.cloud.tencent.com/v1",
        "models": ["hy3", "hy3-preview"],
        "default_model": "hy3",
        "env_key": "HUNYUAN_API_KEY",
    },
    "agnes": {
        "emoji": "🤖",
        "name": "Agnes AI",
        # Agnes OpenAI-compatible endpoint. Verify exact base URL before use.
        "base_url": "https://api.agnes-ai.cn/v1",
        "models": ["agnes-3.0-flash", "agnes-2.5-flash"],
        "default_model": "agnes-3.0-flash",
        "env_key": "AGNES_API_KEY",
    },
    "azure": {
        "emoji": "☁️",
        "name": "Azure OpenAI",
        "base_url": "https://{your-resource}.openai.azure.com/openai/deployments/{deployment}",
        "models": ["gpt-5.6-sol", "gpt-5.5", "gpt-5.4-mini"],
        "default_model": "gpt-5.5",
        "env_key": "AZURE_OPENAI_API_KEY",
    },
    "local": {
        "emoji": "🏠",
        "name": "Local / Ollama",
        "base_url": "http://localhost:11434/v1",
        "models": ["llama3", "qwen2", "mistral", "phi4"],
        "default_model": "llama3",
        "env_key": None,
    },
}


# -----------------------------------------------------------------------------
# Config directory helpers
# -----------------------------------------------------------------------------

def get_config_dir() -> Path:
    """Return the platform-appropriate config directory."""
    override = os.environ.get("ENTELECHY_CONFIG_DIR")
    if override:
        # 与 secrets_store 保持同一口径：便于测试与多实例隔离。
        return Path(override).expanduser()

    system = platform.system()
    if system == "Windows":
        base = Path(os.environ.get("APPDATA", Path.home() / "AppData" / "Roaming"))
    else:
        # macOS & Linux: ~/.config/entelechy
        base = Path.home() / ".config"
    return base / "entelechy"


def ensure_config_dir() -> Path:
    """Create config directory if it doesn't exist."""
    config_dir = get_config_dir()
    config_dir.mkdir(parents=True, exist_ok=True)
    return config_dir


def default_workspace_dir() -> Path:
    """App-managed default workspace when no project folder is selected.

    A freshly installed desktop sidecar is launched from ``/`` by launchd, so
    the historical ``os.getcwd()`` default produced ``workspace="/"``: file
    listings exposed the filesystem root, process tools were permanently
    "untrusted", and artifact export rejected ``/`` as an illegal target.
    """
    downloads = Path.home() / "Downloads"
    base = downloads if downloads.is_dir() else Path.home()
    return (base / "Entelechy").resolve()


def _is_filesystem_root(path: Path) -> bool:
    try:
        resolved = path.expanduser().resolve()
    except OSError:
        return False
    return resolved == Path(resolved.anchor)


def _default_workspace_factory() -> str:
    try:
        cwd = Path(os.getcwd())
    except OSError:
        return str(default_workspace_dir())
    if _is_filesystem_root(cwd):
        return str(default_workspace_dir())
    return str(cwd)


@dataclass(frozen=True)
class DataPaths:
    """Single source of truth for Entelechy's on-disk data locations.

    All paths are derived from :func:`get_config_dir` so CLI, source API,
    PyInstaller sidecar and the macOS daemon read/write the same data.  Tests
    isolate these paths by setting ``ENTELECHY_CONFIG_DIR``.
    """

    config_dir: Path
    config_file: Path
    db_path: Path
    uploads_dir: Path
    skills_dir: Path
    candidates_dir: Path
    generated_dir: Path
    sessions_dir: Path
    automations_file: Path
    background_tasks_db: Path
    anti_patterns_db: Path
    trace_history_file: Path
    otel_dir: Path
    logs_dir: Path
    locks_dir: Path


def _env_path(name: str, default: Path) -> Path:
    value = os.getenv(name)
    if value:
        return Path(value).expanduser()
    return default


def get_data_paths() -> DataPaths:
    """Resolve data locations without creating directories as a side effect."""
    config_dir = get_config_dir()
    generated_dir = _env_path("ENTELECHY_GENERATED_DIR", config_dir / "generated")
    uploads_dir = _env_path("ENTELECHY_UPLOADS_DIR", config_dir / "uploads")
    skills_dir = config_dir / "skills"
    return DataPaths(
        config_dir=config_dir,
        config_file=config_dir / "config.json",
        db_path=config_dir / "entelechy.db",
        uploads_dir=uploads_dir,
        skills_dir=skills_dir,
        candidates_dir=skills_dir / "_candidates",
        generated_dir=generated_dir,
        sessions_dir=config_dir / "sessions",
        automations_file=config_dir / "automations.json",
        background_tasks_db=config_dir / "background_tasks.db",
        anti_patterns_db=config_dir / "anti_patterns.db",
        trace_history_file=config_dir / "trace_history.json",
        otel_dir=config_dir / "otel",
        logs_dir=config_dir / "logs",
        locks_dir=config_dir / "locks",
    )


def _read_secret_file(env_key: str) -> str | None:
    """Read a Docker/Kubernetes-style secret referenced by ``*_FILE``.

    Secret-file configuration takes effect only when the corresponding
    environment variable is explicitly set.  Invalid or empty files fail
    closed so deployments do not silently start without the expected key.
    """
    file_var = f"{env_key}_FILE"
    raw_path = os.getenv(file_var)
    if not raw_path:
        return None
    path = Path(raw_path)
    try:
        if not path.is_file():
            raise ValueError(f"{file_var} does not reference a regular file")
        if path.stat().st_size > 64 * 1024:
            raise ValueError(f"{file_var} is unexpectedly large")
        value = path.read_text(encoding="utf-8").strip()
    except OSError as exc:
        raise ValueError(f"cannot read secret file configured by {file_var}") from exc
    if not value:
        raise ValueError(f"secret file configured by {file_var} is empty")
    return value


# -----------------------------------------------------------------------------
# Configuration models
# -----------------------------------------------------------------------------

class LLMConfig(BaseModel):
    """Configuration for LLM provider."""

    provider: Literal[
        "openai", "anthropic", "local",
        "kimi", "deepseek", "qwen", "glm", "azure",
        "minimax", "doubao", "hunyuan", "agnes", "entelechy", "dots",
    ] = Field(
        default="openai",
        description="LLM provider to use",
    )
    model: str = Field(
        default="gpt-4o-mini",
        description="Model name",
    )
    api_key: str | None = Field(
        default=None,
        description="API key (falls back to env var)",
        validate_default=True,
    )
    base_url: str | None = Field(
        default=None,
        validate_default=True,
        description="Custom base URL for OpenAI-compatible API",
    )

    @field_validator("base_url", mode="after")
    @classmethod
    def _default_base_url(cls, v: str | None, info) -> str | None:
        """Fall back to the provider preset base URL when omitted.

        Router/light profiles are constructed as ``LLMConfig(provider=...,
        model=...)`` without a base_url; leaving it None sent non-OpenAI
        provider keys to api.openai.com and caused HTTP 401 auth failures.
        """
        if v and str(v).strip():
            return str(v).strip()
        provider = str((info.data or {}).get("provider") or "")
        preset = PROVIDER_PRESETS.get(provider) or {}
        preset_url = str(preset.get("base_url") or "").strip()
        return preset_url or None
    temperature: float = Field(
        default=0.7,
        ge=0.0,
        le=2.0,
    )
    max_tokens: int = Field(
        default=4096,
        ge=1,
    )
    reasoning_effort: str | None = Field(
        default=None,
        description="Optional reasoning effort for thinking-enabled models "
                    "(e.g. DeepSeek V4: 'low'/'high'/'max'). None = provider default.",
    )
    timeout: float = Field(
        default=300.0,
        ge=1.0,
        description="单次 HTTP 请求超时（秒）。长文档/整页生成常超过 60s，"
                    "过低会让适配器反复重试并把整轮拖垮；runner 侧另有 model_call_timeout 兜底。",
    )
    retries: int = Field(
        default=3,
        ge=0,
    )

    @field_validator("api_key", mode="before")
    @classmethod
    def _fallback_api_key(cls, v: str | None, info) -> str | None:
        if v is not None and v != "":
            return v
        # Only check the env var for the *currently selected* provider
        # to avoid accidentally using a key from a different provider.
        provider = None
        if info and info.data:
            provider = info.data.get("provider")
        if provider and provider in PROVIDER_PRESETS:
            env_key = PROVIDER_PRESETS[provider].get("env_key")
            if env_key and (env_val := os.getenv(env_key)):
                return env_val
            if env_key and (file_value := _read_secret_file(env_key)):
                return file_value
        # Fallback: check a generic variable
        if env_val := os.getenv("ENTELECHY_API_KEY"):
            return env_val
        if file_value := _read_secret_file("ENTELECHY_API_KEY"):
            return file_value
        # Last resort: the OS keychain. This is the path the desktop client
        # relies on — GUI apps launched from Finder/Dock inherit launchd's
        # environment, so shell exports are simply not visible to them.
        if provider:
            try:
                from entelechy.secrets_store import get_secret

                if secret := get_secret(provider):
                    return secret
            except Exception as exc:  # pragma: no cover - defensive
                logger.debug("keychain lookup failed for %s: %s", provider, exc)
        return None


class MemoryConfig(BaseModel):
    """Configuration for memory subsystems."""

    working_window: int = Field(
        default=10,
        ge=1,
        description="Number of turns in working memory window",
    )
    db_path: str = Field(
        default_factory=lambda: str(get_data_paths().db_path),
        description="SQLite database path",
    )
    fts_rank_k: float = Field(
        default=1.2,
        description="FTS5 bm25 rank parameter k",
    )
    fts_rank_b: float = Field(
        default=0.75,
        description="FTS5 bm25 rank parameter b",
    )
    recall_top_k: int = Field(
        default=5,
        ge=1,
        description="Top-K episodic memories to retrieve",
    )
    time_decay_hours: float = Field(
        default=168.0,  # 7 days
        description="Half-life for memory time decay in hours",
    )
    explicit_retention_days: int = Field(
        default=90,
        ge=1,
        description="Days to keep deleted tombstones / expired explicit memories before purge",
    )

    @field_validator("db_path", mode="before")
    @classmethod
    def _resolve_memory_db_path(cls, v):
        if isinstance(v, (str, Path)) and str(v).strip():
            p = Path(str(v)).expanduser()
            return str(p if p.is_absolute() else get_config_dir() / p)
        return v


class EvolutionConfig(BaseModel):
    """Configuration for evolution engine."""

    skill_dir: str = Field(
        default_factory=lambda: str(get_data_paths().skills_dir),
        description="Directory for skill documents",
    )
    learning_freeze: bool = Field(
        default=True,
        description="Freeze automatic skill optimization/activation until evidence gates are wired",
    )

    @field_validator("skill_dir", mode="before")
    @classmethod
    def _resolve_evolution_skill_dir(cls, v):
        if isinstance(v, (str, Path)) and str(v).strip():
            p = Path(str(v)).expanduser()
            return str(p if p.is_absolute() else get_config_dir() / p)
        return v
    complexity_threshold: float = Field(
        default=0.6,
        ge=0.0,
        le=1.0,
        description="Minimum complexity score to trigger skill extraction",
    )
    optimize_min_calls: int = Field(
        default=3,
        ge=1,
        description="Minimum skill invocations before optimization",
    )
    optimize_success_threshold: float = Field(
        default=0.8,
        ge=0.0,
        le=1.0,
        description="Success rate threshold below which optimization triggers",
    )
    judge_prompt_template: str = Field(
        default=(
            "Evaluate the quality of the following skill prompt on a scale of 1-10.\n"
            "Consider: clarity, completeness, boundary conditions, examples, and actionability.\n\n"
            "Skill Prompt:\n{prompt}\n\n"
            "Score (1-10):"
        ),
        description="LLM-as-Judge prompt template for skill quality scoring",
    )


class ToolConfig(BaseModel):
    """Configuration for tool execution."""

    default_timeout: float = Field(
        default=60.0,
        ge=1.0,
    )
    code_execute_timeout: float = Field(
        default=30.0,
        ge=1.0,
    )
    code_allowed_commands: list[str] = Field(
        default_factory=lambda: [
            "python",
            "python3",
            "pip",
        ],
        description="Whitelist of commands allowed in code execution",
    )
    require_confirm_for: list[str] = Field(
        default_factory=lambda: [
            "code_execute",
            "file_write",
            "file_delete",
        ],
        description="Tools requiring explicit user confirmation",
    )
    default_profile: Literal["core", "office", "coding", "web", "computer", "admin", "all"] = Field(
        default="core",
        description="Default tool profile exposed to the model (core keeps schema compact)",
    )
    max_profile_schema_tokens: int = Field(
        default=12000,
        ge=1000,
        description=(
            "Soft schema token budget for the default tool profile "
            "(raised 8000→10000 in v0.9.47 when browser acceptance tools "
            "navigate/screenshot/extract/click/fill entered the core profile; "
            "raised 10000→12000 in v1.4.0–1.6.0 when data/paper/app domain "
            "tools entered the core profile)"
        ),
    )


class RouterProfileConfig(BaseModel):
    """A single model profile used by the ModelRouter.

    API keys are resolved at runtime from the OS keychain / env vars for the
    given provider (same fallback chain as ``LLMConfig``); never store a key
    in this struct — it is serialized to config.json on disk.
    """

    name: str = Field(description="Profile name (e.g. 'deepseek-reason')")
    provider: Literal[
        "openai", "anthropic", "local",
        "kimi", "deepseek", "qwen", "glm", "azure",
        "minimax", "doubao", "hunyuan", "agnes", "entelechy", "dots",
    ] = Field(description="LLM provider key")
    model: str = Field(description="Model name (e.g. 'deepseek-v4-flash')")
    priority: int = Field(default=0, ge=0, description="Higher = preferred")
    task_types: list[str] = Field(
        default_factory=list,
        description="Task types this profile should serve: chat/reasoning/code/vision/judge/embedding",
    )
    context_window: int | None = Field(
        default=None, ge=1_024,
        description="Context window (None = use adapter default)",
    )
    cost_per_1k_input: float = Field(default=0.0, ge=0.0, description="USD per 1K input tokens")
    cost_per_1k_output: float = Field(default=0.0, ge=0.0, description="USD per 1K output tokens")
    supports_vision: bool = Field(default=False)
    reasoning_model: bool = Field(default=False, description="Is a reasoning/thinking model")


class ModelRoutingConfig(BaseModel):
    """Multi-model routing: task-type based model selection + fallback.

    Default disabled → the agent keeps using the single configured LLM
    exactly as before. Enable via config.json or env vars.
    """

    enabled: bool = Field(
        default=False,
        description="Enable the ModelRouter for the main agent loop",
    )
    profiles: list[RouterProfileConfig] = Field(
        default_factory=list,
        description="Additional model profiles beyond the default LLM",
    )
    routing: dict[str, str] = Field(
        default_factory=dict,
        description="Task type -> profile name (e.g. {'reasoning': 'deepseek-reason'})",
    )
    prefer_cheap_for: list[str] = Field(
        default_factory=list,
        description="Task types that should prefer the cheapest healthy model",
    )
    auto_fallback: bool = Field(
        default=True,
        description="C6: 主模型调用失败时自动降级到下一个健康 profile 继续执行（trace 标注 run.model_fallback）",
    )
    light_profile: str = Field(
        default="",
        description="C6: 轻任务（任务规划/上下文摘要）使用的便宜模型 profile 名；空=复用主模型",
    )


class MarketplaceConfig(BaseModel):
    """Configuration for skill marketplace.

    Manages skill discovery, installation, and updates from multiple sources
    with configurable priority.
    """

    priority: list[str] = Field(
        default_factory=lambda: ["skillhub", "clawhub"],
        description="Skill marketplace priority (highest to lowest)",
    )
    skillhub_endpoint: str = Field(
        default="https://skillhub.cn/api/v1",
        description="SkillHub API endpoint",
    )
    skillhub_api_key: str | None = Field(
        default=None,
        description="SkillHub API key (optional, for premium features)",
    )
    auto_fallback: bool = Field(
        default=True,
        description="If True, fall back to lower-priority marketplaces when higher-priority fails",
    )
    cache_ttl: int = Field(
        default=3600,
        ge=0,
        description="Marketplace cache TTL in seconds (0 to disable)",
    )
    install_dir: str = Field(
        default_factory=lambda: str(get_data_paths().skills_dir),
        description="Default skill installation directory",
    )


# A1: budgets that were too low to finish a multi-deliverable task used to
# survive forever because an existing config.json keeps its old values.  Old
# installs therefore ran with max_react_iterations=15 (or lower) and hit
# budget_exceeded on tasks whose files were already produced.
_BUDGET_FLOORS = {"max_react_iterations": 25}
# A2 follow-up: a 60/120s HTTP timeout cannot finish a long generation, so the
# adapter burned all retries and the gateway then failed the whole turn.
_LLM_TIMEOUT_FLOOR = 300.0


class AgentConfig(BaseModel):
    """Top-level Entelechy configuration."""

    # Runtime workspace used by file tools and permission checks.  Keeping it
    # in the typed config lets isolated pool/swarm agents receive a real jail
    # instead of merely being told about a scratch directory in their prompt.
    workspace: str = Field(default_factory=_default_workspace_factory, description="Agent filesystem workspace")
    llm: LLMConfig = Field(default_factory=LLMConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    evolution: EvolutionConfig = Field(default_factory=EvolutionConfig)
    tools: ToolConfig = Field(default_factory=ToolConfig)
    routing: ModelRoutingConfig = Field(
        default_factory=ModelRoutingConfig,
        description="Multi-model routing (task-type based model selection)",
    )
    marketplace: MarketplaceConfig = Field(default_factory=MarketplaceConfig)
    log_level: str = Field(
        default="INFO",
        pattern=r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$",
    )
    user_profile_path: str = Field(
        default="user_profile.json",
        description="Path to persisted user profile",
    )
    max_react_iterations: int = Field(
        default=25,
        ge=1,
        description="Max iterations per ReAct loop to prevent infinite loops (25 supports multi-step file/research tasks)",
    )
    max_tool_calls: int = Field(
        default=50,
        ge=1,
        description="Max tool invocations per run; exceeding it pauses explicitly as budget_exceeded",
    )
    model_call_timeout: float = Field(
        default=600.0,
        ge=10.0,
        description="单次模型调用墙钟超时（秒）；超时后按退避重试，避免 worker 无限 await",
    )
    model_call_retries: int = Field(
        default=1,
        ge=0,
        description="模型调用超时后的额外重试次数（0=不重试）",
    )
    # ---- B7: per-run token / cost budgets + context compression ----
    max_total_tokens: int | None = Field(
        default=None,
        ge=1000,
        description="单次 run 的 token 总预算（输入+输出），None=不限制；超出后 run 以 budget_exceeded 收敛",
    )
    max_cost_usd: float | None = Field(
        default=None,
        ge=0.0,
        description="单次 run 的费用预算（USD，按 llm.cost_per_1k_* 估算），None=不限制",
    )
    daily_cost_usd: float | None = Field(
        default=None,
        ge=0.0,
        description="每日费用预算（USD，本地自然日累计），None=不限制",
    )
    daily_token_limit: int | None = Field(
        default=None,
        ge=1000,
        description="每日 Token 预算（本地自然日累计），None=不限制",
    )
    budget_action: str = Field(
        default="warn",
        pattern="^(warn|block)$",
        description="超出每日预算时的动作：warn=仅告警继续，block=阻止新 run 继续调用模型",
    )
    budget_warn_ratio: float = Field(
        default=0.8,
        ge=0.1,
        le=1.0,
        description="预算预警比例（达到该比例状态变为 warn）",
    )
    context_compress_at_tokens: int = Field(
        default=64000,
        ge=0,
        description="runner 回放 transcript 超过该 token 估算值时压缩旧上下文（0=关闭）",
    )
    context_compress_keep_turns: int = Field(
        default=4,
        ge=1,
        description="上下文压缩时保留的最近轮数",
    )
    tool_result_token_budget: int = Field(
        default=8000,
        ge=0,
        description="单个工具结果回放进模型上下文的 token 预算；超出时头尾截断并保留关键字段（0=关闭）",
    )
    enable_task_planning: bool = Field(
        default=True,
        description="C1 意图拆解：任务开始前生成结构化里程碑计划（失败静默降级为自由执行）",
    )
    plan_repair_limit: int = Field(
        default=2,
        ge=0,
        description="收尾验收未达标时的自动补做次数上限（超限如实带未完成项收尾）",
    )
    plan_model_timeout: float = Field(
        default=60.0,
        gt=0.0,
        description="规划模型调用超时（秒），超时降级为自由执行",
    )
    plan_max_milestones: int = Field(
        default=7,
        ge=1,
        le=12,
        description="计划里程碑数量上限",
    )
    enable_quality_rubric: bool = Field(
        default=True,
        description="C3 分域质量 rubric：交付前按域确定性检查产物质量，失败项自动注入修复反馈",
    )
    rubric_repair_limit: int = Field(
        default=2,
        ge=0,
        description="质量 rubric 未通过时的定向修复轮数上限",
    )
    rubric_llm_review: bool = Field(
        default=False,
        description="C3 可选：rubric 未通过时追加一次 LLM 评审建议（辅助，不阻塞交付）",
    )
    enable_parallel_readonly: bool = Field(
        default=True,
        description="C5 只读工具并行：同一批检索/读文件/web_fetch 白名单调用并发执行（写工具保持串行）",
    )
    parallel_readonly_limit: int = Field(
        default=4,
        ge=1,
        le=8,
        description="C5 只读工具并发路数上限",
    )
    hard_retrieval_quota: bool = Field(
        default=True,
        description="1.3.0 检索硬性配额：检索/取证类工具超过配额或工具预算见底时直接拒绝执行并提示转入产出阶段",
    )
    retrieval_tool_cap: int = Field(
        default=0,
        ge=0,
        description="检索/取证类工具硬性调用上限；0=自动取 max(4, max_tool_calls//3)",
    )
    attachment_budget_chars: int = Field(
        default=12000,
        ge=1000,
        le=200000,
        description="Max characters of untrusted attachment context injected per model call (W10)",
    )
    # ---- Long-running task engineering (parity with Codex / Claude Code) ----
    # All knobs below are inert unless ``long_running`` is enabled, so existing
    # behavior (15-iteration cap, no heartbeat, no auto-plan) is unchanged.
    long_running: bool = Field(
        default=False,
        description="长时程任务模式：放宽迭代上限 + 自动规划 + 进度心跳 + 失败止损",
    )
    long_task_max_iterations: int = Field(
        default=60,
        ge=1,
        description="长时程模式下 ReAct 最大迭代数（long_running=True 时生效）",
    )
    planner_auto_threshold: int = Field(
        default=6,
        ge=0,
        description="迭代数达到该值时自动生成执行计划并注入上下文（0=关闭；仅 long_running 生效）",
    )
    heartbeat_every: int = Field(
        default=5,
        ge=0,
        description="每 N 轮输出一次进度心跳日志（0=关闭；仅 long_running 生效）",
    )
    failure_budget: int = Field(
        default=3,
        ge=1,
        description="连续工具调用失败达到该次数时提前终止，防止长任务空转烧 token",
    )
    max_plan_steps: int = Field(
        default=12,
        ge=1,
        description="自动规划单次生成的最大步骤数",
    )
    # P3: OpenTelemetry configuration
    otel_enabled: bool = Field(default=True, description="Enable OpenTelemetry observability")
    otel_endpoint: str = Field(default="http://localhost:4318/v1/traces", description="OTLP trace endpoint")
    otel_metrics_endpoint: str = Field(default="http://localhost:9090/metrics", description="OTLP metrics endpoint")
    otel_sample_rate: float = Field(default=1.0, ge=0.0, le=1.0, description="Trace sampling rate (0.0-1.0)")
    otel_trace_runs: bool = Field(default=True, description="Auto-trace agent runs")
    # P2: Container isolation configuration
    container_isolation_level: str = Field(default="thread", description="Agent isolation level: container, process, or thread")
    container_max_agents: int = Field(default=5, ge=1, description="Max concurrent isolated agents")
    container_idle_timeout: int = Field(default=300, ge=0, description="Idle agent timeout in seconds")
    # Gateway configuration — external messaging platforms
    gateway_enabled: bool = Field(default=True, description="Enable gateway system for multi-platform messaging")
    gateway_feishu_app_id: str = Field(default="", description="Feishu app_id")
    gateway_feishu_app_secret: str = Field(default="", description="Feishu app_secret")
    gateway_feishu_verification_token: str = Field(default="", description="Feishu event verification token")
    gateway_feishu_encrypt_key: str = Field(default="", description="Feishu event encrypt key")
    gateway_wecom_corp_id: str = Field(default="", description="WeCom corp_id (企业ID)")
    gateway_wecom_agent_id: str = Field(default="", description="WeCom agent_id (应用AgentId)")
    gateway_wecom_secret: str = Field(default="", description="WeCom secret (应用Secret)")
    gateway_wecom_token: str = Field(default="", description="WeCom callback token")
    gateway_wecom_encoding_aes_key: str = Field(default="", description="WeCom callback EncodingAESKey (43 chars)")
    gateway_wechat_bridge_mode: str = Field(default="ilink", description="WeChat bridge mode: ilink, webhook or wcferry")
    gateway_wechat_bridge_url: str = Field(default="", description="WeChat bridge outbound URL (for sending)")
    gateway_wechat_bridge_secret: str = Field(default="", description="WeChat bridge auth secret")
    gateway_wechat_ilink_account_id: str = Field(default="", description="iLink Bot account ID (auto-saved after scan)")
    gateway_wechat_ilink_token: str = Field(default="", description="iLink Bot token (auto-saved after scan)")
    gateway_wechat_ilink_base_url: str = Field(default="https://ilinkai.weixin.qq.com", description="iLink API base URL")
    gateway_wechat_ilink_home_channel: str = Field(default="", description="iLink home channel ID for sending messages")
    gateway_telegram_bot_token: str = Field(default="", description="Telegram bot token")
    gateway_webhook_host: str = Field(default="0.0.0.0", description="Webhook server listen host")
    gateway_feishu_mode: str = Field(default="ws", description="Feishu gateway mode: ws (WebSocket long-connection) or webhook")
    gateway_feishu_port: int = Field(default=8081, description="Feishu webhook server port (webhook mode only)")
    gateway_wecom_port: int = Field(default=8082, description="WeCom callback server port")
    gateway_wechat_port: int = Field(default=8083, description="WeChat webhook server port")

    @field_validator("workspace", mode="before")
    @classmethod
    def _normalize_workspace(cls, v):
        """Map empty/root workspaces to the app-managed default directory."""
        raw = str(v).strip() if v is not None else ""
        if not raw:
            return str(default_workspace_dir())
        candidate = Path(raw).expanduser()
        if _is_filesystem_root(candidate):
            return str(default_workspace_dir())
        return raw

    @field_validator("memory", mode="before")
    @classmethod
    def _resolve_db_path(cls, v: MemoryConfig | dict) -> MemoryConfig | dict:
        if isinstance(v, dict):
            db_path = v.get("db_path", "entelechy.db")
            # Resolve relative paths against the unified config directory so
            # CLI, source API and desktop sidecar share one database.
            if not Path(db_path).expanduser().is_absolute():
                v["db_path"] = str(get_config_dir() / db_path)
        return v

    @field_validator("evolution", mode="before")
    @classmethod
    def _resolve_skill_dir(cls, v: EvolutionConfig | dict) -> EvolutionConfig | dict:
        if isinstance(v, dict):
            skill_dir = v.get("skill_dir", str(get_data_paths().skills_dir))
            if skill_dir and not Path(skill_dir).expanduser().is_absolute():
                v["skill_dir"] = str(get_config_dir() / skill_dir)
        return v

    @classmethod
    def from_env(cls) -> AgentConfig:
        """Build config from environment variables with defaults."""
        api_key = None
        for env_key in ["KIMI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
                        "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "ZHIPU_API_KEY",
                        "AZURE_OPENAI_API_KEY", "MINIMAX_API_KEY", "ARK_API_KEY"]:
            if env_val := os.getenv(env_key):
                api_key = env_val
                break
        llm_cfg = LLMConfig(api_key=api_key)
        config = cls(llm=llm_cfg)
        # Multi-model routing from env (optional; otherwise disabled by default)
        if os.getenv("ENTELECHY_ROUTER_ENABLED", "").lower() in ("1", "true", "yes"):
            routing = ModelRoutingConfig(enabled=True)
            import json as _json
            profiles_env = os.getenv("ENTELECHY_ROUTER_PROFILES", "")
            if profiles_env:
                try:
                    raw = _json.loads(profiles_env)
                    routing.profiles = [RouterProfileConfig(**item) for item in raw]
                except Exception as exc:  # pragma: no cover - defensive
                    logger.warning("ENTELECHY_ROUTER_PROFILES parse failed: %s", exc)
            routing_env = os.getenv("ENTELECHY_ROUTING", "")
            if routing_env:
                try:
                    routing.routing = _json.loads(routing_env)
                except Exception as exc:  # pragma: no cover - defensive
                    logger.warning("ENTELECHY_ROUTING parse failed: %s", exc)
            config.routing = routing
        return config

    @classmethod
    def from_file(cls, path: str) -> AgentConfig:
        """Load config from a JSON file."""
        import json
        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        # Sanitize: remove empty-string values for bool/int fields
        # (can happen when gateway wizard writes incomplete config)
        _BOOL_FIELDS = {"gateway_enabled"}
        _INT_FIELDS = {"gateway_feishu_port", "gateway_wecom_port", "gateway_wechat_port"}
        for key in list(data.keys()):
            if data[key] == "" and (key in _BOOL_FIELDS or key in _INT_FIELDS):
                del data[key]
        cls._migrate_budgets(data)
        return cls(**data)

    @classmethod
    def _migrate_budgets(cls, data: dict) -> None:
        """Raise persisted budgets that predate the current defaults."""
        for key, floor in _BUDGET_FLOORS.items():
            raw = data.get(key)
            if raw is None:
                continue
            try:
                value = int(raw)
            except (TypeError, ValueError):
                continue
            if value < floor:
                data[key] = floor
                logger.info(
                    "config migration: %s %s -> %s (旧版本预算过低，已提升到当前下限)",
                    key, value, floor,
                )
        llm = data.get("llm")
        if isinstance(llm, dict):
            try:
                current = float(llm.get("timeout") or 0)
            except (TypeError, ValueError):
                current = 0.0
            if 0 < current < _LLM_TIMEOUT_FLOOR:
                llm["timeout"] = _LLM_TIMEOUT_FLOOR
                logger.info(
                    "config migration: llm.timeout %s -> %s (长生成会被过短超时掐断)",
                    current, _LLM_TIMEOUT_FLOOR,
                )

    @classmethod
    def load_default(cls) -> AgentConfig:
        """Load config from default locations.

        Priority:
        1. ~/.config/entelechy/config.json
        2. Environment variables
        3. Built-in defaults
        """
        try:
            ensure_config_dir()
            config_path = get_data_paths().config_file
            if config_path.exists():
                return cls.from_file(str(config_path))
        except (PermissionError, OSError) as exc:
            logger.warning("Cannot access config dir %s: %s — falling back to env", get_config_dir(), exc)
        return cls.from_env()
