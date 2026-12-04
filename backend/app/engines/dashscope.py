"""阿里云百炼 (Alibaba Cloud Model Studio): Qwen image editing over HTTP.

Synchronous DashScope endpoint:
  POST {base}/api/v1/services/aigc/multimodal-generation/generation
  Authorization: Bearer <API key>
The image goes in as a base64 data URI, the result comes back as a URL that
stays valid for 24 hours. API keys only work with the endpoint of the region
they were created in.
"""

from __future__ import annotations

from typing import Any
from urllib.parse import urlparse

import httpx
from PIL import Image

from .base import EngineError, ProgressFn, size_within
from .cloud_common import ProgressRamp, data_uri, download_image, encode_jpeg, missing_key, target_area

SERVICE = "阿里云百炼"
PATH = "/api/v1/services/aigc/multimodal-generation/generation"

REGIONS = {
    "dashscope-intl.aliyuncs.com": "新加坡",
    "dashscope.aliyuncs.com": "北京",
    "ap-southeast-1": "新加坡",
    "cn-beijing": "北京",
    "eu-central-1": "法兰克福",
    "us-east-1": "弗吉尼亚",
    "ap-northeast-1": "东京",
    "cn-hongkong": "香港",
}

# Error codes from the Model Studio error-code page, matched by prefix.
HINTS = [
    ("invalidapikey", "API Key 不对，或者和接入地址不是同一个地域（比如新加坡的 Key 不能用北京的地址）。"),
    ("invalid_api_key", "API Key 不对，或者和接入地址不是同一个地域（比如新加坡的 Key 不能用北京的地址）。"),
    ("datainspectionfailed", "内容审核没通过：照片或指令被判定为不合适。换个说法，或者换一张照片再试。"),
    ("data_inspection_failed", "内容审核没通过：照片或指令被判定为不合适。换个说法，或者换一张照片再试。"),
    ("arrearage", "账户欠费或者还没开通付费，在阿里云控制台充值后再试。"),
    ("accessdenied", "这个 API Key 没有调用这个模型的权限，或者模型在这个地域不可用。"),
    ("access_denied", "这个 API Key 没有调用这个模型的权限，或者模型在这个地域不可用。"),
    ("throttling", "请求太频繁或者额度用完了，等一会儿再试。"),
    ("allocationquota", "免费额度用完了，开通付费后再试。"),
    ("invalidparameter", "请求参数有问题，检查模型名和照片。"),
]


def region_name(base_url: str) -> str:
    host = urlparse(base_url).hostname or base_url
    for key, name in REGIONS.items():
        if key in host:
            return name
    return host


def explain_error(resp: httpx.Response) -> str:
    code, message = "", ""
    try:
        body = resp.json()
        code = str(body.get("code") or "")
        message = str(body.get("message") or "")
    except ValueError:
        message = resp.text[:200]
    hint = next((h for prefix, h in HINTS if code.lower().startswith(prefix)), "")
    if not hint and resp.status_code == 401:
        hint = HINTS[0][1]
    detail = f"{code}: {message}" if code else (message or f"HTTP {resp.status_code}")
    return f"{SERVICE}返回错误。{hint}（{detail}）" if hint else f"{SERVICE}返回错误（{detail}）"


def find_image_url(data: dict[str, Any]) -> str | None:
    for choice in (data.get("output") or {}).get("choices") or []:
        for item in (choice.get("message") or {}).get("content") or []:
            if isinstance(item, dict) and item.get("image"):
                return item["image"]
    return None


class DashScopeEngine:
    name = "dashscope"
    label = SERVICE
    remote = True
    supports_seed = True

    def __init__(
        self,
        api_key: str,
        model: str,
        base_url: str,
        resolution: str = "1k",
        prompt_extend: bool | None = None,
        timeout: float = 300.0,
        expected_seconds: float = 20.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.base_url = base_url.rstrip("/")
        self.resolution = resolution
        self.prompt_extend = prompt_extend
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
            return {"ready": False, "detail": missing_key(SERVICE, "DASHSCOPE_API_KEY")}
        return {"ready": True, "detail": f"{SERVICE} {self.model}（{region_name(self.base_url)}节点）"}

    def request_body(self, image: Image.Image, prompt: str, seed: int) -> dict[str, Any]:
        area = target_area(self.resolution)
        width, height = size_within(*image.size, max_area=area, multiple=16)
        parameters: dict[str, Any] = {
            "n": 1,
            "size": f"{width}*{height}",  # keep the photo's aspect ratio
            "seed": int(seed),
            "watermark": False,
        }
        if self.prompt_extend is not None:
            parameters["prompt_extend"] = self.prompt_extend
        return {
            "model": self.model,
            "input": {
                "messages": [
                    {
                        "role": "user",
                        "content": [{"image": data_uri(encode_jpeg(image, area))}, {"text": prompt}],
                    }
                ]
            },
            "parameters": parameters,
        }

    async def edit(self, image: Image.Image, prompt: str, seed: int, progress: ProgressFn) -> Image.Image:
        if not self.api_key:
            raise EngineError(missing_key(SERVICE, "DASHSCOPE_API_KEY"))
        assert self.client is not None
        body = self.request_body(image, prompt, seed)
        progress(0.05, f"发送到{SERVICE}")
        async with ProgressRamp(progress, self.expected_seconds, "云端生成中"):
            try:
                resp = await self.client.post(
                    self.base_url + PATH,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=body,
                )
            except httpx.TimeoutException as exc:
                raise EngineError(f"等待{SERVICE}超时（{self.timeout:.0f} 秒）") from exc
            except httpx.HTTPError as exc:
                raise EngineError(f"连不上{SERVICE}（{self.base_url}）：{exc}") from exc
        if resp.status_code != 200:
            raise EngineError(explain_error(resp))
        try:
            data = resp.json()
        except ValueError as exc:
            raise EngineError(f"{SERVICE}返回的不是 JSON") from exc
        url = find_image_url(data)
        if not url:
            raise EngineError(f"{SERVICE}没有返回图片（request_id {data.get('request_id', '?')}）")
        progress(0.96, "下载结果")
        return await download_image(self.client, url, SERVICE)
