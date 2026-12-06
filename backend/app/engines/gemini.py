"""Google Gemini image models (Nano Banana family) through generateContent.

  POST {base}/v1beta/models/{model}:generateContent
  x-goog-api-key: <API key>
The photo goes in as inline base64 data; the edited image comes back inline.
When editing, the model matches the output to the input image's size by
default, so we only send an image size when 2K output is requested.
Gemini has no reproducible seed for images, and every output carries an
invisible SynthID watermark.
"""

from __future__ import annotations

import base64
from typing import Any

import httpx
from PIL import Image

from .base import EngineError, ProgressFn
from .cloud_common import REF_AREA, ProgressRamp, decode_image, encode_jpeg, missing_key, target_area

SERVICE = "Google Gemini"

SAFETY_REASONS = {
    "SAFETY",
    "PROHIBITED_CONTENT",
    "BLOCKLIST",
    "IMAGE_SAFETY",
    "IMAGE_PROHIBITED_CONTENT",
    "RECITATION",
    "IMAGE_RECITATION",
}


def explain_error(resp: httpx.Response) -> str:
    status, message = "", ""
    try:
        err = resp.json().get("error") or {}
        status = str(err.get("status") or "")
        message = str(err.get("message") or "")
    except (ValueError, AttributeError):
        message = resp.text[:200]
    lowered = message.lower()
    if "api key not valid" in lowered or resp.status_code == 401:
        hint = "API Key 不对。到 Google AI Studio 重新复制一份。"
    elif resp.status_code == 403 or status == "PERMISSION_DENIED":
        hint = "这个 API Key 没有权限，或者项目里没开通 Gemini API。"
    elif resp.status_code == 404 or status == "NOT_FOUND":
        hint = "找不到这个模型，检查 GEMINI_MODEL 是否写对。"
    elif resp.status_code == 429 or status == "RESOURCE_EXHAUSTED":
        hint = "额度不够。图像模型没有免费额度，需要在 Google AI Studio 给项目开通结算。"
    elif "location is not supported" in lowered or status == "FAILED_PRECONDITION":
        hint = "后端所在的地区不能使用 Gemini API（比如中国大陆）。"
    else:
        hint = ""
    detail = f"{status}: {message}" if status else (message or f"HTTP {resp.status_code}")
    return f"{SERVICE}返回错误。{hint}（{detail}）" if hint else f"{SERVICE}返回错误（{detail}）"


def _inline(part: dict[str, Any]) -> dict[str, Any] | None:
    blob = part.get("inlineData") or part.get("inline_data")
    return blob if isinstance(blob, dict) and blob.get("data") else None


def extract_image(data: dict[str, Any]) -> bytes | None:
    """Last non-thought image part of the first candidate (thought parts hold drafts)."""
    candidates = data.get("candidates") or []
    if not candidates:
        return None
    found = None
    for part in (candidates[0].get("content") or {}).get("parts") or []:
        blob = _inline(part)
        if blob and not part.get("thought"):
            found = blob["data"]
    return base64.b64decode(found) if found else None


def explain_no_image(data: dict[str, Any]) -> str:
    block = (data.get("promptFeedback") or {}).get("blockReason")
    if block:
        return f"{SERVICE}拦下了这个请求（{block}）。换个说法，或者换一张照片再试。"
    candidates = data.get("candidates") or []
    first = candidates[0] if candidates else {}
    reason = first.get("finishReason") or "无结果"
    parts = (first.get("content") or {}).get("parts") or []
    texts = [p["text"].strip() for p in parts if p.get("text") and not p.get("thought")]
    said = f"模型的回复：{texts[0][:200]}" if texts else ""
    if reason in SAFETY_REASONS:
        return f"{SERVICE}的安全策略拦下了结果（{reason}）。换个说法，或者换一张照片再试。{said}"
    return f"{SERVICE}这次没有生成图片（{reason}）。{said}".strip()


class GeminiEngine:
    name = "gemini"
    label = SERVICE
    remote = True
    supports_seed = False
    max_refs = 13  # Gemini 3 image models take up to 14 pictures in one request
    available_models = (
        "gemini-3-pro-image",  # Nano Banana Pro: best quality
        "gemini-3.1-flash-image",  # Nano Banana 2: faster, about half the price
        "gemini-3.1-flash-lite-image",  # Nano Banana 2 Lite: cheapest
    )

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str = "https://generativelanguage.googleapis.com",
        resolution: str = "1k",
        timeout: float = 300.0,
        expected_seconds: float = 20.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.resolution = resolution.lower()
        self.timeout = timeout
        self.expected_seconds = expected_seconds
        self.client: httpx.AsyncClient | None = None

    async def startup(self) -> None:
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=15.0))

    async def shutdown(self) -> None:
        if self.client is not None:
            await self.client.aclose()

    async def health(self) -> dict[str, Any]:
        if not self.api_key:
            return {"ready": False, "detail": missing_key(SERVICE, "GEMINI_API_KEY")}
        return {"ready": True, "detail": f"{SERVICE} {self.model}"}

    def request_body(self, image: Image.Image, prompt: str, refs: list[Image.Image] | None = None) -> dict[str, Any]:
        area = target_area(self.resolution)
        # References only guide the edit, so they go smaller (faster upload; each costs a flat 560 tokens).
        pictures = [
            {"inline_data": {"mime_type": "image/jpeg", "data": base64.b64encode(encode_jpeg(img, a)).decode("ascii")}}
            for img, a in [(image, area), *((ref, REF_AREA) for ref in refs or [])]
        ]
        config: dict[str, Any] = {"responseModalities": ["TEXT", "IMAGE"]}
        if self.resolution == "2k":
            config["imageConfig"] = {"imageSize": "2K"}
        return {
            "contents": [
                {
                    "role": "user",
                    "parts": [*pictures, {"text": prompt}],
                }
            ],
            "generationConfig": config,
        }

    async def edit(
        self,
        image: Image.Image,
        prompt: str,
        seed: int,
        progress: ProgressFn,
        model: str | None = None,
        refs: list[Image.Image] | None = None,
    ) -> Image.Image:
        if not self.api_key:
            raise EngineError(missing_key(SERVICE, "GEMINI_API_KEY"))
        assert self.client is not None
        active_model = (model or self.model).strip() or self.model
        body = self.request_body(image, prompt, refs)
        url = f"{self.base_url}/v1beta/models/{active_model}:generateContent"
        progress(0.05, f"发送到 {SERVICE}（{active_model}）")
        async with ProgressRamp(progress, self.expected_seconds, "云端生成中"):
            try:
                resp = await self.client.post(url, headers={"x-goog-api-key": self.api_key}, json=body)
            except httpx.TimeoutException as exc:
                raise EngineError(f"等待 {SERVICE} 超时（{self.timeout:.0f} 秒）") from exc
            except httpx.HTTPError as exc:
                raise EngineError(f"连不上 {SERVICE}：{exc}") from exc
        if resp.status_code != 200:
            raise EngineError(explain_error(resp))
        try:
            data = resp.json()
        except ValueError as exc:
            raise EngineError(f"{SERVICE} 返回的不是 JSON") from exc
        raw = extract_image(data)
        if raw is None:
            raise EngineError(explain_no_image(data))
        return decode_image(raw, SERVICE)
