"""In-memory job queue. One worker: one GPU runs one edit at a time, and the
UI only ever has one edit in flight anyway."""

from __future__ import annotations

import asyncio
import inspect
import io
import logging
import time
import uuid
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass, field

from PIL import Image

from .engines import EditEngine, EngineError, match_aspect

log = logging.getLogger(__name__)


@dataclass
class Job:
    id: str
    prompt: str
    seed: int
    image: Image.Image | None
    engine: str = ""
    model: str | None = None
    refs: list[Image.Image] = field(default_factory=list)
    account_id: str = ""
    charged: bool = False
    refunded: bool = False
    status: str = "queued"  # queued | running | done | error
    progress: float = 0.0
    message: str = "排队中"
    error: str = ""
    result_png: bytes | None = None
    result_size: tuple[int, int] | None = None
    created_at: float = field(default_factory=time.time)
    started_at: float | None = None
    finished_at: float | None = None

    def public(self, position: int, show_seed: bool = True) -> dict:
        now = time.time()
        data = {
            "job_id": self.id,
            "engine": self.engine,
            "model": self.model,
            "status": self.status,
            "progress": round(self.progress, 4),
            "message": self.message,
            "position": position,
            "seed": self.seed if show_seed else None,
            "elapsed": round((self.finished_at or now) - (self.started_at or now), 1),
        }
        if self.status == "error":
            data["error"] = self.error
            if self.refunded:
                data["refunded"] = True
        if self.status == "done" and self.result_size:
            data["result_url"] = f"/api/jobs/{self.id}/result"
            data["width"], data["height"] = self.result_size
        return data


class JobManager:
    def __init__(
        self,
        engines: EditEngine | dict[str, EditEngine],
        default_engine: str | None = None,
        keep: int = 30,
        on_error: Callable[[Job], bool] | None = None,
    ) -> None:
        if isinstance(engines, dict):
            self.engines = engines
            self.default_engine = default_engine or next(iter(engines))
        else:
            self.engines = {engines.name: engines}
            self.default_engine = default_engine or engines.name
        self.engine = self.engines[self.default_engine]
        self.keep = keep
        self._on_error = on_error
        self.jobs: OrderedDict[str, Job] = OrderedDict()
        self.queue: asyncio.Queue[Job] = asyncio.Queue()
        self._worker: asyncio.Task | None = None

    async def start(self) -> None:
        self._worker = asyncio.create_task(self._run())

    async def stop(self) -> None:
        if self._worker:
            self._worker.cancel()
            try:
                await self._worker
            except asyncio.CancelledError:
                pass

    def submit(
        self,
        image: Image.Image,
        prompt: str,
        seed: int,
        engine: str | None = None,
        model: str | None = None,
        refs: list[Image.Image] | None = None,
        *,
        job_id: str | None = None,
        account_id: str = "",
        charged: bool = False,
    ) -> Job:
        engine_id = (engine or self.default_engine).strip().lower()
        if engine_id not in self.engines:
            raise KeyError(engine_id)
        chosen_model = (model or "").strip() or None
        job = Job(
            id=job_id or uuid.uuid4().hex,
            prompt=prompt,
            seed=seed,
            image=image,
            engine=engine_id,
            model=chosen_model,
            refs=list(refs or []),
            account_id=account_id,
            charged=charged,
        )
        self.jobs[job.id] = job
        self.queue.put_nowait(job)
        self._prune()
        return job

    def get(self, job_id: str) -> Job | None:
        return self.jobs.get(job_id)

    def public(self, job: Job) -> dict:
        target = self.engines.get(job.engine, self.engine)
        # A seed only means something when the engine can reproduce a result from it.
        return job.public(self.position(job), show_seed=bool(getattr(target, "supports_seed", True)))

    def position(self, job: Job) -> int:
        """0 = running or finished, 1 = next in line, ..."""
        if job.status != "queued":
            return 0
        waiting = [j for j in self.jobs.values() if j.status == "queued"]
        running = any(j.status == "running" for j in self.jobs.values())
        return waiting.index(job) + (1 if running else 0)

    def pending(self) -> int:
        return sum(1 for j in self.jobs.values() if j.status in ("queued", "running"))

    def _prune(self) -> None:
        finished = [j for j in self.jobs.values() if j.status in ("done", "error")]
        for job in finished[: max(0, len(finished) - self.keep)]:
            self.jobs.pop(job.id, None)

    async def _run(self) -> None:
        while True:
            job = await self.queue.get()
            try:
                await self._process(job)
            finally:
                self.queue.task_done()

    async def _process(self, job: Job) -> None:
        job.status = "running"
        job.started_at = time.time()
        job.message = "开始处理"

        def progress(fraction: float, message: str) -> None:
            if fraction >= 0:
                job.progress = max(job.progress, min(1.0, fraction))
            if message:
                job.message = message

        try:
            assert job.image is not None
            width, height = job.image.size
            target = self.engines.get(job.engine, self.engine)
            params = inspect.signature(target.edit).parameters
            extra: dict = {}
            if job.model and "model" in params:
                extra["model"] = job.model
            if job.refs and "refs" in params:
                extra["refs"] = job.refs
            result = await target.edit(job.image, job.prompt, job.seed, progress, **extra)
            result = match_aspect(result, width, height)
            buf = io.BytesIO()
            result.convert("RGB").save(buf, format="PNG")
            job.result_png = buf.getvalue()
            job.result_size = result.size
            job.status = "done"
            job.progress = 1.0
            job.message = "完成"
        except EngineError as exc:
            job.status, job.error, job.message = "error", str(exc), "失败"
        except Exception as exc:  # unexpected: keep the server alive, show the reason
            log.exception("edit job %s failed", job.id)
            job.status, job.error, job.message = "error", f"{type(exc).__name__}: {exc}", "失败"
        finally:
            if job.status == "error" and job.charged and self._on_error is not None:
                try:
                    job.refunded = bool(self._on_error(job))
                except Exception:
                    log.exception("failed to refund credit for job %s", job.id)
            job.finished_at = time.time()
            job.image = None  # free memory
            job.refs = []
