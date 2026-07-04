"""Phase 6 tests for rich TUI + CLI commands."""
from __future__ import annotations

import pytest
from typer.testing import CliRunner

from entelechy.main import app


runner = CliRunner()


class TestCLICommands:
    def test_config_command_outputs_values(self):
        """Test that config command shows configuration values."""
        result = runner.invoke(app, ["config"])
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
        # Ensure no API key is in environment for this test
        import os
        old_key = os.environ.pop("OPENAI_API_KEY", None)
        old_anthropic = os.environ.pop("ANTHROPIC_API_KEY", None)
        try:
            result = runner.invoke(app, ["chat"])
            # Should exit with error due to missing API key
            assert result.exit_code != 0 or "No API key found" in result.output
        finally:
            if old_key is not None:
                os.environ["OPENAI_API_KEY"] = old_key
            if old_anthropic is not None:
                os.environ["ANTHROPIC_API_KEY"] = old_anthropic

    def test_evolve_command_rejects_without_api_key(self):
        """Test that evolve exits gracefully when no API key is present."""
        import os
        old_key = os.environ.pop("OPENAI_API_KEY", None)
        old_anthropic = os.environ.pop("ANTHROPIC_API_KEY", None)
        try:
            result = runner.invoke(app, ["evolve"])
            # Should exit with error due to missing API key
            assert result.exit_code != 0 or "No API key found" in result.output
        finally:
            if old_key is not None:
                os.environ["OPENAI_API_KEY"] = old_key
            if old_anthropic is not None:
                os.environ["ANTHROPIC_API_KEY"] = old_anthropic

    def test_help_shows_all_commands(self):
        """Test that help text lists all expected commands."""
        result = runner.invoke(app, ["--help"])
        assert result.exit_code == 0
        assert "chat" in result.output
        assert "evolve" in result.output
        assert "skills" in result.output
        assert "reflect" in result.output
        assert "config" in result.output
