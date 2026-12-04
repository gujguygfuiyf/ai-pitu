"""fal.ai: hosted open models, including Qwen-Image-Edit-2511 (the model the
local ComfyUI setup runs), through the official fal-client SDK.

Flow: upload the photo to fal's CDN, submit to the queue, follow the status
events (queued / in progress / completed), fetch the result, download the
image. Pricing for fal-ai/qwen-image-edit-2511 is per megapixel of output, so
the output size is set explicitly.
"""

from __future__ import annotations

import asyncio
import time
from typing import Any

import httpx
from PIL import Image

from .base import EngineError, ProgressFn, size_within
from .cloud_common import download_image, encode_jpeg, missing_key, ramp_value, target_area

SERVICE = "fal.ai"

# Per-model input differences. Anything not listed gets `image_urls` (the
# convention of fal's multi-image edit endpoints) and no explicit size.
MODELS: dict[str, dict[str, Any]] = {
    "fal-ai/qwen-image-edit-2511": {"image_field": "image_urls", "size_field": "image_size"},
    "fal-ai/qwen-image-edit-2511/lora": {"image_field": "image_urls", "size_field": "image_size"},
}


def model_spec(model: str, image_field_override: str = "") -> dict[str, Any]:
    spec = dict(MODELS.get(model, {}))
    if "image_field" not in spec:
        spec["image_field"] = "image_url" if "kontext" in model else "image_urls"
    if image_field_override:
        spec["image_field"] = image_field_override
    return spec


def create_client(key: str):
    """Separate function so tests can substitute a fake client."""
    import fal_client

    return fal_client.AsyncClient(key=key)


def explain_exception(exc: Exception, doing: str) -> str:
    status = getattr(exc, "status_code", None)
    message = getattr(exc, "message", None) or str(exc)
    if isinstance(message, list):  # validation errors: [{"loc": [...], "msg": "..."}]
        message = "；".join(
            f"{'.'.join(str(x) for x in item.get('loc', []))} {item.get('msg', '')}".strip()
            if isinstance(item, dict)
            else str(item)
            for item in message
        )
    if status in (401, 403):
        hint = "FAL_KEY 不对，或者账户没有余额。"
    elif status == 404:
        hint = "找不到这个模型，检查 FAL_MODEL 是否写对。"
    elif status == 422:
        hint = "模型不接受这些参数。换了模型的话，可能要设置 FAL_IMAGE_FIELD。"
    elif status == 429:
        hint = "请求太频繁，等一会儿再试。"
    else:
        hint = ""
    code = f"HTTP {status}: " if status else ""
    return f"{doing}。{hint}（{code}{str(message)[:300]}）"


class FalEngine:
    name = "fal"
    label = SERVICE
    remote = True
    supports_seed = True

    def __init__(
        self,
        key: str,
        model: str,
        resolution: str = "1k",
        timeout: float = 300.0,
        image_field: str = "",
        extra_args: dict[str, Any] | None = None,
        poll_interval: float = 1.0,
        expected_seconds: float = 15.0,
    ) -> None:
        self.key = key
        self.model = model
        self.resolution = resolution
        self.timeout = timeout
        self.spec = model_spec(model, image_field)
        self.extra_args = extra_args or {}
        self.poll_interval = poll_interval
        self.expected_seconds = expected_seconds
        self.client = None
        self.http: httpx.AsyncClient | None = None

    async def startup(self) -> None:
        self.http = httpx.AsyncClient(timeout=httpx.Timeout(90.0, connect=15.0))
        if self.key:
            self.client = create_client(self.key)

    async def shutdown(self) -> None:
        if self.http is not None:
            await self.http.aclose()

    async def health(self) -> dict[str, Any]:
        if not self.key:
            return {"ready": False, "detail": missing_key(SERVICE, "FAL_KEY")}
        return {"ready": True, "detail": f"{SERVICE} {self.model}"}

    def arguments(self, image_url: str, prompt: str, seed: int, size: tuple[int, int]) -> dict[str, Any]:
        field = self.spec["image_field"]
        args: dict[str, Any] = {
            "prompt": prompt,
            field: [image_url] if field.endswith("s") else image_url,
            "seed": int(seed),
            "num_images": 1,
        }
        if self.spec.get("size_field"):
            width, height = size_within(*size, max_area=target_area(self.resolution), multiple=16)
            args[self.spec["size_field"]] = {"width": width, "height": height}
        args.update(self.extra_args)
        return args

    async def edit(self, image: Image.Image, prompt: str, seed: int, progress: ProgressFn) -> Image.Image:
        if not self.key or self.client is None:
            raise EngineError(missing_key(SERVICE, "FAL_KEY"))
        assert self.http is not None

        progress(0.04, f"上传照片到 {SERVICE}")
        jpeg = encode_jpeg(image, target_area(self.resolution))
        try:
            image_url = await self.client.upload(jpeg, "image/jpeg", file_name="photo.jpg")
        except Exception as exc:
            raise EngineError(explain_exception(exc, f"上传照片到 {SERVICE} 失败")) from exc

        try:
            handle = await self.client.submit(self.model, arguments=self.arguments(image_url, prompt, seed, image.size))
        except Exception as exc:
            raise EngineError(explain_exception(exc, f"{SERVICE} 拒绝了这个请求")) from exc

        try:
            result = await asyncio.wait_for(self._follow(handle, progress), timeout=self.timeout)
        except asyncio.TimeoutError as exc:
            try:
                await handle.cancel()
            except Exception:
                pass
            raise EngineError(f"等待 {SERVICE} 超时（{self.timeout:.0f} 秒）") from exc

        images = result.get("images") or ([result["image"]] if isinstance(result.get("image"), dict) else [])
        if not images or not images[0].get("url"):
            raise EngineError(f"{SERVICE} 没有返回图片")
        flags = result.get("has_nsfw_concepts") or []
        if flags and flags[0]:
            raise EngineError(f"{SERVICE} 的安全检查拦下了这张结果。换个说法，或者换一张照片再试。")
        progress(0.96, "下载结果")
        return await download_image(self.http, images[0]["url"], SERVICE)

    async def _follow(self, handle, progress: ProgressFn) -> dict[str, Any]:
        import fal_client

        started: float | None = None
        try:
            async for status in handle.iter_events(with_logs=False, interval=self.poll_interval):
                if isinstance(status, fal_client.Queued):
                    ahead = status.position
                    progress(0.08, f"{SERVICE} 排队中，前面还有 {ahead} 个请求" if ahead else f"{SERVICE} 排队中")
                elif isinstance(status, fal_client.InProgress):
                    if started is None:
                        started = time.monotonic()
                    progress(ramp_value(time.monotonic() - started, self.expected_seconds), "云端生成中")
                elif isinstance(status, fal_client.Completed) and status.error:
                    raise EngineError(f"{SERVICE} 执行出错：{status.error}")
            return await handle.get()
        except EngineError:
            raise
        except Exception as exc:
            raise EngineError(explain_exception(exc, f"{SERVICE} 执行出错")) from exc
