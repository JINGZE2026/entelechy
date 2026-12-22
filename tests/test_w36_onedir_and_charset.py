"""W36: onedir sidecar packaging + browser charset repair."""
from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class TestOnedirPackaging:
    def test_spec_builds_onedir_collect(self):
        spec = (ROOT / "client/packaging/entelechy-backend.spec").read_text(encoding="utf-8")
        assert "exclude_binaries=True" in spec
        assert "coll = COLLECT(" in spec
        assert "entelechy/browser" in spec  # worker.py datas still bundled

    def test_build_script_stages_resource_dir_and_runs_smoke_from_it(self):
        script = (ROOT / "client/packaging/build_backend.sh").read_text(encoding="utf-8")
        assert "STAGE_DIR=" in script
        assert "src-tauri/backend" in script
        assert '"$STAGE_DIR/entelechy-backend$EXT" --port "$PORT"' in script
        assert "SIDECAR_BUILD_OK" in script

    def test_tauri_conf_uses_resource_not_external_bin(self):
        conf = json.loads((ROOT / "client/src-tauri/tauri.conf.json").read_text(encoding="utf-8"))
        bundle = conf["bundle"]
        assert "externalBin" not in bundle
        assert bundle["resources"] == {"backend/": "backend/"}

    def test_rust_spawn_checks_resource_backend_binary(self):
        src = (ROOT / "client/src-tauri/src/lib.rs").read_text(encoding="utf-8")
        assert "ENTELECHY_BACKEND_BIN" in src
        assert 'resource_dir()' in src
        assert 'join("backend")' in src

    def test_release_script_handles_resource_backend_and_plist_migration(self):
        script = (ROOT / "scripts/release.sh").read_text(encoding="utf-8")
        assert "Entelechy.app/Contents/.*entelechy-backend" in script
        assert "Contents/Resources/backend/entelechy-backend" in script
        assert "Set :ProgramArguments:0" in script


class TestBrowserCharsetRoute:
    def _route(self, *, resource_type="document", content_type="text/html", body: bytes):
        calls = {"continue": 0, "fulfill": []}

        class _Request:
            def __init__(self):
                self.resource_type = resource_type

        class _Response:
            def __init__(self):
                self.headers = {"content-type": content_type}
                self._body = body

            def body(self):
                return self._body

        class _Route:
            request = _Request()

            def fetch(self):
                return _Response()

            def fulfill(self, **kwargs):
                calls["fulfill"].append(kwargs)

            def continue_(self):
                calls["continue"] += 1

        return _Route(), calls

    def test_utf8_html_without_charset_gets_charset_header(self):
        from entelechy.browser.worker import Worker

        route, calls = self._route(body="<html>中文测试</html>".encode("utf-8"))
        Worker()._handle_route(route)
        assert calls["continue"] == 0
        assert len(calls["fulfill"]) == 1
        headers = {k.lower(): v for k, v in calls["fulfill"][0]["headers"].items()}
        assert headers["content-type"].lower() == "text/html; charset=utf-8"
        assert calls["fulfill"][0]["body"] == "<html>中文测试</html>".encode("utf-8")

    def test_declared_meta_charset_is_left_untouched(self):
        from entelechy.browser.worker import Worker

        body = '<html><head><meta charset="utf-8"></head><body>中文</body></html>'.encode("utf-8")
        route, calls = self._route(body=body)
        Worker()._handle_route(route)
        assert len(calls["fulfill"]) == 1
        assert calls["fulfill"][0].get("headers") is None

    def test_non_document_request_is_not_intercepted(self):
        from entelechy.browser.worker import Worker

        route, calls = self._route(resource_type="image", body=b"")
        Worker()._handle_route(route)
        assert calls["continue"] == 1
        assert calls["fulfill"] == []

    def test_invalid_utf8_body_is_left_untouched(self):
        from entelechy.browser.worker import Worker

        route, calls = self._route(body=b"\xff\xfe<html>bad</html>")
        Worker()._handle_route(route)
        assert len(calls["fulfill"]) == 1
        assert calls["fulfill"][0].get("headers") is None
