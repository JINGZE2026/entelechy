"""Browser automation engine backed by an isolated Playwright worker.

Provides a small, async-friendly facade that the API layer and the agent tool
set use to drive a real Chromium instance: navigate, screenshot, click, fill
forms, extract page content, run JS, etc.

The Playwright package lives in a user-managed virtualenv at
``~/.entelechy/browser-venv``.  It is **never** imported into the Entelechy
process: the frozen desktop sidecar may embed a different Python minor version
than the venv, and compiled dependencies such as ``greenlet`` are not
ABI-compatible across versions.  Instead we launch
``entelechy/browser/worker.py`` with the venv's own interpreter and exchange
newline-delimited JSON over stdin/stdout.  This keeps the app bundle lean,
works on arbitrary system Python versions, and makes capability probes honest
(we verify ``greenlet`` + ``playwright.async_api`` import before reporting
ready).
"""
from __future__ import annotations

import asyncio
import json
import logging
import os
import re
import shutil
import subprocess
import sys
import time
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Optional

logger = logging.getLogger("entelechy.browser")

_BROWSER_DIR = os.path.join(os.path.expanduser("~"), ".entelechy", "browser_shots")
# Optional, user-managed Playwright venv. The frozen desktop sidecar does not
# bundle Playwright itself; the user installs it once into this venv and the
# worker process runs with the venv's own interpreter.
_BROWSER_VENV = os.path.join(os.path.expanduser("~"), ".entelechy", "browser-venv")
_PROBE_TTL_SECONDS = 15.0
_RPC_TIMEOUT_SECONDS = 60.0
_PROBE_CODE = "import greenlet, playwright.async_api; print('ok')"


def _playwright_browsers_path() -> str:
    """Default Playwright browsers cache (cross-platform)."""
    home = os.path.expanduser("~")
    if sys.platform == "darwin":
        return os.path.join(home, "Library", "Caches", "ms-playwright")
    if sys.platform == "win32":
        return os.path.join(os.environ.get("LOCALAPPDATA", home), "ms-playwright")
    return os.path.join(home, ".cache", "ms-playwright")


if not os.environ.get("PLAYWRIGHT_BROWSERS_PATH"):
    os.environ["PLAYWRIGHT_BROWSERS_PATH"] = _playwright_browsers_path()


def _venv_python() -> Optional[str]:
    if not os.path.isdir(_BROWSER_VENV):
        return None
    candidates = [
        os.path.join(_BROWSER_VENV, "bin", "python"),
        os.path.join(_BROWSER_VENV, "bin", "python3"),
        os.path.join(_BROWSER_VENV, "Scripts", "python.exe"),
    ]
    for cand in candidates:
        if os.path.isfile(cand):
            return cand
    return None


def _worker_script() -> Optional[str]:
    here = Path(__file__).resolve().with_name("worker.py")
    if here.is_file():
        return str(here)
    base = getattr(sys, "_MEIPASS", None)
    if base:
        bundled = Path(base) / "entelechy" / "browser" / "worker.py"
        if bundled.is_file():
            return str(bundled)
    return None


def _clean_worker_env() -> dict[str, str]:
    """Minimal environment for the Playwright worker process.

    Strips PyInstaller / host-injected variables so the venv interpreter starts
    exactly as it would from a normal shell.
    """
    env = {
        "PATH": os.environ.get("PATH", "/usr/bin:/bin"),
        "HOME": os.path.expanduser("~"),
        "TMPDIR": os.environ.get("TMPDIR", "/tmp"),
        "LANG": os.environ.get("LANG", "en_US.UTF-8"),
        "PYTHONUNBUFFERED": "1",
        "PLAYWRIGHT_BROWSERS_PATH": os.environ.get(
            "PLAYWRIGHT_BROWSERS_PATH", _playwright_browsers_path()
        ),
    }
    for key in ("SSL_CERT_FILE", "HTTPS_PROXY", "HTTP_PROXY", "ALL_PROXY", "NO_PROXY"):
        if os.environ.get(key):
            env[key] = os.environ[key]
    return env


def _ensure_dir() -> str:
    os.makedirs(_BROWSER_DIR, exist_ok=True)
    return _BROWSER_DIR


@dataclass
class PageSnapshot:
    title: str = ""
    url: str = ""
    text: str = ""
    html: str = ""
    links: list[str] = field(default_factory=list)
    screenshot: str = ""  # base64 data URL
    ok: bool = True
    error: str = ""


@dataclass
class BrowserStatus:
    available: bool = False          # Playwright worker environment usable
    browser_installed: bool = False  # chromium binary present
    running: bool = False            # a page is currently open
    message: str = ""


class BrowserEngine:
    """Stateful async facade around a single isolated Playwright worker."""

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._proc: asyncio.subprocess.Process | None = None
        self._req_id = 0
        self._has_page = False
        self._avail_cache: tuple[float, bool] | None = None

    # ---- capability detection ------------------------------------------
    def _probe_playwright(self) -> bool:
        """Verify the venv interpreter can import playwright + greenlet.

        A broken environment (e.g. greenlet compiled for another Python minor
        version) fails this probe instead of reporting a false "ready".
        """
        venv_py = _venv_python()
        if not venv_py or not _worker_script():
            return False
        try:
            completed = subprocess.run(
                [venv_py, "-c", _PROBE_CODE],
                capture_output=True,
                timeout=15,
                env=_clean_worker_env(),
            )
            return completed.returncode == 0 and b"ok" in (completed.stdout or b"")
        except Exception:
            return False

    def is_available(self) -> bool:
        now = time.monotonic()
        if self._avail_cache is not None and now - self._avail_cache[0] < _PROBE_TTL_SECONDS:
            return self._avail_cache[1]
        ok = self._probe_playwright()
        self._avail_cache = (now, ok)
        return ok

    def is_browser_installed(self) -> bool:
        try:
            base = os.environ.get("PLAYWRIGHT_BROWSERS_PATH") or _playwright_browsers_path()
            patterns = (
                "chromium_headless_shell-*/chrome-headless-shell-mac-arm64/chrome-headless-shell",
                "chromium-*/chrome-mac-arm64/**/Google Chrome for Testing",
                "chromium_headless_shell-*/chrome-headless-shell-linux/chrome-headless-shell",
                "chromium-*/chrome-linux/chrome",
                "chromium_headless_shell-*/chrome-headless-shell-win/chrome-headless-shell.exe",
                "chromium-*/chrome-win/chrome.exe",
            )
            for pat in patterns:
                if glob_glob(os.path.join(base, pat)):
                    return True
            return False
        except Exception:
            return False

    def status(self) -> BrowserStatus:
        avail = self.is_available()
        installed = self.is_browser_installed() if avail else False
        if not avail:
            if os.path.isdir(_BROWSER_VENV):
                msg = "浏览器引擎不可用（Playwright 运行环境损坏），请重新点击一键安装修复。"
            else:
                msg = "未安装 Playwright：请点击一键安装浏览器引擎。"
        elif not installed:
            msg = "Playwright 已安装，但缺少 Chromium 内核：请点击一键安装浏览器引擎。"
        elif not self._has_page:
            msg = "浏览器引擎就绪，可打开网页。"
        else:
            msg = "浏览器已打开。"
        return BrowserStatus(
            available=avail,
            browser_installed=installed,
            running=self._has_page and avail,
            message=msg,
        )

    # ---- worker RPC -----------------------------------------------------
    async def _ensure_worker(self) -> None:
        if self._proc is not None and self._proc.returncode is None:
            return
        if not self.is_available():
            raise RuntimeError(self.status().message)
        venv_py = _venv_python()
        script = _worker_script()
        if not venv_py or not script:
            raise RuntimeError("浏览器运行环境缺失，请重新安装浏览器引擎。")
        self._proc = await asyncio.create_subprocess_exec(
            venv_py,
            script,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=None,
            env=_clean_worker_env(),
            limit=32 * 1024 * 1024,
            start_new_session=True,
        )

    async def _rpc(self, cmd: str, *, timeout: float = _RPC_TIMEOUT_SECONDS, **args: Any) -> Any:
        async with self._lock:
            await self._ensure_worker()
            proc = self._proc
            if proc is None or proc.stdin is None or proc.stdout is None:
                raise RuntimeError("浏览器进程未启动")
            self._req_id += 1
            req_id = self._req_id
            line = json.dumps({"id": req_id, "cmd": cmd, "args": args}, ensure_ascii=False)
            try:
                proc.stdin.write((line + "\n").encode("utf-8"))
                await proc.stdin.drain()
            except (BrokenPipeError, ConnectionResetError) as exc:
                await self._kill_worker()
                raise RuntimeError(f"浏览器进程通信失败：{exc}") from exc
            try:
                raw = await asyncio.wait_for(proc.stdout.readline(), timeout=timeout)
            except asyncio.TimeoutError as exc:
                await self._kill_worker()
                raise RuntimeError(f"浏览器操作超时（{int(timeout)}s）：{cmd}") from exc
            if not raw:
                await self._kill_worker()
                raise RuntimeError("浏览器进程已退出")
            try:
                resp = json.loads(raw.decode("utf-8", errors="replace"))
            except json.JSONDecodeError as exc:
                raise RuntimeError(f"浏览器进程返回非法响应：{exc}") from exc
            if not resp.get("ok"):
                raise RuntimeError(str(resp.get("error") or "浏览器操作失败"))
            return resp.get("result")

    async def _kill_worker(self) -> None:
        proc, self._proc = self._proc, None
        self._has_page = False
        if proc is None:
            return
        try:
            if proc.stdin is not None:
                proc.stdin.close()
        except Exception:
            pass
        try:
            if proc.returncode is None:
                proc.terminate()
                try:
                    await asyncio.wait_for(proc.wait(), timeout=3.0)
                except asyncio.TimeoutError:
                    proc.kill()
        except Exception:
            pass

    @staticmethod
    def _snap(data: dict | None, *, default_error: str = "") -> PageSnapshot:
        data = data or {}
        if not data.get("ok", True) and not data.get("error") and default_error:
            return PageSnapshot(ok=False, error=default_error)
        return PageSnapshot(
            title=str(data.get("title") or ""),
            url=str(data.get("url") or ""),
            text=str(data.get("text") or ""),
            html=str(data.get("html") or ""),
            links=list(data.get("links") or []),
            screenshot=str(data.get("screenshot") or ""),
            ok=bool(data.get("ok", True)),
            error=str(data.get("error") or ""),
        )

    # ---- page operations ------------------------------------------------
    async def ensure(self) -> None:
        await self._ensure_worker()

    async def open(self, url: str) -> PageSnapshot:
        try:
            result = await self._rpc("open", url=url)
            self._has_page = True
            return self._snap(result)
        except RuntimeError as exc:
            if "浏览器进程" in str(exc) or "通信" in str(exc) or "已退出" in str(exc):
                raise
            return PageSnapshot(ok=False, error=str(exc))

    async def goto(self, url: str) -> PageSnapshot:
        return await self.open(url)

    async def act(self, action: str, target: str = "", value: str = "") -> PageSnapshot:
        action_l = (action or "").lower()
        if action_l == "save_html":
            return await self.save_html(target or "page")
        try:
            result = await self._rpc("act", action=action_l, target=target, value=value)
            self._has_page = True
            return self._snap(result)
        except RuntimeError as exc:
            return PageSnapshot(ok=False, error=str(exc))

    async def click(self, selector: str) -> PageSnapshot:
        return await self.act("click", selector)

    async def fill(self, selector: str, value: str) -> PageSnapshot:
        return await self.act("fill", selector, value)

    async def scroll(self, direction: str = "down", amount: int = 600) -> PageSnapshot:
        return await self.act("scroll", direction, str(amount))

    async def extract(self) -> PageSnapshot:
        return await self.act("extract")

    async def extract_links(self) -> PageSnapshot:
        return await self.act("extract_links")

    async def extract_images(self) -> PageSnapshot:
        return await self.act("extract_images")

    async def extract_forms(self) -> PageSnapshot:
        return await self.act("extract_forms")

    async def execute_js(self, code: str) -> dict:
        result = await self._rpc("act", action="js", target=code, value="")
        return {"result": (result or {}).get("text", "")}

    async def screenshot(self, full_page: bool = True) -> str:
        result = await self._rpc("screenshot", full_page=full_page)
        return str((result or {}).get("screenshot") or "")

    async def save_screenshot(self, name: str = "shot", full_page: bool = True) -> str:
        """Save a PNG into the generated dir (served at /generated/) and return
        the absolute path. The UI/agent can reference it via /generated/<fname>.
        """
        await self.ensure()
        from entelechy.generated import get_generated_dir

        data_url = await self.screenshot(full_page=full_page)
        raw = data_url.split(",", 1)[1] if "," in data_url else ""
        import base64

        slug = re.sub(r"[^\w一-鿿-]+", "_", name)[:40].strip("_") or "shot"
        ts = time.strftime("%H%M%S")
        path = get_generated_dir() / f"{slug}_{ts}.png"
        path.write_bytes(base64.b64decode(raw))
        return str(path)

    async def save_html(self, name: str = "page") -> PageSnapshot:
        """Save the current page's full HTML to the generated dir; return the URL."""
        snap = await self.extract()
        try:
            result = await self._rpc("html")
            html = str((result or {}).get("html") or "")
            slug = re.sub(r"[^\w一-鿿-]+", "_", name)[:40].strip("_") or "page"
            ts = time.strftime("%Y%m%d-%H%M%S")
            from entelechy.generated import get_generated_dir

            fname = f"{slug}_{ts}.html"
            path = get_generated_dir() / fname
            path.write_text(html, encoding="utf-8")
            snap.text = f"已保存 HTML：{fname}（{len(html)} 字符）"
        except Exception as exc:
            snap.text = f"保存失败：{exc}"
        return snap

    # ---- tabs -----------------------------------------------------------
    async def tabs(self) -> list[dict]:
        if not self.is_available():
            return []
        if self._proc is None and not self._has_page:
            return []
        result = await self._rpc("tabs")
        return list(result or [])

    async def new_tab(self, url: str = "about:blank") -> dict:
        result = await self._rpc("new_tab", url=url)
        self._has_page = True
        return dict(result or {})

    async def close_tab(self, tab_id: str) -> dict:
        result = await self._rpc("close_tab", tab_id=tab_id)
        tabs = list((result or {}).get("tabs") or [])
        if not tabs:
            self._has_page = False
        return {"ok": True, "tabs": tabs}

    async def switch_tab(self, tab_id: str) -> dict:
        result = await self._rpc("switch_tab", tab_id=tab_id)
        return {"ok": True, "tabs": list((result or {}).get("tabs") or [])}

    async def close(self) -> None:
        proc = self._proc
        if proc is not None and proc.returncode is None:
            try:
                await self._rpc("close", timeout=10.0)
            except Exception:
                pass
        await self._kill_worker()

    # ---- best-effort install of Playwright + chromium --------------------
    @staticmethod
    def _candidate_pythons() -> list[str]:
        candidates: list[str] = []
        env_py = os.environ.get("ENTELECHY_BROWSER_PYTHON", "").strip()
        if env_py:
            candidates.append(env_py)
        if not getattr(sys, "frozen", False):
            candidates.append(sys.executable)
        home = os.path.expanduser("~")
        candidates += [
            "/opt/homebrew/bin/python3",
            "/usr/local/bin/python3",
            os.path.join(home, "anaconda3", "bin", "python3"),
            os.path.join(home, "miniconda3", "bin", "python3"),
            "/opt/anaconda3/bin/python3",
            "/Library/Frameworks/Python.framework/Versions/Current/bin/python3",
        ]
        for name in ("python3", "python3.13", "python3.12", "python3.11", "python3.10", "python3.9", "python"):
            found = shutil.which(name)
            if found:
                candidates.append(found)
        candidates.append("/usr/bin/python3")

        valid: list[tuple[int, int, str]] = []
        seen: set[str] = set()
        for cand in candidates:
            if not cand or cand in seen or not os.path.isfile(cand):
                continue
            seen.add(cand)
            try:
                completed = subprocess.run(
                    [cand, "-c", "import sys;print(sys.version_info[0]*100+sys.version_info[1])"],
                    capture_output=True,
                    timeout=5,
                    env=_clean_worker_env(),
                )
                if completed.returncode != 0:
                    continue
                ver = int((completed.stdout or b"").decode().strip().splitlines()[-1])
                if ver < 309:
                    continue
                valid.append((ver, 1 if cand == env_py else 0, cand))
            except Exception:
                continue
        # Highest Python version first; explicit env override wins.
        valid.sort(key=lambda item: (item[1], item[0]), reverse=True)
        return [cand for _, _, cand in valid]

    async def install_browser(self) -> dict:
        """Provision Playwright + Chromium into the managed worker venv.

        The worker runs with the venv's own interpreter, so any working system
        Python >=3.9 can bootstrap it even when the frozen sidecar embeds a
        different Python version.  A broken/stale venv (e.g. greenlet built for
        another Python minor version) is detected by the probe and rebuilt.
        """
        venv_py = _venv_python()
        needs_env = not (venv_py and self._probe_playwright())
        if needs_env:
            candidates = self._candidate_pythons()
            if not candidates:
                return {"ok": False, "message": "未找到可用的 python3（需要 Python 3.9+），无法自动安装。"}
            last_error = ""
            created = False
            for base_py in candidates:
                if os.path.isdir(_BROWSER_VENV):
                    shutil.rmtree(_BROWSER_VENV, ignore_errors=True)
                try:
                    await _run([base_py, "-m", "venv", _BROWSER_VENV], "创建虚拟环境", timeout=180)
                except Exception as exc:
                    last_error = str(exc)
                    continue
                cand_py = _venv_python()
                if not cand_py:
                    last_error = "虚拟环境创建后未找到 python 解释器"
                    continue
                try:
                    await _run(
                        [cand_py, "-m", "pip", "install", "-q", "--upgrade",
                         "-i", "https://mirrors.aliyun.com/pypi/simple/",
                         "playwright"],
                        "安装 Playwright", timeout=600,
                    )
                except Exception as exc:
                    last_error = str(exc)
                    continue
                venv_py = cand_py
                created = True
                break
            if not created or not venv_py:
                return {"ok": False, "message": f"安装 Playwright 失败：{last_error or '未知错误'}"}
            self._avail_cache = None
            if not self._probe_playwright():
                return {"ok": False, "message": "Playwright 安装后仍无法在独立环境中导入（greenlet/playwright 校验失败）。"}

        venv_py = _venv_python()
        if not venv_py:
            return {"ok": False, "message": "未找到虚拟环境解释器，请重试。"}
        env = _clean_worker_env()
        env.setdefault("PLAYWRIGHT_DOWNLOAD_HOST", "https://cdn.npmmirror.com/binaries/playwright")
        try:
            await _run([venv_py, "-m", "playwright", "install", "chromium"],
                       "下载 Chromium 内核", timeout=900, env=env)
        except Exception as exc:
            try:
                await _run([venv_py, "-m", "playwright", "install", "chromium"],
                           "下载 Chromium 内核(官方源)", timeout=900, env=_clean_worker_env())
            except Exception as exc2:
                return {"ok": False, "message": f"下载 Chromium 失败：{exc2}"}

        self._avail_cache = None
        if self.is_browser_installed() and self.is_available():
            return {"ok": True, "message": "Playwright 与 Chromium 内核安装完成，可打开网页了。"}
        return {"ok": False, "message": "Chromium 二进制未就位，请重试或手动运行 `playwright install chromium`。"}


def glob_glob(pattern: str) -> list[str]:
    import glob

    return glob.glob(pattern, recursive=True)


async def _run(cmd: list[str], label: str, timeout: float = 900,
               env: dict | None = None) -> str:
    """Run a subprocess, returning combined output; raises on non-zero exit."""
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
        env=env,
        start_new_session=True,
    )
    try:
        stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=timeout)
    except asyncio.TimeoutError:
        try:
            if hasattr(os, "killpg"):
                os.killpg(proc.pid, 9)
            else:
                proc.kill()
        except Exception:
            proc.kill()
        try:
            await asyncio.wait_for(proc.wait(), timeout=3.0)
        except Exception:
            pass
        raise RuntimeError(f"{label} 超时（{int(timeout)}s）")
    out = (stdout or b"").decode("utf-8", "replace")
    if proc.returncode != 0:
        raise RuntimeError(f"{label} 失败 (exit={proc.returncode}): {out[-1500:]}")
    return out


def sys_executable() -> str:
    import sys

    return sys.executable


_engine: Optional[BrowserEngine] = None


def get_engine() -> BrowserEngine:
    global _engine
    if _engine is None:
        _engine = BrowserEngine()
    return _engine
