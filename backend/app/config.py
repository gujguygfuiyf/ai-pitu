"""Settings read from environment variables (and optionally backend/.env).

Real environment variables always win over values in .env.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parent.parent
PROJECT_DIR = BACKEND_DIR.parent


def load_dotenv(path: Path) -> None:
    """Tiny .env loader: KEY=VALUE per line, '#' comments, optional quotes."""
    if not path.is_file():
        return
    for raw in path.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, value = line.split("=", 1)
        key = key.strip()
        value = value.strip()
        if len(value) >= 2 and value[0] == value[-1] and value[0] in "\"'":
            value = value[1:-1]
        os.environ.setdefault(key, value)


def _str(name: str, default: str) -> str:
    value = os.environ.get(name)
    return value.strip() if value is not None and value.strip() != "" else default


def _int(name: str, default: int) -> int:
    try:
        return int(_str(name, str(default)))
    except ValueError:
        return default


def _float(name: str, default: float) -> float:
    try:
        return float(_str(name, str(default)))
    except ValueError:
        return default


def _optional_bool(name: str) -> bool | None:
    value = _str(name, "").lower()
    if value in ("1", "true", "yes", "on"):
        return True
    if value in ("0", "false", "no", "off"):
        return False
    return None


@dataclass(frozen=True)
class Settings:
    engine: str
    extra_engines: tuple[str, ...]
    host: str
    port: int
    max_upload_mb: int
    max_side: int
    cors_origins: tuple[str, ...]
    frontend_dist: Path
    # ComfyUI engine
    comfy_url: str
    comfy_workflow: Path
    comfy_timeout: float
    comfy_image_node: str
    comfy_prompt_node: str
    # diffusers engine
    model_id: str
    lora_repo: str
    lora_file: str
    steps: int
    true_cfg: float
    offload: str
    device: str
    # mock engine
    mock_seconds: float
    # cloud engines
    cloud_timeout: float
    cloud_resolution: str
    dashscope_api_key: str
    dashscope_model: str
    dashscope_base_url: str
    dashscope_prompt_extend: bool | None
    fal_key: str
    fal_model: str
    fal_image_field: str
    fal_extra_args: str
    gemini_api_key: str
    gemini_model: str
    gemini_base_url: str
    gemini_suggest_model: str
    minimax_api_key: str
    minimax_model: str
    minimax_base_url: str
    # billing & Alipay Web Payment (alipay.trade.page.pay)
    billing_enabled: bool = False
    billing_db_path: Path = BACKEND_DIR / "data" / "aipitu.db"
    free_credits: int = 0
    session_secret: str = ""
    app_base_url: str = ""
    alipay_app_id: str = ""
    alipay_private_key: str = ""
    alipay_private_key_file: str = ""
    alipay_key_type: str = "PKCS8"
    alipay_public_key: str = ""
    alipay_public_key_file: str = ""
    alipay_gateway: str = ""
    alipay_sandbox: bool = False
    alipay_notify_url: str = ""
    alipay_return_url: str = ""
    alipay_seller_id: str = ""
    alipay_timeout: float = 15.0


LIGHTNING_REPO = "lightx2v/Qwen-Image-Edit-2511-Lightning"
LIGHTNING_FILE = "Qwen-Image-Edit-2511-Lightning-4steps-V1.0-bf16.safetensors"


def load_settings() -> Settings:
    # Real process env vars always win; otherwise load production/local overrides before .env.
    for candidate in (
        BACKEND_DIR / ".env.production.local",
        PROJECT_DIR / ".env.production.local",
        BACKEND_DIR / ".env.local",
        PROJECT_DIR / ".env.local",
        BACKEND_DIR / ".env",
        PROJECT_DIR / ".env",
    ):
        load_dotenv(candidate)

    preset = _str("DIFFUSERS_PRESET", "lightning").lower()
    if preset == "lightning":
        lora_repo_default, lora_file_default = LIGHTNING_REPO, LIGHTNING_FILE
        steps_default, cfg_default = 4, 1.0
    else:  # "full": the official 40-step, CFG 4 settings
        lora_repo_default, lora_file_default = "", ""
        steps_default, cfg_default = 40, 4.0

    workflow = Path(_str("COMFY_WORKFLOW", str(BACKEND_DIR / "workflows" / "qwen_edit_api.json")))
    if not workflow.is_absolute():
        workflow = (BACKEND_DIR / workflow).resolve()

    db_path = Path(_str("BILLING_DB_PATH", str(BACKEND_DIR / "data" / "aipitu.db")))
    if not db_path.is_absolute():
        db_path = (BACKEND_DIR / db_path).resolve()

    origins = tuple(o.strip() for o in _str("CORS_ORIGINS", "*").split(",") if o.strip())
    extra_engines = tuple(
        dict.fromkeys(e.strip().lower() for e in _str("EXTRA_ENGINES", "").split(",") if e.strip())
    )

    alipay_app_id = _str("ALIPAY_APP_ID", "")
    explicit_billing = _optional_bool("BILLING_ENABLED")
    billing_enabled = explicit_billing if explicit_billing is not None else bool(alipay_app_id)
    alipay_sandbox = bool(_optional_bool("ALIPAY_SANDBOX"))

    return Settings(
        engine=_str("ENGINE", "mock").lower(),
        extra_engines=extra_engines,
        host=_str("HOST", "127.0.0.1"),
        port=_int("PORT", 8765),
        max_upload_mb=_int("MAX_UPLOAD_MB", 20),
        max_side=_int("MAX_SIDE", 2048),
        cors_origins=origins or ("*",),
        frontend_dist=Path(_str("FRONTEND_DIST", str(PROJECT_DIR / "frontend" / "dist"))),
        comfy_url=_str("COMFY_URL", "http://127.0.0.1:8188").rstrip("/"),
        comfy_workflow=workflow,
        comfy_timeout=_float("COMFY_TIMEOUT", 900.0),
        comfy_image_node=_str("COMFY_IMAGE_NODE", ""),
        comfy_prompt_node=_str("COMFY_PROMPT_NODE", ""),
        model_id=_str("MODEL_ID", "Qwen/Qwen-Image-Edit-2511"),
        lora_repo=_str("LORA_REPO", lora_repo_default),
        lora_file=_str("LORA_FILE", lora_file_default),
        steps=_int("STEPS", steps_default),
        true_cfg=_float("TRUE_CFG", cfg_default),
        offload=_str("OFFLOAD", "model").lower(),
        device=_str("DEVICE", "cuda"),
        mock_seconds=_float("MOCK_SECONDS", 3.0),
        cloud_timeout=_float("CLOUD_TIMEOUT", 300.0),
        cloud_resolution=_str("CLOUD_RESOLUTION", "1k").lower(),
        dashscope_api_key=_str("DASHSCOPE_API_KEY", ""),
        dashscope_model=_str("DASHSCOPE_MODEL", "qwen-image-3.0-pro"),
        dashscope_base_url=_str("DASHSCOPE_BASE_URL", "https://dashscope-intl.aliyuncs.com").rstrip("/"),
        dashscope_prompt_extend=_optional_bool("DASHSCOPE_PROMPT_EXTEND"),
        fal_key=_str("FAL_KEY", ""),
        fal_model=_str("FAL_MODEL", "fal-ai/qwen-image-edit-2511"),
        fal_image_field=_str("FAL_IMAGE_FIELD", ""),
        fal_extra_args=_str("FAL_EXTRA_ARGS", ""),
        gemini_api_key=_str("GEMINI_API_KEY", ""),
        gemini_model=_str("GEMINI_MODEL", "gemini-3-pro-image"),
        gemini_base_url=_str("GEMINI_BASE_URL", "https://generativelanguage.googleapis.com").rstrip("/"),
        # cheap text model that writes edit suggestions for each photo; empty turns it off
        gemini_suggest_model=(
            "" if _str("GEMINI_SUGGEST_MODEL", "").lower() in ("off", "none", "0", "false")
            else _str("GEMINI_SUGGEST_MODEL", "gemini-3.1-flash-lite")
        ),
        minimax_api_key=_str("MINIMAX_API_KEY", ""),
        minimax_model=_str("MINIMAX_MODEL", "MiniMax-H3-Image"),
        minimax_base_url=_str("MINIMAX_BASE_URL", ""),  # empty: find the key's site automatically
        billing_enabled=billing_enabled,
        billing_db_path=db_path,
        free_credits=max(0, _int("FREE_CREDITS", 0)),
        session_secret=_str("SESSION_SECRET", ""),
        app_base_url=_str("APP_BASE_URL", "").rstrip("/"),
        alipay_app_id=alipay_app_id,
        alipay_private_key=_str("ALIPAY_PRIVATE_KEY", ""),
        alipay_private_key_file=_str("ALIPAY_PRIVATE_KEY_FILE", ""),
        alipay_key_type=_str("ALIPAY_KEY_TYPE", "PKCS8").upper(),
        alipay_public_key=_str("ALIPAY_PUBLIC_KEY", ""),
        alipay_public_key_file=_str("ALIPAY_PUBLIC_KEY_FILE", ""),
        alipay_gateway=_str("ALIPAY_GATEWAY", "").rstrip("/"),
        alipay_sandbox=alipay_sandbox,
        alipay_notify_url=_str("ALIPAY_NOTIFY_URL", ""),
        alipay_return_url=_str("ALIPAY_RETURN_URL", ""),
        alipay_seller_id=_str("ALIPAY_SELLER_ID", ""),
        alipay_timeout=_float("ALIPAY_TIMEOUT", 15.0),
    )
