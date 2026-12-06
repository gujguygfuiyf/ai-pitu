"""Shared helpers for the cloud engines (阿里云百炼, fal.ai, Gemini)."""

from __future__ import annotations

import asyncio
import base64
import contextlib
import io
import math
import time

import httpx
from PIL import Image, UnidentifiedImageError

from .base import EngineError, ProgressFn

# Reference images guide an edit and are never output, so about 0.5 MP is enough.
REF_AREA = 512 * 1024
RESOLUTION_AREAS = {"1k": 1024 * 1024, "2k": 2048 * 2048}


def target_area(resolution: str) -> int:
    return RESOLUTION_AREAS.get(resolution.lower(), RESOLUTION_AREAS["1k"])


def encode_jpeg(image: Image.Image, max_area: int, quality: int = 92) -> bytes:
    """JPEG for upload, scaled down to about `max_area` pixels.

    The models work at roughly that size anyway, and a smaller upload is
    faster and (for per-megapixel pricing) cheaper.
    """
    img = image.convert("RGB")
    w, h = img.size
    if w * h > max_area * 1.05:
        s = math.sqrt(max_area / (w * h))
        img = img.resize((max(1, round(w * s)), max(1, round(h * s))), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=quality)
    return buf.getvalue()


def data_uri(jpeg: bytes) -> str:
    return "data:image/jpeg;base64," + base64.b64encode(jpeg).decode("ascii")


def decode_image(data: bytes, service: str) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        img.load()
        return img.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise EngineError(f"{service} 返回的结果不是能读取的图片") from exc


async def download_image(client: httpx.AsyncClient, url: str, service: str) -> Image.Image:
    if url.startswith("data:"):
        try:
            payload = url.split(",", 1)[1]
            return decode_image(base64.b64decode(payload), service)
        except (IndexError, ValueError) as exc:
            raise EngineError(f"{service} 返回的图片数据格式不对") from exc
    try:
        resp = await client.get(url, timeout=httpx.Timeout(90.0, connect=15.0))
    except httpx.HTTPError as exc:
        raise EngineError(f"下载 {service} 的结果失败：{exc}") from exc
    if resp.status_code != 200:
        raise EngineError(f"下载 {service} 的结果失败（HTTP {resp.status_code}）")
    return decode_image(resp.content, service)


def ramp_value(seconds: float, expected: float, start: float = 0.1, end: float = 0.92) -> float:
    """Progress for a wait with no real progress reports: rises quickly, never reaches `end`."""
    return start + (end - start) * (1 - math.exp(-seconds / max(1.0, expected)))


class ProgressRamp:
    """While awaiting a remote call that reports no progress, keep the bar moving on a time curve."""

    def __init__(self, progress: ProgressFn, expected_seconds: float, message: str, tick: float = 0.5) -> None:
        self.progress = progress
        self.expected = expected_seconds
        self.message = message
        self.tick = tick
        self._task: asyncio.Task | None = None

    async def __aenter__(self) -> "ProgressRamp":
        start = time.monotonic()

        async def run() -> None:
            while True:
                self.progress(ramp_value(time.monotonic() - start, self.expected), self.message)
                await asyncio.sleep(self.tick)

        self._task = asyncio.create_task(run())
        return self

    async def __aexit__(self, *exc) -> None:
        if self._task is not None:
            self._task.cancel()
            with contextlib.suppress(asyncio.CancelledError):
                await self._task


def spaced(name: str) -> str:
    """Spaces around Latin names inside Chinese text: "填 fal.ai 的" but "填阿里云百炼的"."""
    left = " " if name[:1].isascii() and name[:1].isalnum() else ""
    right = " " if name[-1:].isascii() and (name[-1:].isalnum() or name.endswith(".")) else ""
    return f"{left}{name}{right}"


def missing_key(service: str, variable: str) -> str:
    return f"还没填{spaced(service)}的 API Key：在 backend/.env 里设置 {variable}，然后重启后端"
