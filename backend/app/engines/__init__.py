from __future__ import annotations

import json

from ..config import Settings
from .base import EditEngine, EngineError, ProgressFn, engine_info, engine_models, match_aspect, output_size

ENGINES = "mock / comfyui / diffusers / dashscope / fal / gemini / minimax"
CLOUD_ENGINES = ("minimax", "gemini", "dashscope", "fal")


def create_engine_by_name(name: str, settings: Settings) -> EditEngine:
    name = name.strip().lower()
    if name == "mock":
        from .mock import MockEngine

        return MockEngine(seconds=settings.mock_seconds)
    if name == "comfyui":
        from .comfyui import ComfyUIEngine

        return ComfyUIEngine(
            base_url=settings.comfy_url,
            workflow_path=settings.comfy_workflow,
            timeout=settings.comfy_timeout,
            image_node=settings.comfy_image_node,
            prompt_node=settings.comfy_prompt_node,
        )
    if name == "diffusers":
        from .diffusers_engine import DiffusersEngine

        return DiffusersEngine(
            model_id=settings.model_id,
            lora_repo=settings.lora_repo,
            lora_file=settings.lora_file,
            steps=settings.steps,
            true_cfg=settings.true_cfg,
            offload=settings.offload,
            device=settings.device,
        )
    if name == "dashscope":
        from .dashscope import DashScopeEngine

        return DashScopeEngine(
            api_key=settings.dashscope_api_key,
            model=settings.dashscope_model,
            base_url=settings.dashscope_base_url,
            resolution=settings.cloud_resolution,
            prompt_extend=settings.dashscope_prompt_extend,
            timeout=settings.cloud_timeout,
        )
    if name == "fal":
        from .fal_engine import FalEngine

        try:
            extra = json.loads(settings.fal_extra_args) if settings.fal_extra_args else {}
        except json.JSONDecodeError as exc:
            raise ValueError(f"FAL_EXTRA_ARGS 不是合法的 JSON：{exc}") from exc
        return FalEngine(
            key=settings.fal_key,
            model=settings.fal_model,
            resolution=settings.cloud_resolution,
            timeout=settings.cloud_timeout,
            image_field=settings.fal_image_field,
            extra_args=extra,
        )
    if name == "gemini":
        from .gemini import GeminiEngine

        return GeminiEngine(
            api_key=settings.gemini_api_key,
            model=settings.gemini_model,
            base_url=settings.gemini_base_url,
            resolution=settings.cloud_resolution,
            timeout=settings.cloud_timeout,
        )
    if name == "minimax":
        from .minimax import MiniMaxEngine

        return MiniMaxEngine(
            api_key=settings.minimax_api_key,
            model=settings.minimax_model,
            base_url=settings.minimax_base_url,
            resolution=settings.cloud_resolution,
            timeout=settings.cloud_timeout,
        )
    raise ValueError(f"未知的 ENGINE={name!r}，可选 {ENGINES}")


def create_engine(settings: Settings) -> EditEngine:
    return create_engine_by_name(settings.engine, settings)


def _has_cloud_key(name: str, settings: Settings) -> bool:
    return {
        "minimax": bool(settings.minimax_api_key),
        "gemini": bool(settings.gemini_api_key),
        "dashscope": bool(settings.dashscope_api_key),
        "fal": bool(settings.fal_key),
    }.get(name, False)


def create_engines(settings: Settings) -> tuple[str, dict[str, EditEngine]]:
    """Build the default engine plus any configured extra or keyed cloud engines."""
    names: list[str] = [settings.engine]
    for extra in settings.extra_engines:
        if extra and extra not in names:
            names.append(extra)
    # When using a cloud engine, also expose sibling cloud engines that have keys configured.
    if settings.engine in CLOUD_ENGINES:
        for sibling in CLOUD_ENGINES:
            if sibling not in names and _has_cloud_key(sibling, settings):
                names.append(sibling)
    engines = {name: create_engine_by_name(name, settings) for name in names}
    return settings.engine, engines


__all__ = [
    "EditEngine",
    "EngineError",
    "ProgressFn",
    "create_engine",
    "create_engine_by_name",
    "create_engines",
    "engine_info",
    "engine_models",
    "match_aspect",
    "output_size",
]
