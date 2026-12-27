"""能力中心（Capability Center）：命名空间配置读写 + 真实能力清单汇总。"""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from entelechy import capabilities as caps
from entelechy.capabilities import (
    CapabilityConflictError,
    CapabilityValidationError,
    build_inventory,
    get_capabilities_config,
    save_capabilities_config,
)
from entelechy.config import AgentConfig
from entelechy.browser.automation import BrowserStatus


@pytest.fixture()
def isolated_config(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> Path:
    """Keep config.json / browser_policy.json inside tmp so tests never touch ~/.config."""
    monkeypatch.setenv("ENTELECHY_CONFIG_DIR", str(tmp_path / "config"))
    monkeypatch.setenv("ENTELECHY_BROWSER_POLICY_PATH", str(tmp_path / "browser_policy.json"))
    return tmp_path


class _FakeMarketplace:
    def __init__(self, items=None, boom: bool = False) -> None:
        self._items = items or []
        self._boom = boom

    def list_local(self):
        if self._boom:
            raise RuntimeError("marketplace offline")
        return list(self._items)


class _FakeSkill:
    def __init__(self, name: str, source: str = "builtin", installed: bool = True, **extra) -> None:
        self.name = name
        self.version = extra.get("version", "1.0.0")
        self.description = extra.get("description", f"{name} skill")
        self.author = extra.get("author", "entelechy")
        self.category = extra.get("category", "general")
        self.triggers = extra.get("triggers", ["demo"])
        self.source = source
        self.path = extra.get("path", f"/skills/{name}")
        self.has_scripts = extra.get("has_scripts", False)
        self.installed = installed
        self.remote_slug = extra.get("remote_slug", "")


class _FakeGateway:
    def status(self):
        return {
            "ok": True,
            "channels": {
                "feishu": {
                    "id": "feishu",
                    "label": "飞书",
                    "desc": "飞书机器人",
                    "group": "推送通道",
                    "bound": True,
                    "enabled": True,
                    "tested_ok": True,
                },
                "telegram": {
                    "id": "telegram",
                    "label": "Telegram",
                    "desc": "Telegram Bot",
                    "group": "推送通道",
                    "bound": False,
                    "enabled": False,
                    "tested_ok": False,
                },
            },
        }


class _FakeMcpRuntime:
    async def list_servers(self):
        return [
            {
                "name": "docs",
                "transport": "http",
                "url": "http://127.0.0.1:3100",
                "connected": True,
                "tool_count": 2,
                "configured": True,
                "tools": [
                    {"name": "search", "prefixed": "mcp_docs_search", "description": "search docs"},
                    {"name": "fetch", "prefixed": "mcp_docs_fetch", "description": "fetch doc"},
                ],
            },
            {
                "name": "broken",
                "transport": "http",
                "url": "http://127.0.0.1:3101",
                "connected": False,
                "tool_count": 0,
                "configured": True,
                "tools": [],
            },
        ]


class _FakeBrowserEngine:
    def status(self):
        return BrowserStatus(
            available=True,
            browser_installed=True,
            running=False,
            message="浏览器引擎就绪，可打开网页。",
        )


def _patch_inventory_sources(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("entelechy.browser.automation.get_engine", lambda: _FakeBrowserEngine())
    monkeypatch.setattr(
        "entelechy.tools.native_browser.native_status",
        lambda: {"frontend_connected": True, "pending": 0},
    )
    monkeypatch.setattr(
        "entelechy.tools.computer_use.computer_use_status",
        lambda: {
            "platform": "macOS",
            "supported": True,
            "screen_recording": False,
            "accessibility": True,
            "ax_trusted": True,
            "screen": {"width": 1512, "height": 982, "scale": 2},
            "frontmost_app": "Finder",
            "hint": "请授权",
        },
    )
    monkeypatch.setattr("entelechy.tools.mcp_runtime.get_runtime", lambda: _FakeMcpRuntime())
    monkeypatch.setattr("entelechy.gateway.manager.get_gateway", lambda: _FakeGateway())


# ---------------------------------------------------------------------------
# Config namespace reads / writes
# ---------------------------------------------------------------------------


class TestCapabilitiesConfig:
    def test_snapshot_exposes_namespaces_defaults_and_fields(self, isolated_config: Path):
        cfg = AgentConfig()
        snap = get_capabilities_config(cfg)
        assert snap["writable"] is True
        assert isinstance(snap["revision"], str) and len(snap["revision"]) >= 8
        by_id = {ns["id"]: ns for ns in snap["namespaces"]}
        assert list(by_id) == ["tools", "browser"]

        tools = by_id["tools"]
        assert tools["writable"] is True
        assert tools["values"] == {
            "default_profile": "core",
            "default_timeout": 60.0,
            "code_execute_timeout": 30.0,
            "max_profile_schema_tokens": 12000,
        }
        assert tools["values"] == tools["defaults"]
        assert not any(tools["overridden"].values())
        field_keys = [field["key"] for field in tools["fields"]]
        assert field_keys == [
            "default_profile",
            "default_timeout",
            "code_execute_timeout",
            "max_profile_schema_tokens",
        ]
        profile_select = tools["fields"][0]
        assert profile_select["kind"] == "select"
        assert [opt["value"] for opt in profile_select["options"]] == [
            "core",
            "office",
            "coding",
            "web",
            "computer",
            "admin",
            "all",
        ]

        browser = by_id["browser"]
        assert browser["configured"] is False
        assert browser["values"] == {
            "homepage": "",
            "searchEngine": "bing",
            "permission": "ask",
            "allowDomains": "",
            "blockDomains": "",
        }
        assert [field["kind"] for field in browser["fields"]] == [
            "text",
            "select",
            "select",
            "textarea",
            "textarea",
        ]

    def test_save_tools_patch_updates_runtime_and_disk(self, isolated_config: Path):
        cfg = AgentConfig()
        before = get_capabilities_config(cfg)
        updated = save_capabilities_config(
            cfg,
            "tools",
            {"default_profile": "coding", "default_timeout": 90, "max_profile_schema_tokens": 20000},
            before["revision"],
        )
        assert updated["revision"] != before["revision"]
        tools = next(ns for ns in updated["namespaces"] if ns["id"] == "tools")
        assert tools["values"]["default_profile"] == "coding"
        assert tools["values"]["default_timeout"] == 90.0
        assert tools["values"]["max_profile_schema_tokens"] == 20000
        assert tools["overridden"]["default_profile"] is True
        assert tools["overridden"]["code_execute_timeout"] is False
        # Runtime cfg updated in place for subsequent runs.
        assert cfg.tools.default_profile == "coding"
        assert cfg.tools.default_timeout == 90.0

        disk = json.loads((isolated_config / "config" / "config.json").read_text(encoding="utf-8"))
        assert disk["tools"]["default_profile"] == "coding"
        assert disk["tools"]["default_timeout"] == 90.0
        assert disk["tools"]["max_profile_schema_tokens"] == 20000
        # API keys never leave the keychain.
        assert disk["llm"]["api_key"] is None

    def test_stale_revision_is_rejected_without_writing(self, isolated_config: Path):
        cfg = AgentConfig()
        stale = get_capabilities_config(cfg)["revision"]
        save_capabilities_config(cfg, "tools", {"default_timeout": 75}, stale)
        with pytest.raises(CapabilityConflictError):
            save_capabilities_config(cfg, "tools", {"default_timeout": 120}, stale)
        assert cfg.tools.default_timeout == 75.0
        disk = json.loads((isolated_config / "config" / "config.json").read_text(encoding="utf-8"))
        assert disk["tools"]["default_timeout"] == 75.0

    @pytest.mark.parametrize(
        "namespace,patch",
        [
            ("nope", {"default_timeout": 10}),
            ("tools", {}),
            ("tools", {"not_a_field": 1}),
            ("tools", {"default_profile": "experimental"}),
            ("tools", {"default_profile": 3}),
            ("tools", {"default_timeout": "soon"}),
            ("tools", {"default_timeout": 0}),
            ("tools", {"default_timeout": 99999}),
            ("tools", {"max_profile_schema_tokens": 500}),
            ("browser", {"searchEngine": "yahoo"}),
            ("browser", {"permission": "always"}),
            ("browser", {"homepage": 42}),
            ("browser", {"unknown": "x"}),
        ],
    )
    def test_invalid_patches_are_rejected(self, isolated_config: Path, namespace: str, patch):
        cfg = AgentConfig()
        snapshot = get_capabilities_config(cfg)
        with pytest.raises(CapabilityValidationError):
            save_capabilities_config(cfg, namespace, patch, snapshot["revision"])
        # Nothing changed and nothing was written.
        assert get_capabilities_config(cfg)["revision"] == snapshot["revision"]
        assert not (isolated_config / "config" / "config.json").exists()

    def test_browser_patch_writes_policy_and_flags_overrides(self, isolated_config: Path):
        cfg = AgentConfig()
        before = get_capabilities_config(cfg)
        updated = save_capabilities_config(
            cfg,
            "browser",
            {
                "homepage": "https://example.com",
                "searchEngine": "google",
                "permission": "read_only",
                "allowDomains": "example.com\n*.internal",
            },
            before["revision"],
        )
        browser = next(ns for ns in updated["namespaces"] if ns["id"] == "browser")
        assert browser["configured"] is True
        assert browser["values"]["searchEngine"] == "google"
        assert browser["values"]["permission"] == "read_only"
        assert browser["overridden"]["homepage"] is True
        assert browser["overridden"]["blockDomains"] is False
        policy = json.loads((isolated_config / "browser_policy.json").read_text(encoding="utf-8"))
        assert policy["homepage"] == "https://example.com"
        assert policy["searchEngine"] == "google"
        assert policy["permission"] == "read_only"
        assert policy["allowDomains"] == "example.com\n*.internal"
        # Tools namespace untouched.
        assert (isolated_config / "config" / "config.json").exists() is False

    def test_unknown_revision_is_accepted_as_force_save(self, isolated_config: Path):
        cfg = AgentConfig()
        updated = save_capabilities_config(cfg, "tools", {"default_timeout": 45}, "")
        tools = next(ns for ns in updated["namespaces"] if ns["id"] == "tools")
        assert tools["values"]["default_timeout"] == 45.0


# ---------------------------------------------------------------------------
# Inventory aggregation
# ---------------------------------------------------------------------------


class TestCapabilityInventory:
    @pytest.mark.asyncio
    async def test_inventory_merges_real_sources(self, isolated_config: Path, monkeypatch):
        _patch_inventory_sources(monkeypatch)
        cfg = AgentConfig()
        inventory = await build_inventory(cfg, marketplace=_FakeMarketplace([_FakeSkill("web_research")]))
        groups = {group["id"]: group for group in inventory["groups"]}
        assert set(groups) == {"task", "global"}
        assert groups["task"]["errors"] == []
        assert groups["global"]["errors"] == []

        profiles = {item["short"]: item for item in groups["task"]["items"]}
        assert list(profiles) == [
            "core",
            "office",
            "coding",
            "web",
            "computer",
            "experimental",
            "admin",
            "all",
        ]
        assert profiles["core"]["status"] == "enabled"
        assert profiles["core"]["meta"]["default"] is True
        assert profiles["core"]["counts"]["tools"] > 0
        assert profiles["office"]["status"] == "conditional"
        assert profiles["office"]["conditional"] is True
        assert profiles["office"]["condition_kind"] == "intent"
        assert profiles["experimental"]["status"] == "disabled"
        assert profiles["experimental"]["condition_kind"] == "optIn"
        assert profiles["all"]["counts"]["tools"] >= profiles["core"]["counts"]["tools"]

        global_items = {item["id"]: item for item in groups["global"]["items"]}
        assert global_items["browser:relay"]["status"] == "enabled"
        assert global_items["browser:relay"]["meta"]["relay_connected"] is True

        computer = global_items["computer:use"]
        assert computer["status"] == "conditional"
        assert computer["condition_kind"] == "permissions"
        assert computer["meta"]["screen_recording"] is False
        assert computer["meta"]["accessibility"] is True

        assert global_items["mcp:docs"]["status"] == "enabled"
        assert global_items["mcp:docs"]["counts"]["tools"] == 2
        assert global_items["mcp:docs"]["tools"][0]["prefixed"] == "mcp_docs_search"
        assert global_items["mcp:broken"]["status"] == "failed"
        assert global_items["mcp:broken"]["failed"] is True
        assert global_items["mcp:broken"]["condition_kind"] == "unreachable"

        assert global_items["gateway:feishu"]["status"] == "enabled"
        assert global_items["gateway:telegram"]["status"] == "disabled"
        assert global_items["gateway:telegram"]["condition_kind"] == "unbound"

        skill = global_items["skill:web_research"]
        assert skill["status"] == "enabled"
        assert skill["source"] == "builtin"
        assert skill["counts"]["triggers"] == 1

        assert inventory["counts"]["total"] == len(groups["task"]["items"]) + len(
            groups["global"]["items"]
        )
        assert inventory["counts"]["failed"] == 1
        assert inventory["default_profile"] == "core"

    @pytest.mark.asyncio
    async def test_default_profile_changes_profile_states(self, isolated_config: Path, monkeypatch):
        _patch_inventory_sources(monkeypatch)
        cfg = AgentConfig()
        save_capabilities_config(cfg, "tools", {"default_profile": "office"}, "")
        inventory = await build_inventory(cfg, marketplace=_FakeMarketplace([]))
        profiles = {
            item["short"]: item for item in inventory["groups"][0]["items"]
        }
        assert profiles["office"]["status"] == "enabled"
        assert profiles["office"]["conditional"] is False
        assert profiles["office"]["runtime"] == "active"
        # Non-core default disables intent auto-upgrade.
        assert profiles["coding"]["status"] == "disabled"
        assert profiles["coding"]["condition_kind"] == "optIn"
        assert profiles["core"]["status"] == "enabled"
        assert inventory["default_profile"] == "office"

    @pytest.mark.asyncio
    async def test_broken_source_is_isolated(self, isolated_config: Path, monkeypatch):
        _patch_inventory_sources(monkeypatch)
        cfg = AgentConfig()
        inventory = await build_inventory(
            cfg, marketplace=_FakeMarketplace([_FakeSkill("demo")], boom=True)
        )
        groups = {group["id"]: group for group in inventory["groups"]}
        assert len(groups["global"]["errors"]) == 1
        assert groups["global"]["errors"][0].startswith("skills:")
        # Other global items still listed.
        ids = {item["id"] for item in groups["global"]["items"]}
        assert "browser:relay" in ids and "mcp:docs" in ids
        assert not any(item["kind"] == "skill" for item in groups["global"]["items"])

    @pytest.mark.asyncio
    async def test_installed_skill_must_be_installed_flag(self, isolated_config: Path, monkeypatch):
        _patch_inventory_sources(monkeypatch)
        cfg = AgentConfig()
        marketplace = _FakeMarketplace(
            [
                _FakeSkill("local_skill", source="installed", installed=False),
                _FakeSkill("user_skill", source="user", installed=False),
            ]
        )
        inventory = await build_inventory(cfg, marketplace=marketplace)
        skills = {
            item["short"]: item
            for item in inventory["groups"][1]["items"]
            if item["kind"] == "skill"
        }
        assert skills["local_skill"]["status"] == "disabled"
        assert skills["local_skill"]["condition_kind"] == "notInstalled"
        assert skills["user_skill"]["status"] == "enabled"


# ---------------------------------------------------------------------------
# HTTP surface
# ---------------------------------------------------------------------------


class TestCapabilitiesApi:
    def _client(self, monkeypatch, marketplace=None):
        from fastapi.testclient import TestClient

        from entelechy import api_server

        _patch_inventory_sources(monkeypatch)
        previous_cfg = api_server._api_state.get("config")
        previous_market = api_server._api_state.get("skill_marketplace")
        api_server._api_state["config"] = AgentConfig()
        api_server._api_state["skill_marketplace"] = marketplace or _FakeMarketplace(
            [_FakeSkill("demo")]
        )
        client = TestClient(api_server.create_app())
        return client, api_server, previous_cfg, previous_market

    @staticmethod
    def _restore(api_server, previous_cfg, previous_market) -> None:
        if previous_cfg is None:
            api_server._api_state.pop("config", None)
        else:
            api_server._api_state["config"] = previous_cfg
        if previous_market is None:
            api_server._api_state.pop("skill_marketplace", None)
        else:
            api_server._api_state["skill_marketplace"] = previous_market

    def test_config_get_save_conflict_and_validation(self, isolated_config: Path, monkeypatch):
        client, api_server, previous_cfg, previous_market = self._client(monkeypatch)
        try:
            snap = client.get("/capabilities/config")
            assert snap.status_code == 200
            body = snap.json()
            revision = body["revision"]
            assert {ns["id"] for ns in body["namespaces"]} == {"tools", "browser"}

            saved = client.post(
                "/capabilities/config",
                json={"namespace": "tools", "patch": {"default_timeout": 120}, "revision": revision},
            )
            assert saved.status_code == 200
            saved_body = saved.json()
            assert saved_body["ok"] is True
            tools = next(ns for ns in saved_body["config"]["namespaces"] if ns["id"] == "tools")
            assert tools["values"]["default_timeout"] == 120.0
            new_revision = saved_body["config"]["revision"]
            assert new_revision != revision

            conflict = client.post(
                "/capabilities/config",
                json={"namespace": "tools", "patch": {"default_timeout": 60}, "revision": revision},
            )
            assert conflict.status_code == 409
            assert conflict.json()["code"] == "conflict"

            invalid = client.post(
                "/capabilities/config",
                json={"namespace": "tools", "patch": {"default_timeout": 0}, "revision": new_revision},
            )
            assert invalid.status_code == 400

            missing = client.post("/capabilities/config", json={"namespace": "nope", "patch": {}})
            assert missing.status_code == 400
        finally:
            self._restore(api_server, previous_cfg, previous_market)

    def test_inventory_endpoint(self, isolated_config: Path, monkeypatch):
        client, api_server, previous_cfg, previous_market = self._client(monkeypatch)
        try:
            resp = client.get("/capabilities/inventory")
            assert resp.status_code == 200
            body = resp.json()
            assert body["ok"] is True
            assert [group["id"] for group in body["groups"]] == ["task", "global"]
            assert body["counts"]["total"] > 0
            kinds = {item["kind"] for group in body["groups"] for item in group["items"]}
            assert {"profile", "skill", "mcp", "gateway", "browser", "computer"} <= kinds
        finally:
            self._restore(api_server, previous_cfg, previous_market)

    def test_config_save_path_is_local_only(self):
        from entelechy import api_server

        assert "/capabilities/config" in api_server._LOCAL_ONLY_MUTATION_PREFIXES
        # A remote client is denied while loopback clients still pass.
        assert api_server._local_request_denial("POST", "/capabilities/config", None, "203.0.113.9")
        assert api_server._local_request_denial("POST", "/capabilities/config", None, "127.0.0.1") is None


class TestCapabilityMarket:
    """能力市场：本地技能目录 + SkillHub 公共目录（无需 API Key）。"""

    @staticmethod
    def _isolate_skillhub(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
        from entelechy.market import skillhub as skillhub_mod

        monkeypatch.setattr(skillhub_mod, "SKILLHUB_CONFIG_PATH", tmp_path / "skillhub.json")

    def test_market_uses_public_catalog_without_key(
        self, isolated_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        import asyncio

        self._isolate_skillhub(tmp_path, monkeypatch)
        from entelechy.market import skillhub_client as client_mod

        class FakeClient:
            def __init__(self, api_key=None, timeout=10.0):
                self.api_key = api_key

            async def search_public(self, query="", limit=24):
                return client_mod.SearchResult(
                    query=query,
                    skills=[
                        client_mod.SkillInfo(
                            name="ppt-win32com-editor",
                            slug="ppt-win32com-editor",
                            title="PPT全局美化",
                            description="edit slides",
                            category="office-efficiency",
                            author="user_bd21c5dc",
                            namespace="user_bd21c5dc",
                            canonical="@user_bd21c5dc/ppt-win32com-editor",
                            version="1.0.0",
                            source="community",
                            downloads=318606,
                            stars=21,
                        )
                    ],
                    total=1,
                    source="skillhub",
                )

        monkeypatch.setattr(client_mod, "SkillHubClient", FakeClient)
        data = asyncio.run(caps.search_market(marketplace=_FakeMarketplace([_FakeSkill("demo")])))
        assert data["ok"] is True
        assert data["configured"] is False
        assert data["source"] == "skillhub"
        assert data["remote"][0]["name"] == "PPT全局美化"
        assert data["remote"][0]["category_label"] == "办公效率"
        assert data["remote"][0]["version"] == "1.0.0"
        assert data["remote"][0]["installed"] is False
        assert data["local"][0]["name"] == "demo"
        assert any(c["key"] == "office-efficiency" for c in data["categories"])

    def test_save_and_clear_market_key(self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
        self._isolate_skillhub(tmp_path, monkeypatch)
        from entelechy.market import skillhub as skillhub_mod

        caps.save_market_key("sk-test-1234567890")
        saved = json.loads(skillhub_mod.SKILLHUB_CONFIG_PATH.read_text())
        assert saved["api_key"] == "sk-test-1234567890"
        assert (skillhub_mod.SKILLHUB_CONFIG_PATH.stat().st_mode & 0o777) == 0o600
        state = caps.market_key_state()
        assert state["configured"] is True
        assert state["key_hint"] == "sk-t...7890"

        caps.save_market_key("")
        assert caps.market_key_state()["configured"] is False

    def test_market_search_marks_installed_skills(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        import asyncio

        self._isolate_skillhub(tmp_path, monkeypatch)
        from entelechy.market import skillhub_client as client_mod

        class FakeClient:
            def __init__(self, api_key=None, timeout=10.0):
                self.api_key = api_key

            async def search_public(self, query="", limit=24):
                return client_mod.SearchResult(
                    query=query,
                    skills=[
                        client_mod.SkillInfo(
                            name="PDF Tools",
                            slug="pdf-tools",
                            description="extract text",
                            category="office-efficiency",
                            author="alice",
                            stars=3,
                            downloads=42,
                            tags=["pdf"],
                        ),
                        client_mod.SkillInfo(name="Other", slug="other"),
                    ],
                    total=2,
                    source="skillhub",
                )

        monkeypatch.setattr(client_mod, "SkillHubClient", FakeClient)
        data = asyncio.run(
            caps.search_market(
                query="pdf",
                marketplace=_FakeMarketplace([_FakeSkill("pdf_tools", remote_slug="pdf-tools")]),
            )
        )
        assert data["source"] == "skillhub"
        assert data["total"] == 2
        assert [r["slug"] for r in data["remote"]] == ["pdf-tools", "other"]
        assert data["remote"][0]["installed"] is True
        assert data["remote"][1]["installed"] is False
        assert data["remote"][0]["downloads"] == 42

    def test_market_search_degrades_when_skillhub_fails(
        self, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        import asyncio

        self._isolate_skillhub(tmp_path, monkeypatch)
        from entelechy.market import skillhub_client as client_mod

        class BoomClient:
            def __init__(self, api_key=None, timeout=10.0):
                self.api_key = api_key

            async def search_public(self, query="", limit=24):
                raise RuntimeError("upstream down")

        monkeypatch.setattr(client_mod, "SkillHubClient", BoomClient)
        data = asyncio.run(caps.search_market(query="pdf", marketplace=_FakeMarketplace([_FakeSkill("demo")])))
        assert data["ok"] is True
        assert data["remote"] == []
        assert "upstream down" in data["note"]
        assert any("skillhub" in err for err in data["errors"])
        assert data["local"][0]["name"] == "demo"

    def test_market_endpoints_and_local_only(
        self, isolated_config: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
    ):
        from entelechy import api_server
        from entelechy.market import skillhub as skillhub_mod
        from entelechy.market import skillhub_client as client_mod

        self._isolate_skillhub(tmp_path, monkeypatch)

        class EmptyClient:
            def __init__(self, api_key=None, timeout=10.0):
                self.api_key = api_key

            async def search_public(self, query="", limit=24):
                return client_mod.SearchResult(query=query, skills=[], total=0, source="skillhub")

        monkeypatch.setattr(client_mod, "SkillHubClient", EmptyClient)
        client, api_server_mod, previous_cfg, previous_market = TestCapabilitiesApi()._client(monkeypatch)
        try:
            resp = client.get("/capabilities/market")
            assert resp.status_code == 200
            body = resp.json()
            assert body["ok"] is True
            assert body["configured"] is False
            assert body["local"][0]["name"] == "demo"

            cleared = client.post("/capabilities/market/key", json={"api_key": ""})
            assert cleared.status_code == 200
            assert cleared.json()["configured"] is False

            too_long = client.post("/capabilities/market/key", json={"api_key": "x" * 600})
            assert too_long.status_code == 400
        finally:
            TestCapabilitiesApi._restore(api_server_mod, previous_cfg, previous_market)
        assert "/capabilities/market" in api_server._LOCAL_ONLY_MUTATION_PREFIXES
        assert api_server._local_request_denial("POST", "/capabilities/market/key", None, "203.0.113.9")
        assert api_server._local_request_denial("POST", "/capabilities/market/key", None, "127.0.0.1") is None

    def test_public_catalog_merges_seeds_round_robin_and_dedupes(self):
        from entelechy.market.skillhub_client import SkillInfo, merge_public_catalog

        def mk(slug: str, namespace: str = "community") -> SkillInfo:
            return SkillInfo(
                name=slug, slug=slug, namespace=namespace, canonical=f"@{namespace}/{slug}", title=slug
            )

        groups = [
            [mk("a"), mk("b"), mk("x", "other")],
            [mk("b"), mk("c"), mk("d")],
            [mk("a"), mk("e")],
        ]
        merged, unique = merge_public_catalog(groups, 5)
        # 轮询合并：先各 seed 的第 1 条，再第 2 条……；同名 canonical 只保留一次
        assert [item.slug for item in merged] == ["a", "b", "c", "e", "x"]
        assert unique == 6
        assert [item.slug for item in merge_public_catalog(groups, 100)[0]] == ["a", "b", "c", "e", "x", "d"]
