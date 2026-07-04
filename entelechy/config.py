"""Entelechy configuration management using Pydantic BaseModel."""
from __future__ import annotations

import os
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field, field_validator


class LLMConfig(BaseModel):
    """Configuration for LLM provider."""

    provider: Literal["openai", "anthropic", "local"] = Field(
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
    )
    base_url: str | None = Field(
        default=None,
        description="Custom base URL for OpenAI-compatible API",
    )
    temperature: float = Field(
        default=0.7,
        ge=0.0,
        le=2.0,
    )
    max_tokens: int = Field(
        default=4096,
        ge=1,
    )
    timeout: float = Field(
        default=60.0,
        ge=1.0,
    )
    retries: int = Field(
        default=3,
        ge=0,
    )

    @field_validator("api_key", mode="before")
    @classmethod
    def _fallback_api_key(cls, v: str | None) -> str | None:
        if v is None:
            return os.getenv("OPENAI_API_KEY") or os.getenv("ANTHROPIC_API_KEY")
        return v


class MemoryConfig(BaseModel):
    """Configuration for memory subsystems."""

    working_window: int = Field(
        default=10,
        ge=1,
        description="Number of turns in working memory window",
    )
    db_path: str = Field(
        default="entelechy.db",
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


class EvolutionConfig(BaseModel):
    """Configuration for evolution engine."""

    skill_dir: str = Field(
        default="skills",
        description="Directory for skill documents",
    )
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
        default=30.0,
        ge=1.0,
    )
    code_execute_timeout: float = Field(
        default=10.0,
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


class AgentConfig(BaseModel):
    """Top-level Entelechy configuration."""

    llm: LLMConfig = Field(default_factory=LLMConfig)
    memory: MemoryConfig = Field(default_factory=MemoryConfig)
    evolution: EvolutionConfig = Field(default_factory=EvolutionConfig)
    tools: ToolConfig = Field(default_factory=ToolConfig)
    log_level: str = Field(
        default="INFO",
        pattern=r"^(DEBUG|INFO|WARNING|ERROR|CRITICAL)$",
    )
    user_profile_path: str = Field(
        default="user_profile.json",
        description="Path to persisted user profile",
    )
    max_react_iterations: int = Field(
        default=15,
        ge=1,
        description="Max iterations per ReAct loop to prevent infinite loops",
    )

    @field_validator("memory", mode="before")
    @classmethod
    def _resolve_db_path(cls, v: MemoryConfig | dict) -> MemoryConfig | dict:
        if isinstance(v, dict):
            db_path = v.get("db_path", "entelechy.db")
            # Resolve relative paths against project root
            if not Path(db_path).is_absolute():
                project_root = Path(__file__).parent.resolve()
                v["db_path"] = str(project_root / db_path)
        return v

    @classmethod
    def from_env(cls) -> AgentConfig:
        """Build config from environment variables with defaults."""
        api_key = os.getenv("OPENAI_API_KEY") or os.getenv("ANTHROPIC_API_KEY")
        llm_cfg = LLMConfig(api_key=api_key)
        return cls(llm=llm_cfg)

    @classmethod
    def from_file(cls, path: str) -> AgentConfig:
        """Load config from a JSON or YAML file."""
        import json

        with open(path, "r", encoding="utf-8") as f:
            data = json.load(f)
        return cls(**data)
