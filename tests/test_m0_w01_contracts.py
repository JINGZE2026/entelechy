"""M0/W00-W01 contract tests: data paths, API stop-loss, and learning freeze."""
from __future__ import annotations

from fastapi.testclient import TestClient

from entelechy.config import (
    PROVIDER_PRESETS,
    AgentConfig,
    EvolutionConfig,
    MemoryConfig,
    get_config_dir,
    get_data_paths,
)


class TestDataPaths:
    def test_all_paths_derive_from_isolated_config_dir(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path / "cfg"))
        monkeypatch.delenv("ENTELECHY_GENERATED_DIR", raising=False)
        monkeypatch.delenv("ENTELECHY_UPLOADS_DIR", raising=False)

        paths = get_data_paths()
        assert paths.config_dir == tmp_path / "cfg"
        assert paths.db_path == tmp_path / "cfg" / "entelechy.db"
        assert paths.uploads_dir == tmp_path / "cfg" / "uploads"
        assert paths.skills_dir == tmp_path / "cfg" / "skills"
        assert paths.candidates_dir == tmp_path / "cfg" / "skills" / "_candidates"
        assert paths.automations_file == tmp_path / "cfg" / "automations.json"
        assert paths.anti_patterns_db == tmp_path / "cfg" / "anti_patterns.db"

    def test_config_defaults_use_config_dir_not_cwd(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path / "cfg"))
        cfg = AgentConfig()
        assert cfg.memory.db_path == str(tmp_path / "cfg" / "entelechy.db")
        assert cfg.evolution.skill_dir == str(tmp_path / "cfg" / "skills")
        assert cfg.max_tool_calls >= 6

    def test_relative_memory_and_skill_paths_resolve_under_config_dir(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path / "cfg"))
        cfg = AgentConfig(
            memory={"db_path": "custom.db"},
            evolution={"skill_dir": "custom-skills"},
        )
        assert cfg.memory.db_path == str(tmp_path / "cfg" / "custom.db")
        assert cfg.evolution.skill_dir == str(tmp_path / "cfg" / "custom-skills")

    def test_generated_dir_follows_data_paths(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path / "cfg"))
        monkeypatch.delenv("ENTELECHY_GENERATED_DIR", raising=False)
        from entelechy.generated import get_generated_dir

        assert get_generated_dir() == tmp_path / "cfg" / "generated"
        assert get_generated_dir().is_dir()


class TestApiStopLoss:
    def test_auto_confirm_is_rejected_for_non_loopback_clients(self):
        from entelechy.api_server import create_app

        client = TestClient(create_app())
        for path in ("/task", "/task/stream"):
            response = client.post(path, json={"task": "hi", "auto_confirm": True})
            assert response.status_code == 403
            assert "loopback" in response.text

    def test_upload_uses_config_dir(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path / "cfg"))
        from entelechy.api_server import create_app

        client = TestClient(create_app())
        response = client.post(
            "/upload",
            files={"file": ("note.txt", b"hello upload", "text/plain")},
        )
        assert response.status_code == 200
        payload = response.json()
        upload_root = tmp_path / "cfg" / "uploads"
        assert payload["file_path"].startswith(str(upload_root))
        assert payload["file_size"] == len(b"hello upload")

    def test_oversized_upload_returns_413_not_500(self, tmp_path, monkeypatch):
        monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path / "cfg"))
        from entelechy import api_server

        monkeypatch.setattr(api_server, "_MAX_UPLOAD_BYTES", 4)
        client = TestClient(api_server.create_app())
        response = client.post(
            "/upload",
            files={"file": ("big.txt", b"12345", "text/plain")},
        )
        assert response.status_code == 413

    def test_routes_have_no_duplicate_method_path_pairs(self):
        from entelechy.api_server import create_app

        app = create_app()
        seen: set[tuple[str, str]] = set()
        duplicates: list[tuple[str, str]] = []
        for route in app.routes:
            path = getattr(route, "path", None)
            methods = getattr(route, "methods", None) or set()
            if not path:
                continue
            for method in methods:
                if method in {"HEAD", "OPTIONS"}:
                    continue
                key = (method, path)
                if key in seen:
                    duplicates.append(key)
                seen.add(key)
        assert duplicates == []

    def test_agent_pool_helper_uses_api_state(self):
        from entelechy import api_server

        previous = api_server._api_state.get("agents")
        sentinel = {"session": object()}
        api_server._api_state["agents"] = sentinel
        try:
            assert api_server._agent_pool() is sentinel
        finally:
            if previous is None:
                api_server._api_state.pop("agents", None)
            else:
                api_server._api_state["agents"] = previous

    def test_proxy_preset_does_not_fake_localhost_service(self):
        assert PROVIDER_PRESETS["entelechy"]["base_url"] != "http://127.0.0.1:8787/v1"


class TestBaselineVersions:
    def test_core_version_files_agree(self):
        import re
        from pathlib import Path

        root = Path(__file__).resolve().parents[1]
        expected = "1.10.0"
        pyproject = (root / "pyproject.toml").read_text(encoding="utf-8")
        package_json = (root / "client" / "package.json").read_text(encoding="utf-8")
        tauri_conf = (root / "client" / "src-tauri" / "tauri.conf.json").read_text(encoding="utf-8")
        cargo_toml = (root / "client" / "src-tauri" / "Cargo.toml").read_text(encoding="utf-8")

        assert re.search(r'^version\s*=\s*"1\.10\.0"', pyproject, re.M)
        assert re.search(r'"version"\s*:\s*"1\.10\.0"', package_json)
        assert re.search(r'"version"\s*:\s*"1\.10\.0"', tauri_conf)
        assert re.search(r'^version\s*=\s*"1\.10\.0"', cargo_toml, re.M)
        assert expected == "1.10.0"


class TestLearningFreeze:
    def test_learning_freeze_defaults_on(self):
        assert EvolutionConfig().learning_freeze is True

    def test_legacy_markdown_extraction_returns_candidate_not_active_skill(self, tmp_path):
        from entelechy.core.result import AgentResult
        from entelechy.evolution.promotion_gate import SkillCandidate
        from entelechy.evolution.skill_extractor import SkillExtractor
        from entelechy.memory.skill_memory import SkillMemory

        skill_memory = SkillMemory(skill_dir=str(tmp_path / "skills"))
        extractor = SkillExtractor(
            llm_adapter=object(),
            skill_memory=skill_memory,
            config=EvolutionConfig(skill_dir=str(tmp_path / "skills")),
        )
        result = AgentResult(
            answer="done",
            iterations=2,
            tool_calls=[{"tool": "file_read"}],
            trace=[{"observation": "ok"}],
        )

        candidate = extractor._extract_legacy_markdown(
            "# Legacy Skill\n\n## Description\nA candidate.",
            result,
            "legacy query",
            "legacy-skill",
        )

        assert isinstance(candidate, SkillCandidate)
        assert skill_memory.list_skills() == []
