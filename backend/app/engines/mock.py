"""Fake engine for building the UI without a GPU.

It behaves like the real model where the frontend can tell the difference:
it takes a few seconds, reports progress, and returns a ~1 MP image whose size
differs from the input. The "edit" is just a colour grade plus a label.
"""

from __future__ import annotations

import asyncio
import hashlib

from PIL import Image, ImageDraw, ImageEnhance, ImageFilter

from .base import ProgressFn, output_size


class MockEngine:
    name = "mock"
    label = "模拟模式"
    remote = False
    supports_seed = True

    def __init__(self, seconds: float = 3.0) -> None:
        self.seconds = max(0.0, seconds)

    async def startup(self) -> None:
        return None

    async def shutdown(self) -> None:
        return None

    async def health(self) -> dict:
        return {"ready": True, "detail": "模拟模式：不调用模型，只返回调色后的图片，用来调试界面"}

    async def edit(self, image: Image.Image, prompt: str, seed: int, progress: ProgressFn) -> Image.Image:
        steps = 8
        for i in range(steps):
            await asyncio.sleep(self.seconds / steps)
            progress((i + 1) / steps, f"模拟去噪 {i + 1}/{steps}")
        return await asyncio.to_thread(self._render, image, prompt, seed)

    @staticmethod
    def _render(image: Image.Image, prompt: str, seed: int) -> Image.Image:
        w, h = output_size(*image.size)
        out = image.convert("RGB").resize((w, h), Image.LANCZOS)

        # Prompt-dependent tint so different prompts give visibly different results.
        digest = hashlib.sha256(f"{prompt}|{seed}".encode()).digest()
        tint = (110 + digest[0] % 146, 110 + digest[1] % 146, 110 + digest[2] % 146)
        overlay = Image.new("RGB", (w, h), tint)
        out = Image.blend(out, overlay, 0.18)
        out = ImageEnhance.Contrast(out).enhance(1.08)

        # Soft vignette.
        mask = Image.new("L", (w, h), 0)
        ImageDraw.Draw(mask).ellipse((-w * 0.15, -h * 0.15, w * 1.15, h * 1.15), fill=255)
        mask = mask.filter(ImageFilter.GaussianBlur(radius=max(w, h) * 0.08))
        out = Image.composite(out, Image.new("RGB", (w, h), (20, 20, 24)), mask)

        draw = ImageDraw.Draw(out)
        label = f" MOCK EDIT  seed={seed} "
        box = draw.textbbox((0, 0), label)
        pad = 6
        x0, y0 = 12, h - (box[3] - box[1]) - 2 * pad - 12
        draw.rectangle((x0, y0, x0 + box[2] + 2 * pad, y0 + box[3] + 2 * pad), fill=(0, 0, 0))
        draw.text((x0 + pad, y0 + pad), label, fill=(255, 255, 255))
        return out
