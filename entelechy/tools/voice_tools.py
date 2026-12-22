"""Agent-facing voice / speech-to-text tools (P2-3).

Let the agent transcribe an audio file (e.g. a recording captured by the desktop
client or dropped into the workspace) into text using the local Whisper engine or
the OpenAI cloud fallback. Degrades gracefully with an actionable message.
"""
from __future__ import annotations

import os
from typing import Any

from entelechy.voice.stt import get_stt

_NAG = (
    "语音识别不可用：请先在客户端设置中安装本地 Whisper 引擎，"
    "或配置 OPENAI_API_KEY 启用云端识别。"
)


async def voice_transcribe(path: str, language: str = "") -> dict[str, Any]:
    """Transcribe an audio file (wav/mp3/m4a/ogg/webm) into text.

    Args:
        path: absolute path to the audio file
        language: optional ISO language hint (e.g. 'zh', 'en'); empty = auto-detect
    """
    stt = get_stt()
    if not stt.status().available:
        return {"ok": False, "message": _NAG}
    if not path or not os.path.isfile(path):
        return {"ok": False, "message": f"音频文件不存在：{path}"}
    ext = os.path.splitext(path)[1].lstrip(".").lower() or "wav"
    with open(path, "rb") as f:
        data = f.read()
    if not data:
        return {"ok": False, "message": "音频文件为空。"}
    t = await stt.transcribe(data, fmt=ext, language=language or None)
    if not t.ok:
        return {"ok": False, "message": t.error or "转写失败。"}
    return {
        "ok": True,
        "text": t.text,
        "language": t.language,
        "backend": t.backend,
        "duration": t.duration,
    }
