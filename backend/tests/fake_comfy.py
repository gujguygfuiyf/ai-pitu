"""A tiny stand-in for ComfyUI's HTTP + websocket API, for tests only.

It checks what a real ComfyUI would reject (dangling links, a LoadImage
pointing at a file that was never uploaded), then "runs" the graph by sending
progress over the websocket and writing a history entry with one output image.
"""

from __future__ import annotations

import asyncio
import io
import uuid

from fastapi import FastAPI, File, Form, Request, UploadFile, WebSocket, WebSocketDisconnect
from fastapi.responses import JSONResponse, Response
from PIL import Image


def is_link(v):
    return isinstance(v, list) and len(v) == 2 and isinstance(v[1], int)


def create_fake_comfy(fail_with: str | None = None, step_delay: float = 0.05) -> FastAPI:
    app = FastAPI()
    app.state.uploads = {}
    app.state.outputs = {}
    app.state.history = {}
    app.state.sockets = {}
    app.state.received = []

    @app.get("/system_stats")
    async def system_stats():
        return {"devices": [{"name": "cuda:0 NVIDIA GeForce RTX 5070 Laptop GPU", "vram_total": 8 * 1024**3}]}

    @app.post("/upload/image")
    async def upload(image: UploadFile = File(...), overwrite: str = Form("false"), type: str = Form("input")):
        app.state.uploads[image.filename] = await image.read()
        return {"name": image.filename, "subfolder": "", "type": "input"}

    @app.websocket("/ws")
    async def ws(websocket: WebSocket):
        await websocket.accept()
        client_id = websocket.query_params.get("clientId", "")
        app.state.sockets[client_id] = websocket
        await websocket.send_json({"type": "status", "data": {"status": {"exec_info": {"queue_remaining": 0}}}})
        try:
            while True:
                await websocket.receive_text()
        except WebSocketDisconnect:
            app.state.sockets.pop(client_id, None)

    @app.post("/prompt")
    async def prompt(request: Request):
        body = await request.json()
        wf = body["prompt"]
        node_errors = {}
        for node_id, node in wf.items():
            for key, value in node["inputs"].items():
                if is_link(value) and str(value[0]) not in wf:
                    node_errors[node_id] = {
                        "class_type": node["class_type"],
                        "errors": [{"message": "Missing node", "details": f"{key} -> {value[0]}"}],
                    }
            if node["class_type"] == "LoadImage" and node["inputs"]["image"] not in app.state.uploads:
                node_errors[node_id] = {
                    "class_type": "LoadImage",
                    "errors": [{"message": "Invalid image file", "details": f"image: {node['inputs']['image']}"}],
                }
        if node_errors:
            return JSONResponse(
                {"error": {"type": "prompt_outputs_failed_validation", "message": "Prompt outputs failed validation"},
                 "node_errors": node_errors},
                status_code=400,
            )
        prompt_id = str(uuid.uuid4())
        app.state.received.append(wf)
        asyncio.create_task(run(prompt_id, wf, body.get("client_id", "")))
        return {"prompt_id": prompt_id, "number": len(app.state.received), "node_errors": {}}

    async def run(prompt_id: str, wf: dict, client_id: str):
        sock = app.state.sockets.get(client_id)
        for step in range(1, 5):
            await asyncio.sleep(step_delay)
            if sock:
                await sock.send_json(
                    {"type": "progress", "data": {"value": step, "max": 4, "prompt_id": prompt_id, "node": "170:169"}}
                )
                await sock.send_bytes(b"\x00\x00\x00\x01preview")
        if fail_with:
            app.state.history[prompt_id] = {
                "outputs": {},
                "status": {
                    "status_str": "error",
                    "completed": False,
                    "messages": [["execution_error", {"node_type": "KSampler", "exception_message": fail_with}]],
                },
            }
        else:
            load = next(n for n in wf.values() if n["class_type"] == "LoadImage")
            src = Image.open(io.BytesIO(app.state.uploads[load["inputs"]["image"]])).convert("RGB")
            out = src.resize((1024, 768)).point(lambda v: 255 - v)  # "edited": inverted
            buf = io.BytesIO()
            out.save(buf, format="PNG")
            name = f"Qwen_Edit_{prompt_id[:8]}.png"
            app.state.outputs[name] = buf.getvalue()
            save_id = next(nid for nid, n in wf.items() if n["class_type"] == "SaveImage")
            app.state.history[prompt_id] = {
                "outputs": {save_id: {"images": [{"filename": name, "subfolder": "", "type": "output"}]}},
                "status": {"status_str": "success", "completed": True, "messages": []},
            }
        if sock:
            await sock.send_json({"type": "executing", "data": {"node": None, "prompt_id": prompt_id}})

    @app.get("/history/{prompt_id}")
    async def history(prompt_id: str):
        entry = app.state.history.get(prompt_id)
        return {prompt_id: entry} if entry else {}

    @app.get("/view")
    async def view(filename: str, subfolder: str = "", type: str = "output"):
        data = app.state.outputs.get(filename)
        if data is None:
            return Response(status_code=404)
        return Response(content=data, media_type="image/png")

    return app
