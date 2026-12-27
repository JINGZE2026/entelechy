"""W30 Phase 5D: browser policy as a single source of truth (UI + API + Agent tools)."""
from __future__ import annotations

import json
from pathlib import Path
from types import SimpleNamespace

from fastapi.testclient import TestClient

ROOT = Path(__file__).resolve().parent.parent
SRC = ROOT / "client" / "src"


def _read(path: Path) -> str:
    return path.read_text(encoding="utf-8")


class TestBrowserPolicyUnit:
    def test_defaults_and_unconfigured_flag(self, tmp_path, monkeypatch):
        from entelechy.security.browser_policy import get_browser_policy

        monkeypatch.setenv("ENTELECHY_BROWSER_POLICY_PATH", str(tmp_path / "policy.json"))
        policy = get_browser_policy(include_meta=True)
        assert policy["configured"] is False
        assert policy["searchEngine"] == "bing"
        assert policy["permission"] == "ask"
        assert policy["allowDomains"] == "" and policy["blockDomains"] == ""

    def test_save_normalizes_and_roundtrips(self, tmp_path, monkeypatch):
        from entelechy.security.browser_policy import get_browser_policy, save_browser_policy

        path = tmp_path / "nested" / "policy.json"
        monkeypatch.setenv("ENTELECHY_BROWSER_POLICY_PATH", str(path))
        saved = save_browser_policy({
            "homepage": "https://example.com",
            "searchEngine": "duckduckgo",
            "permission": "root",
            "allowDomains": "Example.com",
            "blockDomains": "bad.example",
            "unexpected": "ignored",
        })
        assert saved == {
            "homepage": "https://example.com",
            "searchEngine": "bing",
            "permission": "ask",
            "allowDomains": "Example.com",
            "blockDomains": "bad.example",
        }
        assert path.is_file()
        loaded = get_browser_policy(include_meta=True)
        assert loaded["configured"] is True
        assert loaded["blockDomains"] == "bad.example"
        assert "unexpected" not in loaded

    def test_url_policy_matching(self, tmp_path, monkeypatch):
        from entelechy.security.browser_policy import check_browser_url

        monkeypatch.setenv("ENTELECHY_BROWSER_POLICY_PATH", str(tmp_path / "policy.json"))
        block = {"blockDomains": "blocked.example, www.adult.example", "allowDomains": ""}
        assert check_browser_url("https://blocked.example/a", block) is not None
        assert check_browser_url("https://sub.blocked.example/a", block) is not None
        assert check_browser_url("https://www.adult.example/x", block) is not None
        assert check_browser_url("https://allowed.example/x", block) is None
        assert check_browser_url("https://notblocked.example/x", block) is None
        assert check_browser_url("ftp://allowed.example/x", block) is not None
        assert check_browser_url("", block) is not None

        allow = {"blockDomains": "", "allowDomains": "docs.example.com\ninternal.example"}
        assert check_browser_url("https://docs.example.com/a", allow) is None
        assert check_browser_url("https://api.internal.example/a", allow) is None
        assert check_browser_url("https://other.example/a", allow) is not None

    def test_read_only_permission_blocks_interactions(self, tmp_path, monkeypatch):
        from entelechy.security.browser_policy import browser_permission_blocked

        monkeypatch.setenv("ENTELECHY_BROWSER_POLICY_PATH", str(tmp_path / "policy.json"))
        read_only = {"permission": "read_only"}
        assert browser_permission_blocked("click", read_only) is not None
        assert browser_permission_blocked("fill", read_only) is not None
        assert browser_permission_blocked("navigate", read_only) is None
        for mode in ("ask", "allow"):
            assert browser_permission_blocked("click", {"permission": mode}) is None


class TestBrowserPolicyApi:
    def _client(self, monkeypatch, tmp_path: Path):
        from entelechy import api_server

        monkeypatch.setenv("ENTELECHY_BROWSER_POLICY_PATH", str(tmp_path / "policy.json"))
        return TestClient(api_server.create_app())

    def test_policy_roundtrip_and_meta(self, tmp_path, monkeypatch):
        with self._client(monkeypatch, tmp_path) as client:
            initial = client.get("/browser/policy")
            assert initial.status_code == 200, initial.text
            assert initial.json()["configured"] is False

            saved = client.post(
                "/browser/policy",
                json={"homepage": "https://home.example", "searchEngine": "baidu", "permission": "read_only",
                      "allowDomains": "home.example", "blockDomains": "bad.example"},
            )
            assert saved.status_code == 200, saved.text
            assert saved.json()["searchEngine"] == "baidu"

            loaded = client.get("/browser/policy").json()
            assert loaded["configured"] is True
            assert loaded["homepage"] == "https://home.example"
            assert loaded["permission"] == "read_only"
            assert loaded["blockDomains"] == "bad.example"

            policy_file = tmp_path / "policy.json"
            assert json.loads(policy_file.read_text(encoding="utf-8"))["searchEngine"] == "baidu"

    def test_policy_save_is_local_only_and_origin_guarded(self, tmp_path, monkeypatch):
        from entelechy import api_server

        monkeypatch.setenv("ENTELECHY_BROWSER_POLICY_PATH", str(tmp_path / "policy.json"))
        with TestClient(api_server.create_app(), client=("10.0.0.8", 50000)) as remote:
            denied = remote.post("/browser/policy", json={"homepage": "https://evil.example"})
            assert denied.status_code == 403, denied.text
            assert "local request required" in denied.text

        with TestClient(api_server.create_app()) as client:
            blocked = client.post(
                "/browser/policy",
                json={"homepage": "https://evil.example"},
                headers={"Origin": "https://evil.example"},
            )
            assert blocked.status_code == 403
            assert "untrusted origin" in blocked.text

    def test_engine_endpoints_enforce_policy(self, tmp_path, monkeypatch):
        from entelechy import api_server

        opened: list[str] = []
        acted: list[str] = []

        class FakeEngine:
            def is_available(self):
                return True

            def status(self):
                return SimpleNamespace(available=True, browser_installed=True, running=True, message="ok")

            async def open(self, url):
                opened.append(url)
                return SimpleNamespace(ok=True, title="t", url=url, text="", links=[], screenshot="", error=None)

            async def act(self, action, target="", value=""):
                acted.append(action)
                return SimpleNamespace(ok=True, title="t", url="https://ok.example", text="", links=[], screenshot="", error=None)

            async def new_tab(self, url):
                opened.append(url)
                return {"tab_id": "t1", "url": url}

        monkeypatch.setenv("ENTELECHY_BROWSER_POLICY_PATH", str(tmp_path / "policy.json"))
        monkeypatch.setattr(api_server, "get_browser_engine", lambda: FakeEngine())
        with TestClient(api_server.create_app()) as client:
            saved = client.post(
                "/browser/policy",
                json={"permission": "read_only", "blockDomains": "blocked.example", "allowDomains": ""},
            )
            assert saved.status_code == 200

            denied_open = client.post("/browser/open", json={"url": "https://sub.blocked.example/x"})
            assert denied_open.status_code == 403, denied_open.text
            assert "阻止列表" in denied_open.text

            allowed_open = client.post("/browser/open", json={"url": "https://allowed.example/page"})
            assert allowed_open.status_code == 200, allowed_open.text
            assert opened == ["https://allowed.example/page"]

            denied_act = client.post("/browser/act", json={"action": "click", "target": "button"})
            assert denied_act.status_code == 403
            assert "只读" in denied_act.text

            denied_tab = client.post("/browser/tab", json={"action": "new", "url": "https://blocked.example/"})
            assert denied_tab.status_code == 403

            denied_proxy = client.get("/browser/proxy", params={"url": "https://blocked.example/"})
            assert denied_proxy.status_code == 403
            assert acted == []


class TestBrowserToolsEnforcement:
    def test_navigate_blocks_domain_before_any_fetch(self, tmp_path, monkeypatch):
        import entelechy.tools.browser as browser_tools

        monkeypatch.setenv("ENTELECHY_BROWSER_POLICY_PATH", str(tmp_path / "policy.json"))
        (tmp_path / "policy.json").write_text(
            json.dumps({"blockDomains": "blocked.example", "allowDomains": "", "permission": "ask"}),
            encoding="utf-8",
        )
        fetched: list[str] = []

        async def fake_fetch(url: str):
            fetched.append(url)
            return {"url": url, "title": "ok", "text": "t", "links": [], "html_length": 1}

        monkeypatch.setattr(browser_tools, "_is_webbridge_available", lambda: False)
        monkeypatch.setattr(browser_tools, "_fallback_fetch", fake_fetch)
        # 本用例只验证静态抓取回退链路，显式关闭真实浏览器引擎
        monkeypatch.setattr(browser_tools, "_engine_ready", lambda: False)
        import socket

        def fake_getaddrinfo(host, port, *args, **kwargs):
            if host == "allowed.example":
                return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", ("93.184.216.34", port or 443))]
            raise socket.gaierror("unknown host")

        monkeypatch.setattr(socket, "getaddrinfo", fake_getaddrinfo)

        import asyncio

        blocked = asyncio.run(browser_tools.browser_navigate("https://sub.blocked.example/x"))
        assert blocked["success"] is False and blocked["blocked"] is True
        assert fetched == []

        allowed = asyncio.run(browser_tools.browser_navigate("https://allowed.example/x"))
        assert allowed["url"] == "https://allowed.example/x"
        assert fetched == ["https://allowed.example/x"]

        extracted = asyncio.run(
            browser_tools.browser_extract(context={"last_url": "https://blocked.example/secret"})
        )
        assert extracted["success"] is False and extracted["blocked"] is True
        assert fetched == ["https://allowed.example/x"]

    def test_read_only_blocks_click_and_fill(self, tmp_path, monkeypatch):
        import asyncio

        import entelechy.tools.browser as browser_tools

        monkeypatch.setenv("ENTELECHY_BROWSER_POLICY_PATH", str(tmp_path / "policy.json"))
        (tmp_path / "policy.json").write_text(
            json.dumps({"permission": "read_only", "allowDomains": "", "blockDomains": ""}),
            encoding="utf-8",
        )
        monkeypatch.setattr(browser_tools, "_is_webbridge_available", lambda: False)

        click = asyncio.run(browser_tools.browser_click("#submit"))
        fill = asyncio.run(browser_tools.browser_fill("#q", "hello"))
        assert click["success"] is False and click["blocked"] is True
        assert fill["success"] is False and fill["blocked"] is True


class TestBrowserPolicyFrontendWiring:
    def test_api_client_and_inspector_sync_with_backend(self):
        api_src = _read(SRC / "api.ts")
        assert 'getJSON<BrowserPolicyResponse>("/browser/policy")' in api_src
        assert 'postJSON<BrowserPolicy>("/browser/policy", policy)' in api_src

        inspector = _read(SRC / "components" / "InspectorBrowser.tsx")
        assert "getBrowserPolicy" in inspector and "saveBrowserPolicy" in inspector
        assert "remote.configured" in inspector
        assert "policySyncedRef" in inspector
        assert "sync_browser_policy" in inspector and "save_browser_policy" in inspector

    def test_backend_single_source_of_truth(self):
        server = _read(ROOT / "entelechy" / "api_server.py")
        server += _read(ROOT / "entelechy" / "api_browser_media_routes.py")
        assert '@app.get("/browser/policy")' in server
        assert '@app.post("/browser/policy")' in server
        assert '"/browser/policy",' in server  # local-only mutation prefix
        tools = _read(ROOT / "entelechy" / "tools" / "browser.py")
        assert "from entelechy.security.browser_policy import browser_permission_blocked, check_browser_url" in tools
        assert 'browser_permission_blocked("click")' in tools
        assert 'browser_permission_blocked("fill")' in tools
        assert "check_browser_url(url)" in tools
