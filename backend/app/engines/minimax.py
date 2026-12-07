"""MiniMax: MiniMax-H3-Image instruction editing (released November 2026).

  POST {site}/v1/images/edits
  Authorization: Bearer <API key>
JSON body with the photo as a data URI in images[].image_url. The call is
synchronous; MiniMax says the server may take up to 600 s and bills a request
even if the client disconnects, so this engine waits at least 600 s and never
repeats a request that reached the key's site. Prompt enhancement always runs
(the rewritten prompt comes back as revised_prompt) and there is no seed
parameter.

A key only works on the site it was created on: 国际站 (api.minimax.io) or
国内站 (api.minimax.cn). The other site answers 401 "invalid api key (2049)"
at once, without generating or billing anything. So when MINIMAX_BASE_URL is
empty the engine tries both and remembers the one that accepts the key.

Errors carry their numeric code at the end of the message, e.g.
"insufficient balance (1008)"; a failed image inside data[] has
{"error": {"code": "1027", "message": ...}}.

Checked against the real API on 2026-12-04 with a 国内站 Token Plan key
(sk-cp-...): 国际站 answered 401 (2049) in about 1 s, 国内站 returned a
912x1120 JPEG for a 900x1100 photo in about 15 s.
"""

from __future__ import annotations

import base64
import logging
import re
from typing import Any

import httpx
from PIL import Image

from .base import EngineError, ProgressFn, size_within
from .cloud_common import REF_AREA, ProgressRamp, data_uri, decode_image, download_image, encode_jpeg, missing_key, target_area

log = logging.getLogger(__name__)

SERVICE = "MiniMax"
PATH = "/v1/images/edits"
CODE_AT_END = re.compile(r"\((\d{3,5})\)\s*$")

INTERNATIONAL = "https://api.minimax.io"
MAINLAND = "https://api.minimax.cn"
AUTO_SITES = (INTERNATIONAL, MAINLAND)

WRONG_KEY = (
    "API Key 无效。如果 Key 没复制错，多半是站点不对：国内站的 Key 只能用 https://api.minimax.cn，"
    "国际站的只能用 https://api.minimax.io。MINIMAX_BASE_URL 留空会自动识别站点。"
)

# Codes from the MiniMax-H3-Image edit API reference, plus 2049 seen on the real API.
HINTS = {
    "2049": WRONG_KEY,
    "1004": "认证失败：请求里没有有效的 API Key。检查 MINIMAX_API_KEY。",
    "1008": "账户余额不足，充值后再试。",
    "2053": "credits 不足。",
    "2067": "套餐用量用完了，而且没有开启用 credits 自动抵扣。",
    "2068": "你的套餐档位不支持这个模型。换成按量付费的 API Key，或者升级套餐。",
    "1002": "每分钟出图数量超限，等一会儿再试。",
    "2056": "套餐用量到上限了，等额度刷新后再试。",
    "2013": "请求参数有问题。",
    "1026": "内容安全检查没通过：指令或照片被判定为不合适。换个说法，或者换一张照片再试。",
    "1027": "生成的图片没通过内容安全检查。换个说法再试。",
    "1000": "生成失败，再试一次。",
    "1001": "生成超时，再试一次。",
}

# MiniMax requires 655,360 <= w*h <= 20,000,000 and a ratio between 1:3 and 3:1.
MIN_AREA = 655_360


def parse_sites(base_url: str) -> tuple[str, ...]:
    """Empty or "auto": both official sites. Otherwise one URL, or several separated by commas."""
    text = (base_url or "").strip()
    if text.lower() in ("", "auto"):
        return AUTO_SITES
    sites = tuple(part.strip().rstrip("/") for part in text.split(",") if part.strip())
    return sites or AUTO_SITES


def region_name(base_url: str) -> str:
    if "minimax.cn" in base_url or "minimaxi.com" in base_url:
        return "国内站"
    if "minimax.io" in base_url:
        return "国际站"
    return base_url


def edit_size(width: int, height: int, area: int) -> tuple[int, int]:
    """About `area` pixels at the photo's ratio, within MiniMax's limits."""
    ratio = min(3.0, max(1 / 3, width / height))
    w, h = size_within(round(1000 * ratio), 1000, max_area=max(area, MIN_AREA), multiple=16)
    # Flooring each side to a multiple of 16 can tip the ratio just past 3:1.
    while w > 3 * h:
        w -= 16
    while h > 3 * w:
        h -= 16
    return w, h


def explain(code: str, message: str, status: int | None = None) -> str:
    hint = HINTS.get(code, "")
    if not hint and status == 401:
        hint = WRONG_KEY
    detail = message or (f"HTTP {status}" if status else "未知错误")
    return f"{SERVICE} 返回错误。{hint}（{detail}）" if hint else f"{SERVICE} 返回错误（{detail}）"


def error_of(resp: httpx.Response) -> tuple[str, str]:
    """(code, message) from an error response."""
    try:
        body = resp.json()
    except ValueError:
        return "", resp.text[:200]
    message = str((body.get("error") or {}).get("message") or "")
    match = CODE_AT_END.search(message)
    if match:
        return match.group(1), message
    for item in body.get("data") or []:  # all images failed: the reason is on the item
        err = item.get("error") or {}
        if err:
            return str(err.get("code") or ""), str(err.get("message") or message)
    return "", message


def explain_response(resp: httpx.Response) -> str:
    code, message = error_of(resp)
    return explain(code, message, resp.status_code)


class MiniMaxEngine:
    name = "minimax"
    label = SERVICE
    remote = True
    supports_seed = False
    max_refs = 15  # MiniMax takes up to 16 pictures in one request
    available_models = (
        "MiniMax-H3-Image",
        "MiniMax-H3-Image-Highspeed",
    )

    def __init__(
        self,
        api_key: str,
        model: str = "MiniMax-H3-Image",
        base_url: str = "",
        resolution: str = "1k",
        timeout: float = 600.0,
        expected_seconds: float = 15.0,
    ) -> None:
        self.api_key = api_key
        self.model = model
        self.sites = parse_sites(base_url)
        # The site this key belongs to: known up front when only one is configured,
        # otherwise found by the first request.
        self.site: str | None = self.sites[0] if len(self.sites) == 1 else None
        self.resolution = resolution
        self.timeout = max(timeout, 610.0)  # the server itself may take up to 600 s
        self.expected_seconds = expected_seconds
        self.client: httpx.AsyncClient | None = None

    async def startup(self) -> None:
        self.client = httpx.AsyncClient(timeout=httpx.Timeout(self.timeout, connect=15.0))

    async def shutdown(self) -> None:
        if self.client is not None:
            await self.client.aclose()

    async def health(self) -> dict[str, Any]:
        if not self.api_key:
            return {"ready": False, "detail": missing_key(SERVICE, "MINIMAX_API_KEY")}
        where = region_name(self.site) if self.site else "自动识别站点"
        return {"ready": True, "detail": f"{self.model}（{where}）"}

    def request_body(
        self, image: Image.Image, prompt: str, model: str | None = None, refs: list[Image.Image] | None = None
    ) -> dict[str, Any]:
        area = target_area(self.resolution)
        width, height = edit_size(*image.size, area=area)
        active_model = (model or self.model).strip() or self.model
        return {
            "model": active_model,
            "prompt": prompt,
            # references are billed per input-image token, so they go at about half the area
            "images": [
                {"image_url": data_uri(encode_jpeg(img, a))}
                for img, a in [(image, area), *((ref, REF_AREA) for ref in refs or [])]
            ],
            "n": 1,
            "size": f"{width}x{height}",  # default would be 4K; keep the photo's ratio at ~1 MP
            "response_format": "b64_json",
        }

    async def post(self, body: dict[str, Any]) -> httpx.Response:
        """Send to the key's site, finding it first when several are configured.

        Moving on to the next site only happens when nothing can have been
        generated: the site answered 401 (the key belongs elsewhere) or the
        connection never opened. Anything else is returned as is.
        """
        assert self.client is not None
        sites = self.sites
        if self.site in sites:  # the known site first; the others only if it now rejects the key
            sites = (self.site, *(s for s in sites if s != self.site))
        several = len(sites) > 1
        failures: list[tuple[str, str]] = []
        rejected: httpx.Response | None = None
        for site in sites:
            try:
                resp = await self.client.post(
                    site + PATH,
                    headers={"Authorization": f"Bearer {self.api_key}"},
                    json=body,
                )
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                if not several:
                    raise EngineError(f"连不上 {SERVICE}（{site}）：{exc}") from exc
                failures.append((site, f"连不上（{exc}）"))
                continue
            except httpx.TimeoutException as exc:
                raise EngineError(f"等待 {SERVICE} 超时（{self.timeout:.0f} 秒）") from exc
            except httpx.HTTPError as exc:
                raise EngineError(f"连不上 {SERVICE}（{site}）：{exc}") from exc
            if resp.status_code == 401 and several:
                failures.append((site, f"不认这个 API Key（{error_of(resp)[1] or 'HTTP 401'}）"))
                rejected = resp
                continue
            if site != self.site:
                self.site = site
                log.info("MiniMax: this API key belongs to %s (%s)", region_name(site), site)
            return resp
        details = "；".join(f"{region_name(site)}{text}" for site, text in failures)
        if rejected is not None and len(failures) == len(sites):
            advice = "检查 MINIMAX_API_KEY 有没有复制完整，或者这个 Key 是否已经删除。"
        elif rejected is None:
            advice = "检查网络能不能访问 MiniMax。"
        else:
            advice = "Key 可能属于连不上的那个站点，检查网络。"
        raise EngineError(f"{SERVICE} 没有一个站点接受这个请求：{details}。{advice}")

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
            raise EngineError(missing_key(SERVICE, "MINIMAX_API_KEY"))
        assert self.client is not None
        active_model = (model or self.model).strip() or self.model
        body = self.request_body(image, prompt, model=active_model, refs=refs)
        progress(0.05, f"发送到 {SERVICE}（{active_model}）")
        async with ProgressRamp(progress, self.expected_seconds, "云端生成中"):
            resp = await self.post(body)
        if resp.status_code != 200:
            raise EngineError(explain_response(resp))
        try:
            data = resp.json()
        except ValueError as exc:
            raise EngineError(f"{SERVICE} 返回的不是 JSON") from exc
        items = data.get("data") or []
        if not items:
            raise EngineError(f"{SERVICE} 没有返回图片（request_id {data.get('request_id', '?')}）")
        item = items[0]
        if item.get("b64_json"):
            return decode_image(base64.b64decode(item["b64_json"]), SERVICE)
        if item.get("url"):
            progress(0.96, "下载结果")
            return await download_image(self.client, item["url"], SERVICE)
        err = item.get("error") or {}
        raise EngineError(explain(str(err.get("code") or ""), str(err.get("message") or "")))
