"""Image generation backend for Entelechy.

Supports any OpenAI-compatible images API (gpt-image-1, dall-e-3, and
self-hosted/OpenAI-compatible endpoints). Credentials are resolved from,
in order:
  1. explicit ``config`` dict passed by the caller
  2. ``IMAGE_API_KEY`` / ``IMAGE_BASE_URL`` / ``IMAGE_MODEL`` env vars
  3. ``OPENAI_API_KEY`` / ``OPENAI_BASE_URL`` env vars (OpenAI-compatible)

Generated PNGs are written to the shared generated-artifacts directory and
returned as a relative ``/generated/<name>`` URL that the API server
serves back to the desktop client.
"""
from __future__ import annotations

import asyncio
import base64
import os
import uuid
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import httpx

from entelechy.generated import get_generated_dir


@dataclass
class GeneratedImage:
    path: str  # absolute filesystem path
    url: str  # relative URL served by backend, e.g. /generated/<uuid>.png
    revised_prompt: str | None = None


# Sizes accepted by gpt-image-1; dall-e-3 uses 1024x1024/1792x1024/1024x1792.
DEFAULT_SIZES = ("1024x1024", "1024x1536", "1536x1024", "512x512", "1792x1024", "1024x1792")


class ImageGenerator:
    def __init__(self, config: dict | None = None):
        config = config or {}
        self.api_key = (
            config.get("api_key")
            or os.environ.get("IMAGE_API_KEY")
            or os.environ.get("OPENAI_API_KEY")
        )
        self.base_url = (
            config.get("base_url")
            or os.environ.get("IMAGE_BASE_URL")
            or os.environ.get("OPENAI_BASE_URL")
            or "https://api.openai.com/v1"
        ).rstrip("/")
        self.model = config.get("model") or os.environ.get("IMAGE_MODEL") or "gpt-image-1"
        self.timeout = float(config.get("timeout", 90))

    async def generate(
        self, prompt: str, size: str = "1024x1024", n: int = 1
    ) -> list[GeneratedImage]:
        if not self.api_key:
            raise RuntimeError(
                "未配置图像生成 API Key。请在环境变量设置 OPENAI_API_KEY（或 IMAGE_API_KEY / "
                "IMAGE_BASE_URL / IMAGE_MODEL 指向任意 OpenAI 兼容图像接口）。"
            )
        if size not in DEFAULT_SIZES:
            size = "1024x1024"
        n = max(1, min(int(n or 1), 4))

        payload = {"model": self.model, "prompt": prompt, "n": n, "size": size}
        headers = {
            "Authorization": f"Bearer {self.api_key}",
            "Content-Type": "application/json",
        }
        async with httpx.AsyncClient(timeout=self.timeout) as client:
            resp = await client.post(
                f"{self.base_url}/images/generations", json=payload, headers=headers
            )
            resp.raise_for_status()
            data = resp.json()

            out: list[GeneratedImage] = []
            gen_dir = get_generated_dir()
            items = data.get("data", [])
            if not items:
                raise RuntimeError("图像接口未返回任何图片数据")
            for item in items:
                b64 = item.get("b64_json")
                img_bytes = base64.b64decode(b64) if b64 else None
                revised = item.get("revised_prompt")
                if img_bytes:
                    name = f"{uuid.uuid4().hex}.png"
                    fpath = gen_dir / name
                    fpath.write_bytes(img_bytes)
                    out.append(
                        GeneratedImage(path=str(fpath), url=f"/generated/{name}", revised_prompt=revised)
                    )
                else:
                    url = item.get("url")
                    if url:
                        r = await client.get(url)
                        r.raise_for_status()
                        name = f"{uuid.uuid4().hex}.png"
                        fpath = gen_dir / name
                        fpath.write_bytes(r.content)
                        out.append(
                            GeneratedImage(path=str(fpath), url=f"/generated/{name}", revised_prompt=revised)
                        )
        if not out:
            raise RuntimeError("图像接口未返回可保存的图片数据")
        return out
