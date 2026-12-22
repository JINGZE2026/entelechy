"""Speech-to-text engine for Entelechy voice input (P2-3).

Two backends, auto-selected with graceful degradation:

1. **Local Whisper (privacy + offline)**: a user-managed virtualenv at
   ``~/.entelechy/voice-venv`` (mirroring the browser-automation pattern). The
   frozen desktop sidecar imports it via ``sys.path`` injection, so the app
   bundle stays lean while still gaining on-device transcription. We prefer
   ``faster_whisper`` (prebuilt wheels, no heavy torch) and fall back to
   ``openai-whisper``. A one-click ``install()`` bootstraps the venv.
2. **Cloud fallback**: OpenAI Whisper API when ``OPENAI_API_KEY`` is present.

When neither is available, :meth:`status` returns an actionable message so the
UI can guide the user to enable voice input.
"""

from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import tempfile
import time
from dataclasses import dataclass, field
from typing import Optional

logger = __import__("logging").getLogger("entelechy.voice")

# User-managed venv for the local STT engine (kept out of the frozen bundle).
_VOICE_VENV = os.path.join(os.path.expanduser("~"), ".entelechy", "voice-venv")

# Pre-downloaded faster-whisper model. faster_whisper normally pulls from the
# HuggingFace Hub on first use, which fails offline / behind the GFW
# ("Connection refused"). We download it once (via hf-mirror) into this fixed
# path so transcription works with zero network dependency.
_LOCAL_MODEL_DIR = os.path.join(
    os.path.expanduser("~"), ".entelechy", "voice_cache", "models", "faster-whisper-base"
)


def _venv_site() -> Optional[str]:
    if not os.path.isdir(_VOICE_VENV):
        return None
    base = os.path.join(_VOICE_VENV, "lib")
    if not os.path.isdir(base):
        return None
    for name in sorted(os.listdir(base)):
        sp = os.path.join(base, name, "site-packages")
        if os.path.isdir(sp):
            return sp
    return None


def _ensure_venv_path() -> None:
    sp = _venv_site()
    if sp and sp not in sys.path:
        sys.path.insert(0, sp)


def _has_local_pkg() -> Optional[str]:
    """Return the importable local STT package name, or None."""
    _ensure_venv_path()
    for pkg in ("faster_whisper", "whisper"):
        try:
            __import__(pkg)
            return pkg
        except Exception:
            continue
    return None


def _cloud_available() -> bool:
    return bool(os.environ.get("OPENAI_API_KEY"))


def _ensure_dir() -> str:
    d = os.path.join(os.path.expanduser("~"), ".entelechy", "voice_cache")
    os.makedirs(d, exist_ok=True)
    return d


@dataclass
class VoiceStatus:
    available: bool = False
    backend: str = ""          # "local:faster_whisper" | "local:whisper" | "cloud:openai" | ""
    message: str = ""


@dataclass
class Transcript:
    text: str = ""
    language: str = ""
    backend: str = ""
    duration: float = 0.0
    ok: bool = True
    error: str = ""


class VoiceSTT:
    """Stateful speech-to-text engine with local + cloud backends."""

    def __init__(self) -> None:
        self._model = None
        self._model_pkg: Optional[str] = None
        self._lock = asyncio.Lock()

    # ---- capability detection ------------------------------------------
    def status(self) -> VoiceStatus:
        pkg = _has_local_pkg()
        if pkg:
            return VoiceStatus(
                available=True,
                backend=f"local:{pkg}",
                message=f"本地语音识别已就绪（{pkg}）。",
            )
        if _cloud_available():
            return VoiceStatus(
                available=True,
                backend="cloud:openai",
                message="云端语音识别已就绪（OpenAI Whisper API）。",
            )
        return VoiceStatus(
            available=False,
            backend="",
            message=(
                "未启用语音识别：可在设置中一键安装本地 Whisper 引擎，"
                "或配置 OPENAI_API_KEY 使用云端识别。"
            ),
        )

    # ---- local model loading ------------------------------------------
    def _resolve_model_path(self, pkg: str) -> str:
        """Return the local model path if pre-downloaded, else the hub name.

        For faster_whisper we prefer the fixed local directory (no network);
        if missing, fall back to the hub name and let huggingface_hub try to
        fetch it (HF_ENDPOINT=https://hf-mirror.com works behind the GFW).
        """
        if pkg == "faster_whisper" and os.path.isdir(_LOCAL_MODEL_DIR):
            if os.path.exists(os.path.join(_LOCAL_MODEL_DIR, "model.bin")):
                return _LOCAL_MODEL_DIR
        return "base" if pkg == "faster_whisper" else "base"

    def _load_local(self, pkg: str):
        if self._model is not None and self._model_pkg == pkg:
            return self._model
        if pkg == "faster_whisper":
            from faster_whisper import WhisperModel

            model_path = self._resolve_model_path("faster_whisper")
            self._model = WhisperModel(model_path, device="cpu", compute_type="int8")
        else:  # openai-whisper
            import whisper

            self._model = whisper.load_model("base")
        self._model_pkg = pkg
        return self._model

    # ---- transcription -------------------------------------------------
    async def transcribe(
        self, audio_bytes: bytes, fmt: str = "wav", language: Optional[str] = None
    ) -> Transcript:
        st = self.status()
        if not st.available:
            return Transcript(ok=False, error=st.message)

        ext = ("wav" if fmt in ("wav", "pcm", "wave") else fmt) or "wav"
        fd, path = tempfile.mkstemp(suffix=f".{ext}", dir=_ensure_dir())
        try:
            with os.fdopen(fd, "wb") as f:
                f.write(audio_bytes)

            t0 = time.time()
            if st.backend.startswith("local:"):
                pkg = st.backend.split(":", 1)[1]
                text, lang = await self._transcribe_local(pkg, path, language)
            else:
                text, lang = await self._transcribe_cloud(path, language)
            dur = round(time.time() - t0, 2)
            return Transcript(
                text=text.strip(),
                language=lang or "",
                backend=st.backend,
                duration=dur,
            )
        except Exception as e:  # surface a clean error rather than crashing
            logger.warning("transcribe failed: %s", e)
            return Transcript(ok=False, error=str(e), backend=st.backend)
        finally:
            try:
                os.remove(path)
            except Exception:
                pass

    async def _transcribe_local(self, pkg: str, path: str, language):
        # Run CPU-bound model off the event loop.
        loop = asyncio.get_event_loop()

        def _run():
            model = self._load_local(pkg)
            if pkg == "faster_whisper":
                segs, info = model.transcribe(path, language=language or None)
                text = "".join(s.text for s in segs)
                return text, getattr(info, "language", language or "")
            import whisper

            res = model.transcribe(path, language=language)
            return res.get("text", ""), res.get("language", language or "")

        return await loop.run_in_executor(None, _run)

    async def _transcribe_cloud(self, path: str, language):
        api_key = os.environ["OPENAI_API_KEY"]
        url = "https://api.openai.com/v1/audio/transcriptions"
        import requests  # lazy

        with open(path, "rb") as f:
            files = {"file": ("audio.wav", f, "audio/wav")}
            data = {"model": "whisper-1"}
            if language:
                data["language"] = language
            resp = requests.post(
                url, headers={"Authorization": f"Bearer {api_key}"}, files=files, data=data
            )
        if resp.status_code != 200:
            raise RuntimeError(f"OpenAI STT 失败 (HTTP {resp.status_code}): {resp.text[:300]}")
        body = resp.json()
        return body.get("text", ""), body.get("language", language or "")

    # ---- install local engine -----------------------------------------
    async def install(self) -> dict:
        """Bootstrap a venv at ~/.entelechy/voice-venv and install faster-whisper."""
        if _has_local_pkg():
            return {"ok": True, "message": "本地语音引擎已安装。"}
        py = shutil.which("python3") or shutil.which("python") or sys.executable
        if not py:
            return {"ok": False, "message": "未找到可用的 python3，无法自动安装。"}
        try:
            await _run([py, "-m", "venv", _VOICE_VENV], "创建虚拟环境")
        except Exception as e:
            return {"ok": False, "message": f"创建虚拟环境失败：{e}"}
        venv_py = os.path.join(_VOICE_VENV, "bin", "python")
        if not os.path.exists(venv_py):
            venv_py = os.path.join(_VOICE_VENV, "Scripts", "python.exe")
        try:
            # faster-whisper avoids the multi-hundred-MB torch dependency.
            await _run(
                [venv_py, "-m", "pip", "install", "-q", "faster-whisper"],
                "安装 faster-whisper",
            )
        except Exception as e:
            # Fallback to the canonical openai-whisper (heavier, pulls torch).
            try:
                await _run(
                    [venv_py, "-m", "pip", "install", "-q", "openai-whisper"],
                    "安装 openai-whisper",
                )
            except Exception as e2:
                return {
                    "ok": False,
                    "message": f"安装语音引擎失败：{e2}",
                }
        _ensure_venv_path()
        if not _has_local_pkg():
            return {"ok": False, "message": "安装后仍未可导入，请检查环境。"}
        return {"ok": True, "message": "本地语音引擎安装完成（faster-whisper）。"}


async def _run(cmd: list[str], label: str) -> str:
    proc = await asyncio.create_subprocess_exec(
        *cmd,
        stdout=asyncio.subprocess.PIPE,
        stderr=asyncio.subprocess.STDOUT,
    )
    stdout, _ = await asyncio.wait_for(proc.communicate(), timeout=900)
    out = (stdout or b"").decode("utf-8", "replace")
    if proc.returncode != 0:
        raise RuntimeError(f"{label} 失败 (exit={proc.returncode}): {out[-1500:]}")
    return out


_stt: Optional[VoiceSTT] = None


def get_stt() -> VoiceSTT:
    global _stt
    if _stt is None:
        _stt = VoiceSTT()
    return _stt
