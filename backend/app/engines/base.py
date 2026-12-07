from __future__ import annotations

import math
from typing import Any, Callable, Protocol

from PIL import Image

# progress(fraction 0..1, short status text); a negative fraction updates only the text
ProgressFn = Callable[[float, str], None]


class EngineError(RuntimeError):
    """An error whose message is safe and useful to show in the UI."""


class EditEngine(Protocol):
    name: str
    label: str  # shown in the UI, e.g. "阿里云百炼"
    remote: bool  # True when photos are sent to a third-party service
    supports_seed: bool  # False when the same seed does not reproduce a result

    async def startup(self) -> None: ...

    async def shutdown(self) -> None: ...

    async def health(self) -> dict[str, Any]:
        """Must include 'ready' (bool) and 'detail' (str)."""
        ...

    async def edit(self, image: Image.Image, prompt: str, seed: int, progress: ProgressFn) -> Image.Image: ...


def engine_info(engine: EditEngine) -> dict[str, Any]:
    return {
        "label": getattr(engine, "label", engine.name),
        "remote": bool(getattr(engine, "remote", False)),
        "supports_seed": bool(getattr(engine, "supports_seed", True)),
        # extra reference images the engine can take next to the photo being edited
        "max_refs": int(getattr(engine, "max_refs", 0)),
    }


def engine_models(engine: EditEngine) -> tuple[str, list[str]]:
    """Return (default_model, selectable_models) for an engine."""
    default_model = str(getattr(engine, "model", "") or getattr(engine, "model_id", "") or engine.name)
    raw = getattr(engine, "available_models", None) or ()
    models = list(dict.fromkeys([default_model, *(str(m) for m in raw if m)]))
    return default_model, models


def output_size(width: int, height: int, target_area: int = 1024 * 1024) -> tuple[int, int]:
    """Same rule Qwen-Image-Edit uses: ~1 megapixel, aspect kept, multiples of 32."""
    ratio = width / height
    w = math.sqrt(target_area * ratio)
    h = w / ratio
    return max(32, round(w / 32) * 32), max(32, round(h / 32) * 32)


def size_within(width: int, height: int, max_area: int, multiple: int = 32) -> tuple[int, int]:
    """Largest size with the input's aspect ratio, multiples of `multiple`, and w*h <= max_area."""
    ratio = width / height
    w = math.sqrt(max_area * ratio)
    h = w / ratio
    return max(multiple, int(w // multiple) * multiple), max(multiple, int(h // multiple) * multiple)


def match_aspect(result: Image.Image, width: int, height: int, tolerance: float = 0.08) -> Image.Image:
    """Centre-crop `result` to the input's aspect ratio when it is only slightly off.

    Models round sizes to multiples of 16/32 or snap to preset ratios. A few
    pixels of crop makes the before/after comparison line up exactly. Larger
    differences are left alone: cropping would cut away real content.
    """
    target = width / height
    rw, rh = result.size
    current = rw / rh
    off = abs(current - target) / target
    if off < 0.002 or off > tolerance:
        return result
    if current > target:
        new_w = round(rh * target)
        left = (rw - new_w) // 2
        return result.crop((left, 0, left + new_w, rh))
    new_h = round(rw / target)
    top = (rh - new_h) // 2
    return result.crop((0, top, rw, top + new_h))
