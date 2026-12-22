"""Phase 6 tests for rich TUI + CLI commands."""
from __future__ import annotations

import pytest
from typer.testing import CliRunner

from entelechy.main import app


runner = CliRunner()


class TestCLICommands:
    def test_config_command_outputs_values(self, tmp_path):
        """Test that config command shows configuration values."""
        from entelechy.config import AgentConfig
        import json

        # Create a temporary config file with known values
        config_path = tmp_path / "test_config.json"
        config_data = {
            "llm": {
                "provider": "openai",
                "model": "gpt-4o-mini",
                "api_key": "test-key",
                "base_url": "https://api.openai.com/v1",
                "temperature": 0.7,
                "max_tokens": 4096,
                "timeout": 60.0,
                "retries": 3,
            },
            "memory": {
                "working_window": 10,
                "db_path": str(tmp_path / "entelechy.db"),
                "recall_top_k": 5,
                "time_decay_hours": 168.0,
            },
            "evolution": {
                "skill_dir": str(tmp_path / "skills"),
                "complexity_threshold": 0.6,
                "optimize_min_calls": 3,
                "optimize_success_threshold": 0.8,
            },
            "tools": {
                "default_timeout": 30.0,
                "code_execute_timeout": 10.0,
                "code_allowed_commands": ["python", "python3", "pip"],
                "require_confirm_for": ["code_execute", "file_write", "file_delete"],
            },
            "log_level": "INFO",
            "max_react_iterations": 15,
        }
        config_path.write_text(json.dumps(config_data), encoding="utf-8")

        result = runner.invoke(app, ["config", "--config", str(config_path)])
        assert result.exit_code == 0
        assert "LLM" in result.output
        assert "Provider" in result.output
        assert "gpt-4o-mini" in result.output

    def test_skills_command_outputs_table(self, tmp_path):
        """Test that skills command outputs a table (even if empty)."""
        # Use a temporary skill directory so we start clean
        from entelechy.config import AgentConfig
        config = AgentConfig()
        config.evolution.skill_dir = str(tmp_path / "skills")

        result = runner.invoke(app, ["skills"])
        assert result.exit_code == 0
        # Should show the skills table or "No skills found" message
        assert "Skills" in result.output or "No skills found" in result.output

    def test_reflect_command_with_limit(self, tmp_path):
        """Test that reflect --limit works and shows reflections."""
        from entelechy.config import AgentConfig
        config = AgentConfig()
        config.memory.db_path = str(tmp_path / "test_reflect.db")

        result = runner.invoke(app, ["reflect", "--limit", "5"])
        assert result.exit_code == 0
        # Should show reflections table or "No reflections found"
        assert "Reflections" in result.output or "No reflections found" in result.output

    def test_chat_command_rejects_without_api_key(self):
        """Test that chat exits gracefully when no API key is present."""
        import os
        from entelechy.config import get_config_dir
        # Ensure no API key is in environment and no cached config for this test
        env_keys = [
            "KIMI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
            "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "ZHIPU_API_KEY",
            "AZURE_OPENAI_API_KEY", "MINIMAX_API_KEY", "ARK_API_KEY",
        ]
        saved = {}
        for k in env_keys:
            if k in os.environ:
                saved[k] = os.environ.pop(k)
        # Temporarily remove config file to force env-only lookup
        config_path = get_config_dir() / "config.json"
        old_config = None
        if config_path.exists():
            old_config = config_path.read_bytes()
            config_path.unlink()
        try:
            result = runner.invoke(app, ["chat"])
            # Should exit with error due to missing API key
            assert result.exit_code != 0 or "No API key found" in result.output
        finally:
            for k, v in saved.items():
                os.environ[k] = v
            if old_config is not None:
                config_path.write_bytes(old_config)

    def test_evolve_command_rejects_without_api_key(self):
        """Test that evolve exits gracefully when no API key is present."""
        import os
        from entelechy.config import get_config_dir
        # Clear all possible API key env vars
        env_keys = [
            "KIMI_API_KEY", "OPENAI_API_KEY", "ANTHROPIC_API_KEY",
            "DEEPSEEK_API_KEY", "DASHSCOPE_API_KEY", "ZHIPU_API_KEY",
            "AZURE_OPENAI_API_KEY", "MINIMAX_API_KEY", "ARK_API_KEY",
        ]
        saved = {}
        for k in env_keys:
            if k in os.environ:
                saved[k] = os.environ.pop(k)
        # Temporarily remove config file to ensure no cached API key
        config_path = get_config_dir() / "config.json"
        old_config = None
        if config_path.exists():
            old_config = config_path.read_bytes()
            config_path.unlink()
        try:
            result = runner.invoke(app, ["evolve"])
            # Should exit with error due to missing API key
            assert result.exit_code != 0 or "No API key found" in result.output
        finally:
            for k, v in saved.items():
                os.environ[k] = v
            if old_config is not None:
                config_path.write_bytes(old_config)

    def test_help_shows_all_commands(self):
        """Test that help text lists all expected commands."""
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "chat" in result.output
        assert "evolve" in result.output
        assert "skills" in result.output
        assert "reflect" in result.output
        assert "config" in result.output
