"""Run Qwen-Image-Edit-2511 directly with diffusers.

Meant for a rented big GPU (A100 40/80 GB). The bf16 weights are about 58 GB
(20B transformer + 7B text encoder), so an 8 GB laptop GPU should use the
ComfyUI engine with GGUF weights instead.

DIFFUSERS_PRESET=lightning (default): 4 steps, CFG 1, lightx2v Lightning LoRA,
with the scheduler settings from the Qwen-Image-Lightning repo.
DIFFUSERS_PRESET=full: the official 40 steps, CFG 4.
"""

from __future__ import annotations

import asyncio
import logging
import math
import threading
import time
from typing import Any

from PIL import Image

from .base import EngineError, ProgressFn

log = logging.getLogger(__name__)

# From ModelTC/Qwen-Image-Lightning generate_with_diffusers.py ("We use shift=3 in distillation").
LIGHTNING_SCHEDULER_CONFIG = {
    "base_image_seq_len": 256,
    "base_shift": math.log(3),
    "invert_sigmas": False,
    "max_image_seq_len": 8192,
    "max_shift": math.log(3),
    "num_train_timesteps": 1000,
    "shift": 1.0,
    "shift_terminal": None,
    "stochastic_sampling": False,
    "time_shift_type": "exponential",
    "use_beta_sigmas": False,
    "use_dynamic_shifting": True,
    "use_exponential_sigmas": False,
    "use_karras_sigmas": False,
}


class DiffusersEngine:
    name = "diffusers"
    label = "diffusers（自己的显卡）"
    remote = False
    supports_seed = True

    def __init__(
        self,
        model_id: str,
        lora_repo: str = "",
        lora_file: str = "",
        steps: int = 4,
        true_cfg: float = 1.0,
        offload: str = "model",
        device: str = "cuda",
    ) -> None:
        self.model_id = model_id
        self.lora_repo = lora_repo
        self.lora_file = lora_file
        self.steps = steps
        self.true_cfg = true_cfg
        self.offload = offload
        self.device = device
        self.pipe = None
        self.state = "idle"
        self.error = ""
        self.load_seconds = 0.0
        self._load_task: asyncio.Task | None = None
        self._run_lock = threading.Lock()

    async def startup(self) -> None:
        self.state = "loading"
        self._load_task = asyncio.create_task(asyncio.to_thread(self._load))

    async def shutdown(self) -> None:
        self.pipe = None

    def _load(self) -> None:
        start = time.monotonic()
        try:
            import torch
            from diffusers import FlowMatchEulerDiscreteScheduler, QwenImageEditPlusPipeline

            kwargs: dict[str, Any] = {"torch_dtype": torch.bfloat16}
            if self.lora_repo:
                kwargs["scheduler"] = FlowMatchEulerDiscreteScheduler.from_config(LIGHTNING_SCHEDULER_CONFIG)
            pipe = QwenImageEditPlusPipeline.from_pretrained(self.model_id, **kwargs)
            if self.lora_repo:
                pipe.load_lora_weights(self.lora_repo, weight_name=self.lora_file or None)
                pipe.fuse_lora()
            if self.offload == "sequential":
                pipe.enable_sequential_cpu_offload()
            elif self.offload == "model":
                pipe.enable_model_cpu_offload()
            else:
                pipe.to(self.device)
            pipe.set_progress_bar_config(disable=True)
            self.pipe = pipe
            self.state = "ready"
        except Exception as exc:  # surface the reason in /api/health
            log.exception("failed to load diffusers pipeline")
            self.state = "error"
            self.error = f"{type(exc).__name__}: {exc}"
        finally:
            self.load_seconds = time.monotonic() - start

    async def health(self) -> dict[str, Any]:
        mode = f"{self.steps} 步，CFG {self.true_cfg:g}" + ("，Lightning LoRA" if self.lora_repo else "")
        if self.state == "ready":
            return {"ready": True, "detail": f"{self.model_id} 已加载（{mode}）"}
        if self.state == "error":
            return {"ready": False, "detail": f"模型加载失败：{self.error[:300]}"}
        return {"ready": False, "detail": f"正在加载 {self.model_id}（首次需要下载约 58 GB）"}

    async def edit(self, image: Image.Image, prompt: str, seed: int, progress: ProgressFn) -> Image.Image:
        if self.state == "loading" and self._load_task is not None:
            progress(0.0, "模型还在加载，加载完会自动开始")
            await self._load_task
        if self.state != "ready":
            raise EngineError(f"模型不可用：{self.error or self.state}")
        return await asyncio.to_thread(self._run, image, prompt, seed, progress)

    def _run(self, image: Image.Image, prompt: str, seed: int, progress: ProgressFn) -> Image.Image:
        import torch

        steps = self.steps

        def on_step_end(pipe, step, timestep, callback_kwargs):
            progress((step + 1) / steps, f"去噪 {step + 1}/{steps}")
            return callback_kwargs

        with self._run_lock, torch.inference_mode():
            result = self.pipe(
                image=[image],
                prompt=prompt,
                negative_prompt=" ",
                true_cfg_scale=self.true_cfg,
                guidance_scale=1.0,
                num_inference_steps=steps,
                generator=torch.Generator(device="cpu").manual_seed(seed),
                callback_on_step_end=on_step_end,
            )
        return result.images[0]
