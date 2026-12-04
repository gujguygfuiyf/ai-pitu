"""AI P图 backend: one-sentence image editing jobs.

Run:  uvicorn app.main:app --host 127.0.0.1 --port 8765   (from the backend folder)
"""

from __future__ import annotations

import io
import logging
import random
from contextlib import asynccontextmanager
from dataclasses import replace

from fastapi import FastAPI, File, Form, HTTPException, UploadFile
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps, UnidentifiedImageError

from .config import Settings, load_settings
from .engines import create_engines, engine_info, engine_models
from .jobs import JobManager
from .suggest import Suggester, with_identity_guard

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(name)s: %(message)s")

MAX_PROMPT_CHARS = 500
Image.MAX_IMAGE_PIXELS = 80_000_000  # refuse decompression bombs


def decode_image(data: bytes, max_side: int) -> Image.Image:
    try:
        img = Image.open(io.BytesIO(data))
        img = ImageOps.exif_transpose(img)
        img = img.convert("RGB")
    except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
        raise HTTPException(status_code=400, detail="无法读取这张图片，请换 JPG 或 PNG") from exc
    if max(img.size) > max_side:
        img.thumbnail((max_side, max_side), Image.LANCZOS)
    return img


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or load_settings()
    default_engine_id, engines = create_engines(settings)
    primary = engines[default_engine_id]
    jobs = JobManager(engines, default_engine=default_engine_id)
    suggester = Suggester(settings.gemini_api_key, settings.gemini_suggest_model, settings.gemini_base_url)

    @asynccontextmanager
    async def lifespan(app: FastAPI):
        for eng in engines.values():
            await eng.startup()
        await suggester.startup()
        await jobs.start()
        logging.getLogger("aipitu").info(
            "engines=%s default=%s ready on port %s", list(engines.keys()), default_engine_id, settings.port
        )
        yield
        await jobs.stop()
        await suggester.shutdown()
        for eng in engines.values():
            await eng.shutdown()

    app = FastAPI(title="AI P图 Demo API", lifespan=lifespan)
    app.state.settings = settings
    app.state.jobs = jobs
    app.state.engines = engines
    app.add_middleware(
        CORSMiddleware,
        allow_origins=list(settings.cors_origins),
        allow_methods=["GET", "POST"],
        allow_headers=["*"],
    )

    @app.get("/api/health")
    async def health():
        entries = []
        primary_health = None
        for eng_id, eng in engines.items():
            info = await eng.health()
            default_model, models = engine_models(eng)
            entry = {
                "id": eng_id,
                "name": eng.name,
                "model": default_model,
                "models": models,
                **engine_info(eng),
                **info,
            }
            entries.append(entry)
            if eng_id == default_engine_id:
                primary_health = info
        assert primary_health is not None
        return {
            "ok": True,
            "engine": primary.name,
            "default_engine": default_engine_id,
            "pending": jobs.pending(),
            "engines": entries,
            **engine_info(primary),
            **primary_health,
        }

    @app.post("/api/edit")
    async def submit_edit(
        image: UploadFile = File(...),
        prompt: str = Form(...),
        seed: int | None = Form(None),
        engine: str | None = Form(None),
        model: str | None = Form(None),
        has_face: bool = Form(False),
    ):
        prompt = prompt.strip()
        if not prompt:
            raise HTTPException(status_code=400, detail="请输入修改指令")
        if len(prompt) > MAX_PROMPT_CHARS:
            raise HTTPException(status_code=400, detail=f"指令太长（最多 {MAX_PROMPT_CHARS} 字）")
        chosen_engine = (engine or default_engine_id).strip().lower()
        if chosen_engine not in engines:
            raise HTTPException(status_code=400, detail=f"未知的改图模型引擎：{chosen_engine}")
        data = await image.read(settings.max_upload_mb * 1024 * 1024 + 1)
        if len(data) > settings.max_upload_mb * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"图片超过 {settings.max_upload_mb} MB")
        img = decode_image(data, settings.max_side)
        if seed is None or seed < 0:
            seed = random.randint(0, 2**31 - 1)
        job = jobs.submit(img, with_identity_guard(prompt, has_face), seed, engine=chosen_engine, model=model)
        return jobs.public(job)

    @app.post("/api/suggest")
    async def suggest(image: UploadFile = File(...)):
        data = await image.read(settings.max_upload_mb * 1024 * 1024 + 1)
        if len(data) > settings.max_upload_mb * 1024 * 1024:
            raise HTTPException(status_code=413, detail=f"图片超过 {settings.max_upload_mb} MB")
        return await suggester.suggest(decode_image(data, 1024))

    @app.get("/api/jobs/{job_id}")
    async def job_status(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="任务不存在（后端可能重启过）")
        return jobs.public(job)

    @app.get("/api/jobs/{job_id}/result")
    async def job_result(job_id: str):
        job = jobs.get(job_id)
        if job is None:
            raise HTTPException(status_code=404, detail="任务不存在")
        if job.status != "done" or job.result_png is None:
            raise HTTPException(status_code=409, detail="结果还没生成")
        return Response(content=job.result_png, media_type="image/png", headers={"Cache-Control": "no-store"})

    # Serve the built frontend (npm run build) from the same port when it exists.
    if settings.frontend_dist.is_dir() and (settings.frontend_dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=settings.frontend_dist, html=True), name="frontend")

    return app


def create_test_app(**overrides) -> FastAPI:
    overrides.setdefault("extra_engines", ())
    return create_app(replace(load_settings(), **overrides))


app = create_app()
