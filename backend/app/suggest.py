"""Edit suggestions written for the uploaded photo by a small Gemini model.

  POST {base}/v1beta/models/{model}:generateContent   (x-goog-api-key)
The photo is shrunk to about 768 px and sent with a short instruction; the
answer is JSON (responseSchema) with four one-sentence edits in Chinese, each
saying whether the face stays as it is (then the UI turns on "锁定五官").
Anything that goes wrong returns the fixed list instead, so the panel never
waits on this. Results are cached by image hash.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import logging
import re
from collections import OrderedDict
from typing import Any

import httpx
from PIL import Image

log = logging.getLogger(__name__)

FALLBACK: list[dict[str, Any]] = [
    {"text": "把背景换成海边日落，人物保持不变", "lock": True},
    {"text": "换成纯白色的证件照背景", "lock": True},
    {"text": "把衣服换成白衬衫", "lock": True},
    {"text": "去掉背景里的路人", "lock": True},
    {"text": "给人物戴上一副黑色墨镜", "lock": False},
    {"text": "改成水彩画风格", "lock": False},
]

INSTRUCTION = """你是修图应用里的创意助手。看这张照片，给出 4 条用户最可能想做的一句话改图指令。
要求：
- 用简体中文，每条不超过 20 个字，是可以直接发给改图模型的祈使句。
- 必须针对这张照片的具体内容（场景、人物、物体、光线），不要泛泛而谈。
- 4 条覆盖不同方向，例如：换背景或天气、去掉杂物或路人、换衣服或配饰、换画风或氛围。
- keep_face：这条改动是否让人物的脸保持原样（换背景、换衣服、去杂物为 true；改发型、戴眼镜、换画风、改表情为 false；照片里没有人时为 false）。
- 不要出现和性、暴力、改变他人身份冒充他人相关的指令。"""

SCHEMA = {
    "type": "OBJECT",
    "properties": {
        "suggestions": {
            "type": "ARRAY",
            "items": {
                "type": "OBJECT",
                "properties": {"text": {"type": "STRING"}, "keep_face": {"type": "BOOLEAN"}},
                "required": ["text", "keep_face"],
            },
        }
    },
    "required": ["suggestions"],
}

MAX_TEXT = 40


def shrink_jpeg(image: Image.Image, side: int = 768) -> bytes:
    img = image.convert("RGB")
    img.thumbnail((side, side), Image.LANCZOS)
    buf = io.BytesIO()
    img.save(buf, format="JPEG", quality=85)
    return buf.getvalue()


def parse_suggestions(data: dict[str, Any]) -> list[dict[str, Any]]:
    """Text parts of the first candidate -> cleaned suggestions (may be empty)."""
    parts = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
    text = "".join(p.get("text", "") for p in parts if not p.get("thought"))
    text = re.sub(r"^```(?:json)?\s*|\s*```$", "", text.strip())
    try:
        items = json.loads(text).get("suggestions") or []
    except (ValueError, AttributeError):
        return []
    out: list[dict[str, Any]] = []
    for item in items:
        if not isinstance(item, dict):
            continue
        line = " ".join(str(item.get("text") or "").split()).strip("。.")
        if 2 <= len(line) <= MAX_TEXT and line not in (s["text"] for s in out):
            out.append({"text": line, "lock": bool(item.get("keep_face"))})
    return out[:4]


class Suggester:
    def __init__(self, api_key: str, model: str, base_url: str, timeout: float = 12.0, cache_size: int = 128):
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.timeout = timeout
        self.client: httpx.AsyncClient | None = None
        self.cache: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
        self.cache_size = cache_size

    @property
    def enabled(self) -> bool:
        return bool(self.api_key and self.model)

    async def startup(self) -> None:
        self.client = httpx.AsyncClient(timeout=self.timeout)

    async def shutdown(self) -> None:
        if self.client is not None:
            await self.client.aclose()

    def request_body(self, jpeg: bytes) -> dict[str, Any]:
        return {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(jpeg).decode()}},
                        {"text": INSTRUCTION},
                    ],
                }
            ],
            "generationConfig": {
                "responseMimeType": "application/json",
                "responseSchema": SCHEMA,
                "temperature": 0.8,
            },
        }

    async def suggest(self, image: Image.Image) -> dict[str, Any]:
        """{"suggestions": [...], "source": "gemini" | "fallback", "reason"?: str}"""
        if not self.enabled:
            return {"suggestions": FALLBACK, "source": "fallback", "reason": "没有配置 GEMINI_API_KEY"}
        jpeg = shrink_jpeg(image)
        key = hashlib.sha256(jpeg).hexdigest()
        if key in self.cache:
            self.cache.move_to_end(key)
            return {"suggestions": self.cache[key], "source": "gemini"}
        assert self.client is not None
        url = f"{self.base_url}/v1beta/models/{self.model}:generateContent"
        try:
            resp = await self.client.post(url, headers={"x-goog-api-key": self.api_key}, json=self.request_body(jpeg))
        except httpx.HTTPError as exc:
            log.warning("suggestions: %s", exc)
            return {"suggestions": FALLBACK, "source": "fallback", "reason": "连不上 Google Gemini"}
        if resp.status_code != 200:
            log.warning("suggestions: HTTP %s %s", resp.status_code, resp.text[:300])
            return {"suggestions": FALLBACK, "source": "fallback", "reason": f"Google Gemini 返回 HTTP {resp.status_code}"}
        try:
            items = parse_suggestions(resp.json())
        except ValueError:
            items = []
        if len(items) < 2:
            return {"suggestions": FALLBACK, "source": "fallback", "reason": "模型没有给出可用的建议"}
        self.cache[key] = items
        if len(self.cache) > self.cache_size:
            self.cache.popitem(last=False)
        return {"suggestions": items, "source": "gemini"}


def with_references(prompt: str, base_label: str, ref_labels: list[str]) -> str:
    """Tell the model which picture is the one to edit and which versions the others are.

    Users name versions by their filmstrip numbers (01, 02, ...), so the
    legend maps those numbers to picture order.
    """
    if not ref_labels:
        return prompt
    base = f"（版本 {base_label}）" if base_label else ""
    lines = [f"你会收到 {len(ref_labels) + 1} 张图片，按顺序：", f"图1：要修改的照片{base}"]
    lines += [f"图{i}：参考图（版本 {label}）" for i, label in enumerate(ref_labels, start=2)]
    lines += [
        "请在图1上按下面的要求修改，输出修改后的图1；参考图只作为依据，不要直接照搬输出。"
        "要求里提到的“版本 01”“01”这类编号，指的就是上面对应的图。",
        f"要求：{prompt}",
    ]
    return "\n".join(lines)


# Added to the instruction when the photo has a face, unless the user turned it off.
KEEP_IDENTITY = "除了上面要求的改动，人物的长相和身份保持不变。"


def with_identity_guard(prompt: str, has_face: bool) -> str:
    if not has_face:
        return prompt
    return f"{prompt.rstrip()}\n{KEEP_IDENTITY}"
