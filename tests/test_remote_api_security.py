"""Remote API authentication and token disclosure regressions."""

from __future__ import annotations

from fastapi.testclient import TestClient

from entelechy.remote import gateway as remote_gateway_module
from entelechy.remote.gateway import RemoteGateway


def test_remote_status_never_returns_raw_device_token(tmp_path):
    gateway = RemoteGateway(tmp_path / "remote.json")
    paired = gateway.pair()
    status = gateway.status()

    assert "device_token" not in status
    assert paired["device_token"] not in str(status)
    assert status["device_token_masked"].endswith("…")


def test_lan_qr_bootstraps_device_token(tmp_path, monkeypatch):
    gateway = RemoteGateway(tmp_path / "remote.json")
    paired = gateway.pair()
    monkeypatch.setattr(gateway, "_lan_ip", lambda: "192.168.1.9")
    gateway.set_mode("lan", token=paired["device_token"])

    qr = gateway.qr()

    assert "#device_token=" in qr["url"]
    assert paired["device_token"] in qr["url"]


def test_external_bind_requires_token_for_full_api(tmp_path, monkeypatch):
    gateway = RemoteGateway(tmp_path / "remote.json")
    paired = gateway.pair()
    monkeypatch.setattr(remote_gateway_module, "_GATEWAY", gateway)
    monkeypatch.setenv("ENTELECHY_BIND_HOST", "0.0.0.0")

    from entelechy.api_server import create_app

    client = TestClient(create_app())
    assert client.get("/health").status_code == 200
    assert client.get("/remote/status").status_code == 401

    response = client.get(
        "/remote/status",
        headers={"X-Device-Token": paired["device_token"]},
    )
    assert response.status_code == 200
    assert paired["device_token"] not in response.text


def test_paired_browser_can_bootstrap_web_ui(tmp_path, monkeypatch):
    gateway = RemoteGateway(tmp_path / "remote.json")
    paired = gateway.pair()
    monkeypatch.setattr(remote_gateway_module, "_GATEWAY", gateway)
    monkeypatch.setenv("ENTELECHY_BIND_HOST", "0.0.0.0")
    web_dist = tmp_path / "dist"
    assets = web_dist / "assets"
    assets.mkdir(parents=True)
    (web_dist / "index.html").write_text(
        '<html><script src="/assets/app.js"></script>Entelechy</html>',
        encoding="utf-8",
    )
    (assets / "app.js").write_text("window.entelechy = true", encoding="utf-8")
    monkeypatch.setenv("ENTELECHY_WEB_DIST", str(web_dist))

    from entelechy.api_server import create_app

    client = TestClient(create_app())
    # The inert SPA shell is public so the URL fragment can bootstrap auth;
    # fragments are intentionally invisible to the HTTP server.
    response = client.get("/")
    assert response.status_code == 200
    assert "Entelechy" in response.text
    assert "set-cookie" not in response.headers
    assert client.get("/assets/app.js").status_code == 200
    # Data/control APIs remain protected until JS supplies the fragment token
    # through X-Device-Token.
    assert client.get("/remote/status").status_code == 401
    assert client.get(
        "/remote/status", headers={"X-Device-Token": paired["device_token"]}
    ).status_code == 200


def test_loopback_bind_does_not_require_remote_token(monkeypatch):
    monkeypatch.setenv("ENTELECHY_BIND_HOST", "127.0.0.1")
    from entelechy.api_server import create_app

    assert TestClient(create_app()).get("/remote/status").status_code == 200


def test_remote_task_claim_and_completion_lifecycle(tmp_path):
    gateway = RemoteGateway(tmp_path / "remote.json")
    paired = gateway.pair()
    token = paired["device_token"]
    pushed = gateway.push("整理今天的会议纪要", token=token, from_device="phone")
    assert pushed["ok"]

    claimed = gateway.claim(pushed["id"], token=token)
    assert claimed["ok"]
    assert claimed["item"]["status"] == "running"
    assert gateway.claim(pushed["id"], token=token)["status"] == 409

    completed = gateway.complete(pushed["id"], token=token, result="已整理")
    assert completed["ok"]
    assert completed["item"]["status"] == "completed"
    assert completed["item"]["result"] == "已整理"


def test_filesystem_api_is_jailed_to_authorized_workspace(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    allowed = workspace / "allowed.txt"
    allowed.write_text("safe", encoding="utf-8")
    outside = tmp_path / "outside.txt"
    outside.write_text("secret", encoding="utf-8")
    monkeypatch.setenv("ENTELECHY_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("ENTELECHY_WORKSPACE_ROOTS", str(workspace))

    from entelechy.api_server import create_app

    client = TestClient(create_app())
    assert client.get("/fs/read", params={"path": str(allowed)}).status_code == 200
    assert client.get("/fs/read", params={"path": str(outside)}).status_code == 403
    assert client.delete("/fs/delete", params={"path": str(workspace)}).status_code == 403


def test_filesystem_tree_does_not_follow_symlinks(tmp_path, monkeypatch):
    workspace = tmp_path / "workspace"
    workspace.mkdir()
    outside = tmp_path / "outside"
    outside.mkdir()
    (outside / "secret.txt").write_text("secret", encoding="utf-8")
    (workspace / "escape").symlink_to(outside, target_is_directory=True)
    monkeypatch.setenv("ENTELECHY_BIND_HOST", "127.0.0.1")
    monkeypatch.setenv("ENTELECHY_WORKSPACE_ROOTS", str(workspace))

    from entelechy.api_server import create_app

    response = TestClient(create_app()).get("/fs/tree", params={"path": str(workspace)})
    assert response.status_code == 200
    assert "secret.txt" not in response.text
    assert "escape" not in response.text
