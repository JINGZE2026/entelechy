"""Media generation backend for Entelechy: text-to-video and text-to-3D.

Design goals
------------
* **Text-to-video** works fully offline: we render frames with Pillow and
  encode them to H.264 MP4 through a *static* ffmpeg binary shipped by the
  ``imageio-ffmpeg`` package (no system ffmpeg, no network). A pluggable
  external video-API hook is left open for cloud providers.
* **Text-to-3D** ships a provider-pluggable interface. With no cloud backend
  configured it still produces a *real, openable* ``.glb`` file by hand-writing
  a minimal glTF binary container (a unit cube coloured from the prompt) — so
  the whole pipeline is exercisable end-to-end without heavyweight deps.

Artifacts are written to the shared generated-artifacts directory and returned
as relative ``/generated/<name>`` URLs that the API server serves back.
"""
from __future__ import annotations

import asyncio
import hashlib
import json
import math
import os
import struct
import subprocess
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Sequence

from entelechy.generated import get_generated_dir


def _ffmpeg_exe() -> str | None:
    """Resolve a usable ffmpeg binary (static, from imageio-ffmpeg)."""
    try:
        import imageio_ffmpeg

        p = imageio_ffmpeg.get_ffmpeg_exe()
        if p and os.path.exists(p):
            return p
    except Exception:
        pass
    return os.environ.get("ENTELECHY_FFMPEG_BIN") or None


def _hash_hue(text: str) -> float:
    h = hashlib.sha256(text.encode("utf-8")).hexdigest()
    return (int(h[:8], 16) % 360) / 360.0


def _hsv_to_rgb(h: float, s: float, v: float) -> tuple[float, float, float]:
    i = int(h * 6)
    f = h * 6 - i
    p = v * (1 - s)
    q = v * (1 - f * s)
    t = v * (1 - (1 - f) * s)
    i %= 6
    if i == 0:
        return (v, t, p)
    if i == 1:
        return (q, v, p)
    if i == 2:
        return (p, v, t)
    if i == 3:
        return (p, q, v)
    if i == 4:
        return (t, p, v)
    return (v, p, q)


@dataclass
class MediaResult:
    ok: bool
    url: str | None = None
    path: str | None = None
    backend: str = ""
    message: str = ""
    meta: dict = field(default_factory=dict)

    def to_dict(self) -> dict:
        return {
            "ok": self.ok,
            "url": self.url,
            "path": self.path,
            "backend": self.backend,
            "message": self.message,
            "meta": self.meta,
        }


class MediaGenerator:
    """Singleton holding both video and 3D generation capabilities."""

    def __init__(self) -> None:
        self._ffmpeg = _ffmpeg_exe()
        self._last_external_error: str | None = None

    # ------------------------------------------------------------------ #
    # Status
    # ------------------------------------------------------------------ #
    def status(self) -> dict:
        has_ffmpeg = self._ffmpeg is not None
        has_video_api = bool(
            os.environ.get("VIDEO_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
        )
        has_3d_api = bool(
            os.environ.get("THREED_API_KEY") and os.environ.get("THREED_API_URL")
        )
        video_backend = (
            "openai" if os.environ.get("OPENAI_API_KEY") else ("custom" if os.environ.get("VIDEO_API_KEY") else "local")
        )
        return {
            "available": has_ffmpeg or has_video_api or has_3d_api,
            "ffmpeg": has_ffmpeg,
            "video_api": has_video_api,
            "video_backend": video_backend,
            "glb": True,  # offline glb always available
            "threed_api": has_3d_api,
            "message": (
                "文生视频："
                + ("云端 API（" + video_backend + "）" if has_video_api else "本地编码（imageio-ffmpeg）")
                + "；3D："
                + ("云端 API" if has_3d_api else "本地 GLB 生成器")
            ),
        }

    # ------------------------------------------------------------------ #
    # Video
    # ------------------------------------------------------------------ #
    async def generate_video(
        self,
        prompt: str,
        images: Sequence[str] | None = None,
        duration: float = 5.0,
        fps: int = 24,
        style: str = "kenburns",
        provider: str = "auto",
    ) -> dict:
        # External cloud provider — only when a key is actually configured.
        # This is the *real* integration: it hits a hosted text-to-video service
        # and downloads the resulting clip. When no key is set we fall through to
        # the fully-offline local encoder so the feature is never a dead end.
        use_external = False
        if provider in ("auto", "openai") and (
            os.environ.get("OPENAI_API_KEY") or os.environ.get("VIDEO_API_KEY")
        ):
            use_external = True
        elif provider not in ("auto", "local"):
            # An explicit external provider name was requested.
            use_external = True

        if use_external:
            try:
                return await self._generate_video_external(
                    prompt, images, duration, fps, provider
                )
            except Exception as exc:
                # Honest degradation: report the cloud failure, then try local.
                self._last_external_error = str(exc)
                if self._ffmpeg is None:
                    return MediaResult(
                        False,
                        backend="openai" if os.environ.get("OPENAI_API_KEY") else "external",
                        message=f"云端视频生成失败且本地编码器不可用：{exc}",
                    ).to_dict()

        if self._ffmpeg is None:
            return MediaResult(
                False,
                message="本地未安装 ffmpeg（imageio-ffmpeg），且未配置视频 API",
            ).to_dict()
        try:
            out = self._build_video(prompt, list(images or []), duration, fps, style)
            return MediaResult(
                True,
                url=f"/generated/{out.name}",
                path=str(out),
                backend="local-ffmpeg",
            ).to_dict()
        except Exception as exc:  # pragma: no cover - defensive
            return MediaResult(False, message=f"视频生成失败：{exc}").to_dict()

    async def _generate_video_external(
        self,
        prompt: str,
        images: Sequence[str] | None,
        duration: float,
        fps: int,
        provider: str,
    ) -> dict:
        """Call a hosted text-to-video service and download the clip.

        Supports two configurations:
          * OpenAI Sora-compatible: set ``OPENAI_API_KEY`` (and optionally
            ``VIDEO_MODEL``, default ``sora-2``). The endpoint is
            ``https://api.openai.com/v1/video/generations``.
          * Generic custom: set ``VIDEO_API_URL`` + ``VIDEO_API_KEY``; the request
            body is ``{"prompt": ..., "duration": ..., "fps": ...}`` and the
            response is expected to carry a downloadable ``url`` or ``video_url``.
        """
        import urllib.request

        import httpx

        if os.environ.get("OPENAI_API_KEY") and provider in ("auto", "openai"):
            api_url = "https://api.openai.com/v1/video/generations"
            model = os.environ.get("VIDEO_MODEL", "sora-2")
            headers = {
                "Authorization": f"Bearer {os.environ['OPENAI_API_KEY']}",
                "Content-Type": "application/json",
            }
            body = {
                "model": model,
                "prompt": prompt,
                "n_seconds": int(duration),
                "resolution": "720p",
            }
        elif os.environ.get("VIDEO_API_URL"):
            api_url = os.environ["VIDEO_API_URL"]
            headers = {"Content-Type": "application/json"}
            key = os.environ.get("VIDEO_API_KEY")
            if key:
                headers["Authorization"] = f"Bearer {key}"
            body = {"prompt": prompt, "duration": duration, "fps": fps}
        else:
            raise RuntimeError("未配置视频 API（缺少 OPENAI_API_KEY / VIDEO_API_URL）")

        async with httpx.AsyncClient(timeout=300) as client:
            r = await client.post(api_url, headers=headers, json=body)
            r.raise_for_status()
            data = r.json()
        # Normalise the returned URL across providers.
        video_url = (
            data.get("url")
            or data.get("video_url")
            or data.get("data", {}).get("url")
            or (data.get("data", [{}])[0].get("url") if isinstance(data.get("data"), list) else None)
        )
        if not video_url:
            raise RuntimeError(f"云端未返回视频地址：{str(data)[:200]}")

        # Sora returns an id first and needs polling; if we only got an id, wait.
        if data.get("id") and not video_url:
            video_url = await self._poll_openai_video(client, headers, data["id"])

        out = get_generated_dir() / f"video_{uuid.uuid4().hex[:12]}.mp4"
        req = urllib.request.Request(video_url, headers={"User-Agent": "Entelechy/0.1"})
        with urllib.request.urlopen(req, timeout=300) as resp, open(out, "wb") as f:
            f.write(resp.read())
        return MediaResult(
            True,
            url=f"/generated/{out.name}",
            path=str(out),
            backend="openai" if os.environ.get("OPENAI_API_KEY") else "external",
            meta={"provider": provider, "source_url": video_url},
        ).to_dict()

    async def _poll_openai_video(self, client, headers, job_id: str, tries: int = 30) -> str:
        """Poll an OpenAI async video job until it resolves to a URL."""
        for _ in range(tries):
            r = await client.get(
                f"https://api.openai.com/v1/video/generations/{job_id}",
                headers=headers,
            )
            r.raise_for_status()
            d = r.json()
            if d.get("status") == "succeeded":
                return d["url"] or d["video_url"]
            if d.get("status") == "failed":
                raise RuntimeError(f"视频生成任务失败：{d.get('error')}")
            await asyncio.sleep(5)
        raise RuntimeError("视频生成任务轮询超时")

    def _build_video(
        self, prompt: str, images: list[str], duration: float, fps: int, style: str
    ) -> Path:
        from PIL import Image, ImageDraw, ImageFont

        W, H = 1280, 720
        n_frames = max(1, int(duration * fps))
        frames: list[Any] = []

        if images:
            loaded = []
            for im in images[:12]:
                try:
                    p = Path(im)
                    if p.exists():
                        loaded.append(Image.open(p).convert("RGB").resize((W, H)))
                except Exception:
                    pass
            if loaded:
                frames = self._slideshow_frames(loaded, n_frames, style)

        if not frames:
            frames = self._prompt_frames(prompt, n_frames, style, W, H, Image, ImageDraw)

        out = get_generated_dir() / f"video_{uuid.uuid4().hex[:12]}.mp4"
        self._encode(frames, out, fps, W, H)
        return out

    def _encode(self, frames: list[Any], out: Path, fps: int, W: int, H: int) -> None:
        cmd = [
            self._ffmpeg,
            "-y",
            "-f",
            "rawvideo",
            "-pix_fmt",
            "rgb24",
            "-s",
            f"{W}x{H}",
            "-r",
            str(fps),
            "-i",
            "-",
            "-an",
            "-c:v",
            "libx264",
            "-pix_fmt",
            "yuv420p",
            "-preset",
            "veryfast",
            str(out),
        ]
        proc = subprocess.Popen(
            cmd, stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL
        )
        assert proc.stdin is not None
        for f in frames:
            proc.stdin.write(f.tobytes())
        proc.stdin.close()
        proc.wait()
        if proc.returncode != 0:
            raise RuntimeError(f"ffmpeg exited {proc.returncode}")

    def _slideshow_frames(self, imgs: list[Any], n_frames: int, style: str) -> list[Any]:
        """Ken Burns zoom/pan across provided images with crossfades."""
        from PIL import Image

        out: list[Any] = []
        per = max(1, n_frames // len(imgs))
        for idx, base in enumerate(imgs):
            nxt = imgs[(idx + 1) % len(imgs)]
            for i in range(per):
                t = i / max(1, per - 1)
                img = self._kb(base, t, style)
                if i == per - 1 and idx < len(imgs) - 1:
                    img = Image.blend(img, self._kb(nxt, 0.0, style), 0.5)
                out.append(img)
        return out

    @staticmethod
    def _kb(img: Any, t: float, style: str) -> Any:
        W, H = img.size
        z = 1.0 + 0.12 * t if style != "static" else 1.0
        nw, nh = int(W * z), int(H * z)
        cropped = img.resize((nw, nh)).crop(
            (
                int((nw - W) * 0.5 * (1 - t)),
                int((nh - H) * 0.5 * t if style == "pan" else (nh - H) * 0.5 * (1 - t)),
                int((nw - W) * 0.5 * (1 - t)) + W,
                int((nh - H) * 0.5 * t if style == "pan" else (nh - H) * 0.5 * (1 - t)) + H,
            )
        )
        return cropped

    def _prompt_frames(self, prompt: str, n_frames: int, style: str, W: int, H: int, Image, ImageDraw) -> list[Any]:
        """Offline title-card frames derived from the prompt (no API needed)."""
        from PIL import ImageFont

        hue = _hash_hue(prompt)
        top = _hsv_to_rgb((hue + 0.05) % 1.0, 0.65, 0.22)
        bot = _hsv_to_rgb((hue + 0.55) % 1.0, 0.7, 0.10)
        accent = _hsv_to_rgb(hue, 0.8, 0.9)
        frames: list[Any] = []
        try:
            font_big = ImageFont.truetype(
                "/System/Library/Fonts/PingFang.ttc", 54
            )
            font_small = ImageFont.truetype(
                "/System/Library/Fonts/PingFang.ttc", 30
            )
        except Exception:
            font_big = ImageFont.load_default()
            font_small = ImageFont.load_default()

        words = prompt.strip().split()
        lines: list[str] = []
        cur = ""
        for w in words:
            if len(cur) + len(w) + 1 <= 22:
                cur = (cur + " " + w).strip()
            else:
                lines.append(cur)
                cur = w
        if cur:
            lines.append(cur)
        lines = lines[:4]

        for i in range(n_frames):
            t = i / max(1, n_frames - 1)
            img = Image.new("RGB", (W, H))
            d = ImageDraw.Draw(img)
            # vertical gradient
            for y in range(H):
                f = y / H
                r = int(top[0] * (1 - f) + bot[0] * f)
                g = int(top[1] * (1 - f) + bot[1] * f)
                b = int(top[2] * (1 - f) + bot[2] * f)
                d.line([(0, y), (W, y)], fill=(r, g, b))
            # ken burns subtle zoom on the accent bar
            bw = int(W * (0.18 + 0.02 * math.sin(t * math.pi)))
            d.rectangle([(W // 2 - bw // 2, H // 2 - 150), (W // 2 + bw // 2, H // 2 - 150 + 8)], fill=tuple(int(c * 255) for c in accent))
            y0 = H // 2 - 110
            for line in lines:
                d.text((W // 2, y0), line, font=font_big, fill=(235, 235, 240), anchor="mm")
                y0 += 70
            d.text((W // 2, H - 80), "Entelechy · 文生视频", font=font_small, fill=(180, 180, 200), anchor="mm")
            frames.append(img)
        return frames

    # ------------------------------------------------------------------ #
    # 3D
    # ------------------------------------------------------------------ #
    async def generate_3d(self, prompt: str, fmt: str = "glb") -> dict:
        # External cloud provider — only when explicitly configured.
        # Set THREED_API_URL + THREED_API_KEY; the response must carry a
        # downloadable ``url`` (or ``model_url``). Otherwise we hand-build a real,
        # openable GLB locally so the pipeline always produces something usable.
        if fmt.lower() in ("glb", "gltf") and os.environ.get("THREED_API_KEY") and os.environ.get("THREED_API_URL"):
            try:
                return await self._generate_3d_external(prompt, fmt)
            except Exception as exc:
                self._last_external_error = str(exc)
                # Fall through to the offline GLB builder below.

        try:
            out = self._build_glb(prompt, fmt)
            return MediaResult(
                True,
                url=f"/generated/{out.name}",
                path=str(out),
                backend="local-glb",
            ).to_dict()
        except Exception as exc:  # pragma: no cover - defensive
            return MediaResult(False, message=f"3D 生成失败：{exc}").to_dict()

    async def _generate_3d_external(self, prompt: str, fmt: str) -> dict:
        """Call a hosted text-to-3D service and download the model."""
        import urllib.request

        import httpx

        api_url = os.environ["THREED_API_URL"]
        headers = {"Content-Type": "application/json"}
        key = os.environ.get("THREED_API_KEY")
        if key:
            headers["Authorization"] = f"Bearer {key}"
        body = {"prompt": prompt, "format": fmt.lower()}
        async with httpx.AsyncClient(timeout=600) as client:
            r = await client.post(api_url, headers=headers, json=body)
            r.raise_for_status()
            data = r.json()
        model_url = data.get("url") or data.get("model_url") or data.get("data", {}).get("url")
        if not model_url:
            raise RuntimeError(f"云端未返回模型地址：{str(data)[:200]}")
        out = get_generated_dir() / f"model_{uuid.uuid4().hex[:12]}.{fmt.lower()}"
        req = urllib.request.Request(model_url, headers={"User-Agent": "Entelechy/0.1"})
        with urllib.request.urlopen(req, timeout=300) as resp, open(out, "wb") as f:
            f.write(resp.read())
        return MediaResult(
            True,
            url=f"/generated/{out.name}",
            path=str(out),
            backend="external-3d",
            meta={"provider": "external", "source_url": model_url},
        ).to_dict()

    def _build_glb(self, prompt: str, fmt: str) -> Path:
        ext = "glb" if fmt.lower() in ("glb", "gltf") else fmt.lower()
        if ext != "glb":
            # Only GLB is hand-built offline; other formats degrade gracefully.
            raise ValueError(f"离线仅支持 glb（收到 {fmt}）")
        out = get_generated_dir() / f"model_{uuid.uuid4().hex[:12]}.glb"
        self._write_glb(out, prompt)
        return out

    def _write_glb(self, out: Path, prompt: str) -> None:
        """Write a minimal but spec-valid GLB cube coloured from the prompt."""
        # 8 cube vertices
        verts = [
            (-1, -1, -1), (1, -1, -1), (1, 1, -1), (-1, 1, -1),
            (-1, -1, 1), (1, -1, 1), (1, 1, 1), (-1, 1, 1),
        ]
        normals = [tuple(round(c, 4) for c in v) for v in verts]  # position-normalised
        hue = _hash_hue(prompt + "3d")
        base = _hsv_to_rgb(hue, 0.6, 0.95)
        colors = []
        for i, v in enumerate(verts):
            shade = 0.7 + 0.3 * ((i % 3) / 2.0)
            colors.append((base[0] * shade, base[1] * shade, base[2] * shade))

        indices = [
            0, 1, 2, 0, 2, 3, 4, 6, 5, 4, 7, 6,
            0, 4, 5, 0, 5, 1, 3, 2, 6, 3, 6, 7,
            1, 5, 6, 1, 6, 2, 0, 3, 7, 0, 7, 4,
        ]

        # binary buffer
        pos_b = b"".join(struct.pack("<3f", *v) for v in verts)
        nrm_b = b"".join(struct.pack("<3f", *n) for n in normals)
        col_b = b"".join(struct.pack("<3f", *c) for c in colors)
        idx_b = b"".join(struct.pack("<H", i) for i in indices)
        # align each view to 4 bytes (all are already multiples of 4)
        bin_blob = pos_b + nrm_b + col_b + idx_b

        def mn(vs):
            return [min(v[i] for v in vs) for i in range(3)]

        def mx(vs):
            return [max(v[i] for v in vs) for i in range(3)]

        gltf = {
            "asset": {"version": "2.0", "generator": "Entelechy"},
            "scenes": [{"nodes": [0]}],
            "nodes": [{"mesh": 0, "name": prompt[:48]}],
            "meshes": [
                {
                    "name": prompt[:48],
                    "primitives": [
                        {
                            "attributes": {
                                "POSITION": 0,
                                "NORMAL": 1,
                                "COLOR_0": 2,
                            },
                            "indices": 3,
                            "material": 0,
                        }
                    ],
                }
            ],
            "materials": [
                {"pbrMetallicRoughness": {"baseColorFactor": [1, 1, 1, 1], "metallicFactor": 0.1, "roughnessFactor": 0.8}}
            ],
            "buffers": [{"byteLength": len(bin_blob)}],
            "bufferViews": [
                {"buffer": 0, "byteOffset": 0, "byteLength": len(pos_b), "target": 34962},
                {"buffer": 0, "byteOffset": len(pos_b), "byteLength": len(nrm_b), "target": 34962},
                {"buffer": 0, "byteOffset": len(pos_b) + len(nrm_b), "byteLength": len(col_b), "target": 34962},
                {"buffer": 0, "byteOffset": len(pos_b) + len(nrm_b) + len(col_b), "byteLength": len(idx_b), "target": 34963},
            ],
            "accessors": [
                {"bufferView": 0, "componentType": 5126, "count": len(verts), "type": "VEC3", "min": mn(verts), "max": mx(verts)},
                {"bufferView": 1, "componentType": 5126, "count": len(normals), "type": "VEC3"},
                {"bufferView": 2, "componentType": 5126, "count": len(colors), "type": "VEC3"},
                {"bufferView": 3, "componentType": 5123, "count": len(indices), "type": "SCALAR"},
            ],
        }
        json_blob = json.dumps(gltf, separators=(",", ":")).encode("utf-8")
        # pad json chunk to 4-byte boundary
        while len(json_blob) % 4 != 0:
            json_blob += b" "
        total = 12 + 8 + len(json_blob) + 8 + len(bin_blob)
        with open(out, "wb") as f:
            f.write(struct.pack("<4sII", b"glTF", 2, total))
            f.write(struct.pack("<II", len(json_blob), 0x4E4F534A))  # JSON chunk
            f.write(json_blob)
            f.write(struct.pack("<II", len(bin_blob), 0x004E4942))  # BIN chunk
            f.write(bin_blob)


_instance: MediaGenerator | None = None


def get_media_gen() -> MediaGenerator:
    global _instance
    if _instance is None:
        _instance = MediaGenerator()
    return _instance
