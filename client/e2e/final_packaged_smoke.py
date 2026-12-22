"""Final packaged desktop smoke (frozen sidecar + bundled app, stdlib only).

Validated by the release pipeline after building the frozen sidecar and
``Entelechy.app``. Override the app binary with ``ENTELECHY_APP_BIN`` when
testing a bundle outside the default target directory.
"""
from __future__ import annotations

import http.client
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
APP_BIN = Path(
    os.environ.get(
        "ENTELECHY_APP_BIN",
        str(
            ROOT
            / "client/src-tauri/target/release/bundle/macos/Entelechy.app/Contents/MacOS/entelechy-desktop"
        ),
    )
)


def free_port() -> int:
    s = socket.socket()
    s.bind(("127.0.0.1", 0))
    port = s.getsockname()[1]
    s.close()
    return port


def req(port: int, method: str, path: str, body: dict | None = None, timeout: float = 120.0):
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=timeout)
    headers = {"Accept": "application/json"}
    data = None
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    conn.request(method, path, body=data, headers=headers)
    resp = conn.getresponse()
    raw = resp.read()
    status = resp.status
    conn.close()
    return status, raw


def get_json(port: int, path: str) -> dict:
    status, raw = req(port, "GET", path)
    assert status == 200, f"GET {path} -> {status}: {raw[:500]!r}"
    return json.loads(raw)


def post_json(port: int, path: str, body: dict) -> dict:
    status, raw = req(port, "POST", path, body)
    assert status == 200, f"POST {path} -> {status}: {raw[:500]!r}"
    return json.loads(raw)


def delete_json(port: int, path: str) -> dict:
    status, raw = req(port, "DELETE", path)
    assert status == 200, f"DELETE {path} -> {status}: {raw[:500]!r}"
    return json.loads(raw)


def wait_health(port: int, proc: subprocess.Popen, log_path: Path, timeout: float = 45.0) -> None:
    deadline = time.time() + timeout
    while time.time() < deadline:
        if proc.poll() is not None:
            tail = log_path.read_text(errors="replace")[-3000:] if log_path.exists() else ""
            raise AssertionError(f"app exited early rc={proc.returncode}\n{tail}")
        try:
            status, _ = req(port, "GET", "/health", timeout=2.0)
            if status == 200:
                return
        except OSError:
            pass
        time.sleep(0.4)
    raise AssertionError("packaged backend did not become healthy")


def main() -> int:
    assert APP_BIN.is_file(), f"missing app binary: {APP_BIN}"
    tmp = Path(tempfile.mkdtemp(prefix="entelechy-final-smoke-"))
    config_dir, home_dir, ws = tmp / "config", tmp / "home", tmp / "workspace"
    for d in (config_dir, home_dir, ws):
        d.mkdir(parents=True, exist_ok=True)
    port = free_port()
    config = {
        "workspace": str(ws),
        "memory": {"db_path": str(config_dir / "entelechy.db")},
        "gateway_enabled": False,
        "otel_enabled": False,
        "log_level": "INFO",
    }
    (config_dir / "config.json").write_text(json.dumps(config), encoding="utf-8")
    env = os.environ.copy()
    env["HOME"] = str(home_dir)
    env["ENTELECHY_CONFIG_DIR"] = str(config_dir)
    env["ENTELECHY_PORT"] = str(port)
    env["ENTELECHY_BIND_HOST"] = "127.0.0.1"
    env.pop("ENTELECHY_NO_ORPHAN_WATCHDOG", None)
    log_path = tmp / "app.log"
    logf = open(log_path, "ab")
    proc = subprocess.Popen([str(APP_BIN)], env=env, stdout=logf, stderr=subprocess.STDOUT, cwd=str(tmp))
    try:
        wait_health(port, proc, log_path)
        print(f"[final] app up pid={proc.pid} port={port}")

        env_resp = get_json(port, "/artifacts/environment")
        deps = env_resp.get("dependencies") or {}
        for mod in ("pandas", "matplotlib", "numpy", "docx", "pptx", "openpyxl", "pymupdf"):
            assert deps.get(mod) is True, (mod, deps)
        print("[final] PASS frozen dependencies", {k: deps.get(k) for k in ("pandas", "matplotlib", "docx", "pptx")})

        office = post_json(port, "/office/eval/golden", {})
        assert office["verified_success"] is True, office
        print("[final] PASS G04/G05/G06 office golden")

        code = post_json(port, "/code/eval/golden", {})
        assert code["verified_success"] is True, code
        print("[final] PASS G07/G08 code golden")

        memory = post_json(port, "/memory/eval/golden", {})
        assert memory["verified_success"] is True, memory
        print("[final] PASS G09-lite memory golden")

        # W14 API smoke: explicit memory CRUD + shadow + candidate isolation.
        project = "final-proj"
        mem = post_json(
            port,
            "/memory/explicit",
            {"kind": "preference", "content": "最终 smoke 偏好：使用蓝色主题", "project": project},
        )
        assert mem["id"] and mem["status"] == "active"
        listing = get_json(port, f"/memory/explicit?project={project}")
        assert listing["count"] == 1
        shadow = post_json(port, "/memory/shadow/retrieve", {"query": "蓝色主题", "project": project})
        assert shadow["injected"] is False
        logs = get_json(port, "/memory/shadow/logs")
        assert logs["count"] >= 1
        tomb = delete_json(port, f"/memory/explicit/{mem['id']}")
        assert tomb["tombstone"]["status"] == "deleted"
        post_json(port, "/memory/explicit-index/rebuild", {})
        print("[final] PASS W14 memory/shadow API")

        stage = post_json(
            port,
            "/evolution/candidates",
            {
                "name": "final-smoke-skill",
                "content": "# final smoke skill\nstep 1",
                "evidence_ids": ["ev-final-1"],
                "source_task_id": "task-final",
                "plan": "apply",
                "preconditions": ["repo"],
                "tools": ["file_read"],
                "validators": ["pytest"],
                "permissions": ["file_read"],
                "fallback": "manual",
            },
        )
        assert stage["isolated"] is True and stage["promoted"] is False
        print("[final] PASS W14 candidate isolation API")

        print("FINAL_PACKAGED_SMOKE_PASS")
        return 0
    finally:
        try:
            if proc.poll() is None:
                proc.kill()
                proc.wait(timeout=5)
        except Exception:
            pass
        deadline = time.time() + 15
        while time.time() < deadline:
            try:
                with socket.create_connection(("127.0.0.1", port), timeout=0.3):
                    time.sleep(0.3)
                    continue
            except OSError:
                break


if __name__ == "__main__":
    sys.exit(main())
