"""Relay edits to a running ComfyUI through its HTTP + websocket API.

Recommended for the RTX 5070 Laptop (8 GB): ComfyUI handles GGUF weights and
offloading to system RAM. Build and test the workflow in ComfyUI first, export
it with "Export (API)", and point COMFY_WORKFLOW at the file.
"""

from __future__ import annotations

import asyncio
import io
import json
import logging
import time
import uuid
from pathlib import Path
from typing import Any

import httpx
from PIL import Image

from .base import EngineError, ProgressFn
from .comfy_workflow import WorkflowError, prepare_workflow, validate_api_format

log = logging.getLogger(__name__)


class ComfyUIEngine:
    name = "comfyui"
    label = "本机 ComfyUI"
    remote = False
    supports_seed = True

    def __init__(
        self,
        base_url: str,
        workflow_path: Path,
        timeout: float = 900.0,
        image_node: str = "",
        prompt_node: str = "",
    ) -> None:
        self.base_url = base_url.rstrip("/")
        self.workflow_path = workflow_path
        self.timeout = timeout
        self.image_node = image_node
        self.prompt_node = prompt_node
        self.workflow: dict | None = None
        self.workflow_error: str | None = None
        self.client: httpx.AsyncClient | None = None

    # ------------------------------------------------------------------ setup
    async def startup(self) -> None:
        self.client = httpx.AsyncClient(base_url=self.base_url, timeout=httpx.Timeout(60.0, connect=5.0))
        self._load_workflow()

    async def shutdown(self) -> None:
        if self.client is not None:
            await self.client.aclose()

    def _load_workflow(self) -> None:
        try:
            data = json.loads(self.workflow_path.read_text(encoding="utf-8"))
            self.workflow = validate_api_format(data)
            # Dry run so a bad workflow is reported at startup, not on the first edit.
            prepare_workflow(
                self.workflow,
                image_name="check.png",
                prompt="check",
                seed=0,
                image_node=self.image_node,
                prompt_node=self.prompt_node,
            )
            self.workflow_error = None
        except FileNotFoundError:
            self.workflow = None
            self.workflow_error = f"找不到工作流文件 {self.workflow_path}（见 backend/workflows/README.md）"
        except (json.JSONDecodeError, WorkflowError) as exc:
            self.workflow = None
            self.workflow_error = f"工作流文件有问题：{exc}"

    async def health(self) -> dict[str, Any]:
        if self.workflow is None:
            self._load_workflow()  # allow fixing the file without restarting
        if self.workflow is None:
            return {"ready": False, "detail": self.workflow_error or "工作流未加载"}
        assert self.client is not None
        try:
            resp = await self.client.get("/system_stats", timeout=3.0)
            resp.raise_for_status()
            stats = resp.json()
        except Exception:
            return {"ready": False, "detail": f"连不上 ComfyUI（{self.base_url}），请先启动 ComfyUI"}
        device = ""
        devices = stats.get("devices") or []
        if devices:
            d = devices[0]
            vram = d.get("vram_total")
            device = d.get("name", "")
            if isinstance(vram, (int, float)) and vram > 0:
                device += f"，显存 {vram / 1024**3:.0f} GB"
        return {"ready": True, "detail": f"ComfyUI 已连接 {device}".strip()}

    # ------------------------------------------------------------------- edit
    async def edit(self, image: Image.Image, prompt: str, seed: int, progress: ProgressFn) -> Image.Image:
        if self.workflow is None:
            self._load_workflow()
        if self.workflow is None:
            raise EngineError(self.workflow_error or "工作流未加载")
        assert self.client is not None

        progress(0.02, "上传图片到 ComfyUI")
        image_name = await self._upload(image)
        try:
            prepared = prepare_workflow(
                self.workflow,
                image_name=image_name,
                prompt=prompt,
                seed=seed,
                image_node=self.image_node,
                prompt_node=self.prompt_node,
            )
        except WorkflowError as exc:
            raise EngineError(str(exc)) from exc

        # Connect the websocket *before* queueing: ComfyUI drops progress
        # messages for a client id that is not connected yet.
        client_id = uuid.uuid4().hex
        ws = await self._open_ws(client_id)
        listener: asyncio.Task | None = None
        done = asyncio.Event()
        try:
            prompt_id = await self._queue(prepared.workflow, client_id)
            progress(0.06, "已排队，等待 ComfyUI 执行")
            if ws is not None:
                listener = asyncio.create_task(self._listen_progress(ws, prompt_id, progress, done))
            entry = await self._wait_for_history(prompt_id, done)
        finally:
            if listener is not None:
                listener.cancel()
            if ws is not None:
                await _close_quietly(ws)

        progress(0.97, "下载结果")
        return await self._download_output(entry, prepared.output_nodes)

    async def _upload(self, image: Image.Image) -> str:
        buf = io.BytesIO()
        image.save(buf, format="PNG")
        filename = f"aipitu_{uuid.uuid4().hex[:12]}.png"
        try:
            resp = await self.client.post(
                "/upload/image",
                files={"image": (filename, buf.getvalue(), "image/png")},
                data={"overwrite": "true", "type": "input"},
            )
            resp.raise_for_status()
        except httpx.HTTPError as exc:
            raise EngineError(f"上传图片到 ComfyUI 失败：{exc}") from exc
        info = resp.json()
        name = info.get("name", filename)
        sub = info.get("subfolder") or ""
        return f"{sub}/{name}" if sub else name

    async def _queue(self, workflow: dict, client_id: str) -> str:
        try:
            resp = await self.client.post("/prompt", json={"prompt": workflow, "client_id": client_id})
        except httpx.HTTPError as exc:
            raise EngineError(f"提交任务到 ComfyUI 失败：{exc}") from exc
        if resp.status_code != 200:
            raise EngineError("ComfyUI 拒绝了工作流：" + _summarize_prompt_error(resp))
        return resp.json()["prompt_id"]

    async def _wait_for_history(self, prompt_id: str, done: asyncio.Event) -> dict:
        deadline = time.monotonic() + self.timeout
        while time.monotonic() < deadline:
            try:
                resp = await self.client.get(f"/history/{prompt_id}", timeout=10.0)
                resp.raise_for_status()
                data = resp.json()
            except httpx.HTTPError:
                data = {}
            entry = data.get(prompt_id)
            if entry:
                status = entry.get("status") or {}
                if status.get("status_str") == "error":
                    raise EngineError("ComfyUI 执行出错：" + _summarize_execution_error(status))
                if status.get("completed", True) and entry.get("outputs"):
                    return entry
            # Wake up early when the websocket reports that execution finished.
            try:
                await asyncio.wait_for(done.wait(), timeout=1.0)
            except asyncio.TimeoutError:
                pass
        raise EngineError(f"等待 ComfyUI 超时（{self.timeout:.0f} 秒）")

    async def _download_output(self, entry: dict, output_nodes: list[str]) -> Image.Image:
        outputs = entry.get("outputs", {})
        ordered = [n for n in output_nodes if n in outputs] + [n for n in outputs if n not in output_nodes]
        for node_id in ordered:
            for img in outputs[node_id].get("images", []):
                params = {
                    "filename": img["filename"],
                    "subfolder": img.get("subfolder", ""),
                    "type": img.get("type", "output"),
                }
                resp = await self.client.get("/view", params=params)
                if resp.status_code == 200:
                    return Image.open(io.BytesIO(resp.content)).convert("RGB")
        raise EngineError("ComfyUI 没有返回图片，检查工作流里是否有 SaveImage 节点")

    async def _open_ws(self, client_id: str):
        """Best effort: without the websocket we only lose the progress bar."""
        try:
            import websockets
        except ImportError:
            return None
        ws_url = self.base_url.replace("http://", "ws://", 1).replace("https://", "wss://", 1)
        try:
            return await asyncio.wait_for(
                websockets.connect(f"{ws_url}/ws?clientId={client_id}", max_size=None), timeout=5.0
            )
        except Exception as exc:
            log.info("ComfyUI websocket unavailable, continuing without progress: %s", exc)
            return None

    async def _listen_progress(self, ws, prompt_id: str, progress: ProgressFn, done: asyncio.Event) -> None:
        try:
            async for message in ws:
                if not isinstance(message, str):
                    continue  # binary latent previews
                msg = json.loads(message)
                data = msg.get("data") or {}
                if data.get("prompt_id") not in (None, prompt_id):
                    continue
                kind = msg.get("type")
                if kind == "progress" and data.get("max"):
                    value, total = int(data.get("value", 0)), int(data["max"])
                    progress(0.1 + 0.85 * value / total, f"采样 {value}/{total}")
                elif kind == "executing":
                    if data.get("node") is None and data.get("prompt_id") == prompt_id:
                        done.set()
                        return
                    progress(-1.0, "ComfyUI 正在执行")
                elif kind in ("execution_error", "execution_interrupted"):
                    done.set()
                    return
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # progress is optional
            log.debug("progress websocket closed: %s", exc)


async def _close_quietly(ws) -> None:
    try:
        await ws.close()
    except Exception:
        pass


def _summarize_prompt_error(resp: httpx.Response) -> str:
    try:
        body = resp.json()
    except ValueError:
        return resp.text[:300]
    parts = []
    err = body.get("error") or {}
    if err.get("message"):
        parts.append(err["message"])
    for node_id, info in (body.get("node_errors") or {}).items():
        for e in info.get("errors", [])[:2]:
            parts.append(f"节点 {node_id}（{info.get('class_type', '')}）：{e.get('message', '')} {e.get('details', '')}".strip())
    return "；".join(parts)[:600] or f"HTTP {resp.status_code}"


def _summarize_execution_error(status: dict) -> str:
    for event, data in status.get("messages") or []:
        if event == "execution_error":
            node = data.get("node_type") or data.get("node_id") or "?"
            return f"{node}：{data.get('exception_message', '').strip()}"[:600]
    return "未知错误"
