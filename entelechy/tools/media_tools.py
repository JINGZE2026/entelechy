"""Agent tools for media generation: text-to-video and text-to-3D (P2-4)."""
from __future__ import annotations

import asyncio

from entelechy.models.media_gen import get_media_gen


async def video_generate(
    prompt: str,
    images: list[str] | None = None,
    duration: float = 5.0,
    fps: int = 24,
    style: str = "kenburns",
) -> dict:
    """Generate a short video from a text prompt (and optional reference images).

    Works fully offline: frames are rendered locally and encoded to MP4 via a
    static ffmpeg. With VIDEO_API_KEY/OPENAI_API_KEY set an external video
    service can be wired in. Returns a dict with a ``url`` (/generated/*.mp4).

    Args:
        prompt: 画面描述（中文/英文均可）。
        images: 可选参考图片的本地路径列表，用于做缩放平移/交叉淡入幻灯片。
        duration: 视频时长（秒）。
        fps: 帧率。
        style: 风格，kenburns（默认）/ pan / static。
    """
    gen = get_media_gen()
    res = await gen.generate_video(
        prompt=prompt, images=images, duration=duration, fps=fps, style=style
    )
    if not res["ok"]:
        return {
            "ok": False,
            "kind": "video",
            "message": res.get("message", "视频生成失败"),
        }
    return {
        "ok": True,
        "kind": "video",
        "prompt": prompt,
        "url": res["url"],
        "backend": res.get("backend", ""),
        "message": f"已生成视频（{res.get('backend','')}）：{prompt}",
    }


async def model3d_generate(prompt: str, format: str = "glb") -> dict:
    """Generate a 3D model from a text prompt.

    Offline path emits a real, openable ``.glb`` (a prompt-coloured cube) so the
    pipeline is fully exercisable; a cloud 3D service can be wired in later for
    high-fidelity meshes. Returns a dict with a ``url`` (/generated/*.glb).

    Args:
        prompt: 3D 模型描述。
        format: 输出格式，当前离线仅支持 glb。
    """
    gen = get_media_gen()
    res = await gen.generate_3d(prompt=prompt, fmt=format)
    if not res["ok"]:
        return {
            "ok": False,
            "kind": "model3d",
            "message": res.get("message", "3D 生成失败"),
        }
    return {
        "ok": True,
        "kind": "model3d",
        "prompt": prompt,
        "url": res["url"],
        "backend": res.get("backend", ""),
        "message": f"已生成 3D 模型（{res.get('backend','')}）：{prompt}",
    }
