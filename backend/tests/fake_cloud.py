"""Stand-ins for the cloud APIs, built from their documented formats.

* 阿里云百炼 (DashScope) sync endpoint: data-URI image in, result URL out
  (served by this same app under /results/), error JSON {code, message, request_id}.
* Gemini generateContent: inline base64 in, inlineData out, optional thought
  parts, promptFeedback.blockReason / finishReason when nothing is produced,
  error JSON {"error": {code, message, status}}.
* fal: a fake fal_client.AsyncClient (upload / submit / handle with
  iter_events, get, cancel). Its result URL also points at /results/.
* MiniMax images/edits: data-URI image in, b64_json or URL out, errors with
  the code at the end of error.message. Response shapes match a real call.

Each fake "edits" by inverting the colours and resizing, so tests can check
which image came back and at what size.
"""

from __future__ import annotations

import base64
import io
import json
import uuid
from dataclasses import dataclass, field
from typing import Any

from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, Response
from PIL import Image, ImageOps

GOOD_KEY = "sk-test-good"


def edited_png(source: Image.Image, size: tuple[int, int]) -> bytes:
    out = ImageOps.invert(source.convert("RGB")).resize(size)
    buf = io.BytesIO()
    out.save(buf, format="PNG")
    return buf.getvalue()


def decode_data_uri(uri: str) -> Image.Image:
    header, payload = uri.split(",", 1)
    assert header.startswith("data:image/"), header
    return Image.open(io.BytesIO(base64.b64decode(payload)))


@dataclass
class CloudState:
    received: list[dict[str, Any]] = field(default_factory=list)
    results: dict[str, bytes] = field(default_factory=dict)
    # dashscope behaviour: "ok" | "moderation" | "arrears"
    dashscope_mode: str = "ok"
    dashscope_delay: float = 0.0
    # gemini behaviour: "ok" | "thought_then_image" | "blocked_prompt" | "image_safety" | "quota" | "bad_key"
    gemini_mode: str = "ok"
    gemini_output_size: tuple[int, int] | None = None
    # raw text answer to suggestion requests (None = four good suggestions)
    gemini_suggest_text: str | None = None
    # minimax behaviour: "ok" | "url" | "plan_unsupported" | "sensitive_prompt" | "unsafe_output"
    minimax_mode: str = "ok"
    # the site the good key belongs to, for requests sent to /{site}/v1/images/edits
    minimax_key_site: str = "cn"


def minimax_error(http_code: int, kind: str, message: str, data: list | None = None) -> JSONResponse:
    body: dict[str, Any] = {
        "type": "error",
        "error": {"type": kind, "message": message, "http_code": str(http_code)},
        "request_id": uuid.uuid4().hex,
    }
    if data is not None:
        body["data"] = data
    return JSONResponse(body, status_code=http_code)


def create_fake_cloud(state: CloudState) -> FastAPI:
    app = FastAPI()

    @app.get("/results/{name}")
    async def result(name: str):
        data = state.results.get(name)
        return Response(content=data, media_type="image/png") if data else Response(status_code=404)

    # ---------------------------------------------------------------- MiniMax
    # /v1/images/edits is one site that takes the good key; /{site}/v1/images/edits
    # stands for the 国际站 / 国内站 pair, where only minimax_key_site takes it.
    @app.post("/v1/images/edits")
    async def minimax(request: Request):
        return await minimax_edit(request, None)

    @app.post("/{site}/v1/images/edits")
    async def minimax_site(site: str, request: Request):
        return await minimax_edit(request, site)

    async def minimax_edit(request: Request, site: str | None):
        body = await request.json()
        state.received.append({"service": "minimax", "site": site, "headers": dict(request.headers), "body": body})
        auth = request.headers.get("authorization")
        if not auth:
            return minimax_error(
                401,
                "authorized_error",
                "login fail: Please carry the API secret key in the 'Authorization' field of the request header (1004)",
            )
        if auth != f"Bearer {GOOD_KEY}" or (site is not None and site != state.minimax_key_site):
            # what the real API answered for a key from the other site (2026-12-04)
            return minimax_error(401, "authorized_error", "invalid api key (2049)")
        if state.minimax_mode == "plan_unsupported":
            return minimax_error(402, "insufficient_balance_error", "current plan does not support this model (2068)")
        if state.minimax_mode == "sensitive_prompt":
            return minimax_error(422, "unprocessable_entity_error", "input content failed safety check: prompt (1026)")
        if state.minimax_mode == "unsafe_output":
            return minimax_error(
                422,
                "unprocessable_entity_error",
                "all images failed",
                data=[{"error": {"code": "1027", "message": "output image failed content safety check"}}],
            )
        source = decode_data_uri(body["images"][0]["image_url"])
        width, height = (int(v) for v in body["size"].split("x"))
        png = edited_png(source, (width, height))
        item: dict[str, Any] = {"size": body["size"], "revised_prompt": "Edit image 1: " + body["prompt"]}
        if state.minimax_mode == "url" or body.get("response_format") != "b64_json":
            name = f"mm-{uuid.uuid4().hex}.png"
            state.results[name] = png
            item["url"] = f"{str(request.base_url).rstrip('/')}/results/{name}"
        else:
            item["b64_json"] = base64.b64encode(png).decode()
        return {  # same shape as a real 国内站 response (2026-12-04)
            "created": 1796381304,
            "data": [item],
            "output_format": "jpeg",
            "usage": {
                "generated_images": 1,
                "total_tokens": 9953,
                "input_tokens": 5835,
                "output_tokens": 4118,
                "input_tokens_details": {"text_tokens": 3337, "image_tokens": 2498},
                "output_tokens_details": {"image_tokens": 4118},
            },
            "request_id": uuid.uuid4().hex,
        }

    # ---------------------------------------------------------------- DashScope
    @app.post("/api/v1/services/aigc/multimodal-generation/generation")
    async def dashscope(request: Request):
        body = await request.json()
        state.received.append({"service": "dashscope", "headers": dict(request.headers), "body": body})
        request_id = str(uuid.uuid4())
        if state.dashscope_delay:
            import asyncio

            await asyncio.sleep(state.dashscope_delay)
        if request.headers.get("authorization") != f"Bearer {GOOD_KEY}":
            return JSONResponse(
                {"request_id": request_id, "code": "InvalidApiKey", "message": "Invalid API-key provided."},
                status_code=401,
            )
        if state.dashscope_mode == "moderation":
            return JSONResponse(
                {
                    "request_id": request_id,
                    "code": "DataInspectionFailed",
                    "message": "Input or output data may contain inappropriate content.",
                },
                status_code=400,
            )
        if state.dashscope_mode == "arrears":
            return JSONResponse(
                {
                    "request_id": request_id,
                    "code": "Arrearage",
                    "message": "Access denied, please make sure your account is in good standing.",
                },
                status_code=400,
            )
        content = body["input"]["messages"][0]["content"]
        image = decode_data_uri(next(item["image"] for item in content if "image" in item))
        width, height = (int(v) for v in body["parameters"]["size"].split("*"))
        name = f"{request_id}.png"
        state.results[name] = edited_png(image, (width, height))
        base = str(request.base_url).rstrip("/")
        return {
            "output": {
                "choices": [
                    {
                        "finish_reason": "stop",
                        "message": {"role": "assistant", "content": [{"image": f"{base}/results/{name}?Expires=1"}]},
                    }
                ]
            },
            "usage": {"width": width, "height": height, "image_count": 1},
            "request_id": request_id,
        }

    # ---------------------------------------------------------------- Gemini
    @app.post("/v1beta/models/{model_action}")
    async def gemini(model_action: str, request: Request):
        body = await request.json()
        state.received.append(
            {"service": "gemini", "path": model_action, "headers": dict(request.headers), "body": body}
        )
        if request.headers.get("x-goog-api-key") != GOOD_KEY or state.gemini_mode == "bad_key":
            return JSONResponse(
                {"error": {"code": 400, "message": "API key not valid. Please pass a valid API key.", "status": "INVALID_ARGUMENT"}},
                status_code=400,
            )
        if (body.get("generationConfig") or {}).get("responseMimeType") == "application/json":
            # a suggestion request from app/suggest.py
            text = state.gemini_suggest_text or json.dumps({"suggestions": [
                {"text": "把草地换成雪地", "keep_face": True},
                {"text": "去掉右边的自行车", "keep_face": True},
                {"text": "给她戴上一顶草帽", "keep_face": False},
                {"text": "改成胶片电影色调", "keep_face": False},
            ]}, ensure_ascii=False)
            return {"candidates": [{"content": {"parts": [{"text": text}]}, "finishReason": "STOP"}]}
        if state.gemini_mode == "quota":
            return JSONResponse(
                {"error": {"code": 429, "message": "You exceeded your current quota.", "status": "RESOURCE_EXHAUSTED"}},
                status_code=429,
            )
        if state.gemini_mode == "blocked_prompt":
            return {"promptFeedback": {"blockReason": "PROHIBITED_CONTENT"}}
        if state.gemini_mode == "image_safety":
            return {
                "candidates": [
                    {
                        "content": {"role": "model", "parts": [{"text": "I can't edit this image."}]},
                        "finishReason": "IMAGE_SAFETY",
                    }
                ]
            }
        parts = body["contents"][0]["parts"]
        blob = next(p["inline_data"] for p in parts if "inline_data" in p)
        image = Image.open(io.BytesIO(base64.b64decode(blob["data"])))
        size = state.gemini_output_size or image.size  # "matches the output to the input image size"
        out_parts: list[dict[str, Any]] = [{"text": "Here is the edited image."}]
        if state.gemini_mode == "thought_then_image":
            draft = base64.b64encode(edited_png(Image.new("RGB", (64, 64), "red"), (64, 64))).decode()
            out_parts.insert(0, {"inlineData": {"mimeType": "image/png", "data": draft}, "thought": True})
        final = base64.b64encode(edited_png(image, size)).decode()
        out_parts.append({"inlineData": {"mimeType": "image/png", "data": final}})
        return {"candidates": [{"content": {"role": "model", "parts": out_parts}, "finishReason": "STOP"}]}

    return app


# -------------------------------------------------------------------- fal
class FakeFalHandle:
    def __init__(self, client: "FakeFalClient", arguments: dict[str, Any]) -> None:
        self.client = client
        self.arguments = arguments
        self.cancelled = False

    async def iter_events(self, *, with_logs: bool = False, interval: float = 0.1):
        import asyncio

        import fal_client

        yield fal_client.Queued(position=2)
        await asyncio.sleep(0.01)
        yield fal_client.Queued(position=0)
        for _ in range(self.client.in_progress_events):
            await asyncio.sleep(self.client.event_delay)
            yield fal_client.InProgress(logs=None)
        if self.client.mode == "error":
            yield fal_client.Completed(logs=None, metrics={}, error="CUDA out of memory", error_type="runner_error")
            return
        yield fal_client.Completed(logs=None, metrics={"inference_time": 1.2})

    async def get(self, *, interval: float = 0.1) -> dict[str, Any]:
        key = "image_urls" if "image_urls" in self.arguments else "image_url"
        url = self.arguments[key][0] if key == "image_urls" else self.arguments[key]
        source = Image.open(io.BytesIO(self.client.uploads[url]))
        size = self.arguments.get("image_size") or {"width": source.width, "height": source.height}
        name = f"fal-{uuid.uuid4().hex}.png"
        self.client.state.results[name] = edited_png(source, (size["width"], size["height"]))
        return {
            "images": [
                {
                    "url": f"{self.client.base_url}/results/{name}",
                    "width": size["width"],
                    "height": size["height"],
                    "content_type": "image/png",
                }
            ],
            "seed": self.arguments.get("seed"),
            "has_nsfw_concepts": [self.client.mode == "nsfw"],
            "prompt": self.arguments["prompt"],
        }

    async def cancel(self) -> None:
        self.cancelled = True


class FakeFalClient:
    def __init__(self, state: CloudState, base_url: str, mode: str = "ok") -> None:
        self.state = state
        self.base_url = base_url
        self.mode = mode  # "ok" | "nsfw" | "error" | "slow"
        self.uploads: dict[str, bytes] = {}
        self.submitted: list[tuple[str, dict[str, Any]]] = []
        self.handles: list[FakeFalHandle] = []
        self.in_progress_events = 3
        self.event_delay = 0.05

    async def upload(self, data: bytes, content_type: str, file_name: str | None = None) -> str:
        url = f"https://v3.fal.media/files/fake/{uuid.uuid4().hex}_{file_name}"
        self.uploads[url] = data
        return url

    async def submit(self, application: str, arguments: dict[str, Any]) -> FakeFalHandle:
        self.submitted.append((application, arguments))
        handle = FakeFalHandle(self, arguments)
        self.handles.append(handle)
        return handle
