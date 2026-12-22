from __future__ import annotations

import json

import pytest

from entelechy.skills.marketplace import SkillMarketplace


def _write_skill(base, name: str, source_dir: str):
    skill = base / source_dir / name
    (skill / "scripts").mkdir(parents=True)
    (skill / "SKILL.md").write_text(
        f"---\nname: {name}\nversion: 1.0.0\ndescription: test\n---\nInstructions",
        encoding="utf-8",
    )
    return skill


@pytest.mark.asyncio
async def test_untrusted_skill_refuses_soft_sandbox(tmp_path, monkeypatch):
    market = SkillMarketplace(str(tmp_path))
    market.user_dir = tmp_path / "user-skills"
    market.install_dir = market.user_dir
    skill = _write_skill(tmp_path, "remote-script", "user-skills")
    (skill / "scripts" / "main.py").write_text("print('must not run')", encoding="utf-8")
    monkeypatch.setattr("entelechy.core.sandbox.Sandbox._check_docker", lambda _self: False)

    result = await market.run("remote-script")
    assert not result.success
    assert "Docker" in result.error
    assert "must not run" not in result.output


@pytest.mark.asyncio
async def test_trusted_project_skill_runs_without_inheriting_secret(tmp_path, monkeypatch):
    market = SkillMarketplace(str(tmp_path))
    skill = _write_skill(tmp_path, "local-script", ".entelechy/skills")
    (skill / "scripts" / "main.py").write_text(
        "import json, os, sys\nprint(json.dumps({'secret': os.getenv('OPENAI_API_KEY'), 'args': json.loads(sys.argv[1])}))",
        encoding="utf-8",
    )
    monkeypatch.setenv("OPENAI_API_KEY", "must-not-leak")
    monkeypatch.setattr("entelechy.core.sandbox.Sandbox._check_docker", lambda _self: False)

    result = await market.run("local-script", {"value": 42})
    assert result.success
    payload = json.loads(result.output)
    assert payload["secret"] is None
    assert payload["args"] == {"value": 42}
