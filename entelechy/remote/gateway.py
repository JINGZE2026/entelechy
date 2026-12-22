"""Remote access bridge for Entelechy (P2-2: 云模式 + 移动远程).

This module is the single source of truth for all "control my computer from
elsewhere" behaviour. It is deliberately dependency-light (stdlib + PIL for QR)
so it survives being frozen into the desktop sidecar.

Three capabilities:

1. **Device pairing** — a one-time ``pair()`` mints a ``device_token`` (32 hex
   chars) plus a short 6-char ``pairing_code`` shown in the UI. Every
   state-changing operation (push / pull / set_mode) must present this token,
   so an exposed endpoint cannot be hijacked by a stranger on the LAN.

2. **LAN mode** — computes the machine's LAN IP and a QR code encoding
   ``http://<lan-ip>:<port>``. A phone on the same WiFi scans it and opens the
   normal web UI. (Actually binding 0.0.0.0 is opt-in via ``set_mode`` + a
   one-time restart, gated by ``ENTELECHY_BIND_HOST`` in the Rust launcher.)

3. **Relay (cloud) mode** — a pluggable ``RelayClient`` that registers the
   device with a relay URL, polls ``/devices/<token>/commands`` and enqueues
   incoming tasks into the local inbox. The client is stdlib-only so it works
   in the frozen binary; the relay server itself is something the user deploys
   (a local mock relay exists for offline testing).

4. **Push inbox** — the universal "phone → desktop" delivery channel. A phone
   (or the relay client) calls ``push(task)``; the desktop agent later
   ``pull()``s the queue. Persisted to ``~/.entelechy/remote.json``.

Security note: the default mode is ``off`` and the server binds loopback only.
Remote reachability is an explicit, reversible user action.
"""
from __future__ import annotations

import base64
import json
import os
import secrets
import socket
import threading
import time
import urllib.error
import urllib.request
from pathlib import Path
from typing import Any, Dict, List, Optional

CONFIG_PATH = Path(os.path.expanduser("~/.entelechy/remote.json"))
DEFAULT_PORT = int(os.environ.get("ENTELECHY_PORT", "18755"))


class RemoteGateway:
    """Stateful, thread-safe bridge between this desktop and remote controllers."""

    def __init__(self, config_path: str | Path | None = None) -> None:
        self._config_path = Path(config_path) if config_path else CONFIG_PATH
        self._lock = threading.RLock()
        self._state: Dict[str, Any] = {
            "enabled": False,
            "mode": "off",  # off | lan | relay
            "device_token": None,
            "pairing_code": None,
            "relay_url": None,
            "bind_host": "127.0.0.1",
            "port": DEFAULT_PORT,
            "paired_at": None,
            "queue": [],  # [{id, from, task, created_at, status}]
        }
        self._relay_thread: Optional[threading.Thread] = None
        self._relay_stop = threading.Event()
        self._load()

    # ------------------------------------------------------------------ io
    def _load(self) -> None:
        try:
            if self._config_path.exists():
                with open(self._config_path) as fh:
                    data = json.load(fh)
                for key in list(self._state.keys()):
                    if key in data:
                        self._state[key] = data[key]
        except Exception:
            pass
        if os.environ.get("ENTELECHY_PORT"):
            try:
                self._state["port"] = int(os.environ["ENTELECHY_PORT"])
            except ValueError:
                pass
        token_file = os.environ.get("ENTELECHY_DEVICE_TOKEN_FILE")
        if token_file:
            path = Path(token_file)
            try:
                token = path.read_text(encoding="utf-8").strip()
            except OSError as exc:
                raise RuntimeError(
                    "cannot read ENTELECHY_DEVICE_TOKEN_FILE"
                ) from exc
            if len(token) < 32 or len(token) > 512 or any(ch.isspace() for ch in token):
                raise ValueError(
                    "ENTELECHY_DEVICE_TOKEN_FILE must contain a 32-512 character token"
                )
            # A mounted deployment secret is authoritative over persisted
            # pairing state and never needs to be written back to disk.
            self._state["device_token"] = token
            self._state["pairing_code"] = None
            self._state["enabled"] = True
            self._state["paired_at"] = self._state.get("paired_at") or time.time()

    def _save(self) -> None:
        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        with open(self._config_path, "w") as fh:
            json.dump(self._state, fh, indent=2)

    # --------------------------------------------------------------- helpers
    def _lan_ip(self) -> str:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        try:
            sock.connect(("8.8.8.8", 80))
            return sock.getsockname()[0]
        except Exception:
            return "127.0.0.1"
        finally:
            sock.close()

    def _url(self) -> str:
        mode = self._state["mode"]
        if mode == "lan":
            return f"http://{self._lan_ip()}:{self._state['port']}"
        if mode == "relay" and self._state.get("relay_url"):
            return f"{self._state['relay_url'].rstrip('/')}/d/{self._state['device_token']}"
        return f"http://127.0.0.1:{self._state['port']}"

    def _check_token(self, token: Optional[str]) -> bool:
        expected = self._state.get("device_token")
        return bool(expected) and token == expected

    def authenticate(self, token: Optional[str]) -> bool:
        """Validate a device token without exposing the stored secret."""
        return self._check_token(token)

    def is_paired(self) -> bool:
        """Return whether remote authentication has a usable credential."""
        return bool(self._state.get("device_token"))

    # --------------------------------------------------------------- pairing
    def pair(self) -> Dict[str, Any]:
        with self._lock:
            token = secrets.token_hex(16)
            code = secrets.token_hex(3).upper()  # 6 hex chars, human-friendly
            self._state["device_token"] = token
            self._state["pairing_code"] = code
            self._state["paired_at"] = time.time()
            self._state["enabled"] = True
            self._save()
            return {
                "ok": True,
                "device_token": token,
                "pairing_code": code,
                "paired_at": self._state["paired_at"],
            }

    def unpair(self) -> Dict[str, Any]:
        with self._lock:
            self._stop_relay()
            self._state["device_token"] = None
            self._state["pairing_code"] = None
            self._state["enabled"] = False
            self._state["mode"] = "off"
            self._state["bind_host"] = "127.0.0.1"
            self._state["queue"] = []
            self._save()
            return {"ok": True}

    # ----------------------------------------------------------------- mode
    def set_mode(
        self,
        mode: str,
        relay_url: Optional[str] = None,
        token: Optional[str] = None,
    ) -> Dict[str, Any]:
        if mode not in ("off", "lan", "relay"):
            return {"ok": False, "error": "invalid mode (off|lan|relay)"}
        if mode != "off" and not self._state.get("device_token"):
            return {"ok": False, "error": "pair the device first", "status": 400}
        if mode != "off" and not self._check_token(token):
            return {"ok": False, "error": "unauthorized", "status": 401}
        with self._lock:
            self._state["mode"] = mode
            if relay_url:
                self._state["relay_url"] = relay_url.rstrip("/")
            if mode == "lan":
                self._state["bind_host"] = "0.0.0.0"
            elif mode == "off":
                self._state["bind_host"] = "127.0.0.1"
            self._save()
        if mode == "relay" and self._state.get("relay_url"):
            self._start_relay()
        else:
            self._stop_relay()
        return {"ok": True, **self.status()}

    # --------------------------------------------------------------- status
    def status(self) -> Dict[str, Any]:
        with self._lock:
            snap = {
                k: v
                for k, v in self._state.items()
                if k not in {"queue", "device_token"}
            }
            if snap.get("mode") == "relay" and snap.get("relay_url"):
                snap["url"] = f"{str(snap['relay_url']).rstrip('/')}/d/<paired-device>"
            else:
                snap["url"] = self._url()
            snap["lan_ip"] = self._lan_ip() if snap["mode"] == "lan" else None
            snap["queue_len"] = len(self._state["queue"])
            snap["pending_queue_len"] = sum(1 for item in self._state["queue"] if item.get("status") == "pending")
            tok = self._state.get("device_token")
            snap["device_token_masked"] = (tok[:6] + "…") if tok else None
            snap["relay_connected"] = (
                self._relay_thread is not None and self._relay_thread.is_alive()
            )
        return snap

    # -------------------------------------------------------------------- qr
    def qr(self) -> Dict[str, Any]:
        url = self._url()
        token = self._state.get("device_token")
        if token and self._state.get("mode") == "lan":
            from urllib.parse import urlencode

            # Use a URL fragment so the secret never reaches HTTP access logs,
            # proxies, or Referer headers. The React client consumes it locally
            # and sends it only in X-Device-Token thereafter.
            url = f"{url}/#{urlencode({'device_token': token})}"
        result: Dict[str, Any] = {
            "ok": True,
            "url": url,
            "mode": self._state["mode"],
            "qr_available": False,
            "qr_png_base64": None,
            "qr_data_uri": None,
        }
        # QR rendering is an optional convenience.  The secure bootstrap URL
        # remains useful (and copyable) in minimal/frozen installations where
        # qrcode/Pillow are not bundled.
        try:
            import io

            import qrcode
            from qrcode.image.pil import PilImage

            img = qrcode.make(url, image_factory=PilImage, box_size=8, border=2)
            buf = io.BytesIO()
            img.save(buf, format="PNG")
            b64 = base64.b64encode(buf.getvalue()).decode()
            result.update(
                {
                    "qr_available": True,
                    "qr_png_base64": b64,
                    "qr_data_uri": f"data:image/png;base64,{b64}",
                }
            )
        except (ImportError, ModuleNotFoundError):
            pass
        return result

    # ---------------------------------------------------------- push / pull
    def push(
        self,
        task: str,
        token: Optional[str] = None,
        from_device: str = "phone",
    ) -> Dict[str, Any]:
        if not self._check_token(token):
            return {"ok": False, "error": "unauthorized", "status": 401}
        if not task or not task.strip():
            return {"ok": False, "error": "empty task", "status": 400}
        with self._lock:
            item = {
                "id": secrets.token_hex(8),
                "from": from_device,
                "task": task.strip(),
                "created_at": time.time(),
                "status": "pending",
            }
            self._state["queue"].append(item)
            self._save()
            queued = len(self._state["queue"])
        return {"ok": True, "id": item["id"], "queued": queued}

    def pull(self, token: Optional[str] = None, clear: bool = False) -> Dict[str, Any]:
        if not self._check_token(token):
            return {"ok": False, "error": "unauthorized", "status": 401}
        with self._lock:
            items = list(self._state["queue"])
            if clear:
                for it in self._state["queue"]:
                    it["status"] = "fetched"
                self._state["queue"] = []
                self._save()
        return {"ok": True, "items": items, "count": len(items)}

    def claim(self, item_id: str, token: Optional[str] = None) -> Dict[str, Any]:
        """Atomically claim one pending remote task for desktop execution."""
        if not self._check_token(token):
            return {"ok": False, "error": "unauthorized", "status": 401}
        with self._lock:
            item = next((it for it in self._state["queue"] if it.get("id") == item_id), None)
            if item is None:
                return {"ok": False, "error": "task not found", "status": 404}
            if item.get("status") != "pending":
                return {"ok": False, "error": f"task is {item.get('status', 'unavailable')}", "status": 409}
            item["status"] = "running"
            item["started_at"] = time.time()
            self._save()
            return {"ok": True, "item": dict(item)}

    def complete(self, item_id: str, token: Optional[str] = None, *, result: str = "", error: str = "") -> Dict[str, Any]:
        """Persist a completed or failed remote task result."""
        if not self._check_token(token):
            return {"ok": False, "error": "unauthorized", "status": 401}
        with self._lock:
            item = next((it for it in self._state["queue"] if it.get("id") == item_id), None)
            if item is None:
                return {"ok": False, "error": "task not found", "status": 404}
            item["status"] = "failed" if error else "completed"
            item["completed_at"] = time.time()
            if result:
                item["result"] = str(result)[:12000]
            if error:
                item["error"] = str(error)[:2000]
            self._save()
            return {"ok": True, "item": dict(item)}

    # ------------------------------------------------------- relay (cloud)
    def _relay_request(self, method: str, path: str, payload: Any = None) -> (int, Any):
        url = f"{self._state['relay_url'].rstrip('/')}{path}"
        data = json.dumps(payload).encode() if payload is not None else None
        headers = {"Content-Type": "application/json"}
        if self._state.get("device_token"):
            headers["X-Device-Token"] = self._state["device_token"]
        req = urllib.request.Request(url, data=data, headers=headers, method=method)
        try:
            with urllib.request.urlopen(req, timeout=10) as resp:
                raw = resp.read().decode() or "{}"
                try:
                    body = json.loads(raw)
                except json.JSONDecodeError:
                    body = {}
                return resp.status, body
        except urllib.error.HTTPError as exc:
            return exc.code, {"error": str(exc)}
        except Exception as exc:  # network down / relay offline -> graceful
            return 0, {"error": str(exc)}

    def _start_relay(self) -> None:
        self._stop_relay()
        self._relay_stop.clear()
        thread = threading.Thread(target=self._relay_loop, name="relay-client", daemon=True)
        thread.start()
        self._relay_thread = thread

    def _stop_relay(self) -> None:
        self._relay_stop.set()
        self._relay_thread = None

    def _relay_loop(self) -> None:
        token = self._state.get("device_token")
        relay = self._state.get("relay_url")
        if not token or not relay:
            return
        # 1) register the device (best-effort)
        self._relay_request("POST", f"/devices/{token}/register", {"name": "Entelechy"})
        # 2) poll for commands
        while not self._relay_stop.is_set():
            status, body = self._relay_request("GET", f"/devices/{token}/commands")
            if status == 200 and isinstance(body, dict):
                for cmd in body.get("commands", []):
                    self.push(cmd.get("task", ""), token=token, from_device="relay")
                # ack consumed commands
                ack_ids = [c.get("id") for c in body.get("commands", []) if c.get("id")]
                if ack_ids:
                    self._relay_request("POST", f"/devices/{token}/ack", {"ids": ack_ids})
            self._relay_stop.wait(5)


_GATEWAY: Optional[RemoteGateway] = None


def get_remote_gateway() -> RemoteGateway:
    global _GATEWAY
    if _GATEWAY is None:
        _GATEWAY = RemoteGateway()
    return _GATEWAY
