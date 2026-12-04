import base64
import io
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from PIL import Image

from app.engines import create_engine
from app.engines.dashscope import region_name
from app.engines.fal_engine import FalEngine, model_spec
from app.main import create_test_app

from .fake_cloud import GOOD_KEY, CloudState, FakeFalClient, create_fake_cloud
from .test_api import free_port, png_bytes, submit

# 640x480 input: ~1 MP at multiples of 16 is 1168x880, trimmed to exactly 4:3 -> 1168x876.
CLOUD_1MP = (1168, 876)


@pytest.fixture
def cloud():
    state = CloudState()
    app = create_fake_cloud(state)
    port = free_port()
    server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    thread = threading.Thread(target=server.run, daemon=True)
    thread.start()
    deadline = time.monotonic() + 10
    while not server.started and time.monotonic() < deadline:
        time.sleep(0.02)
    yield state, f"http://127.0.0.1:{port}"
    server.should_exit = True
    thread.join(timeout=5)


def run_job(client: TestClient, timeout: float = 15.0, **kwargs) -> dict:
    job = submit(client, **kwargs).json()
    history = []
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        data = client.get(f"/api/jobs/{job['job_id']}").json()
        history.append((data["progress"], data["message"]))
        if data["status"] in ("done", "error"):
            data["_history"] = history
            return data
        time.sleep(0.03)
    raise AssertionError("job did not finish")


def result_image(client: TestClient, done: dict) -> Image.Image:
    return Image.open(io.BytesIO(client.get(done["result_url"]).content)).convert("RGB")


INVERTED = (55, 105, 135)  # fakes invert the (200, 150, 120) test photo


def is_inverted(pixel) -> bool:
    # uploads are JPEG, so a solid colour can shift by a level or two
    return all(abs(a - b) <= 3 for a, b in zip(pixel, INVERTED))


# ------------------------------------------------------------------ 阿里云百炼
def dashscope_app(tmp_path, url, key=GOOD_KEY, **overrides):
    return create_test_app(
        engine="dashscope",
        dashscope_api_key=key,
        dashscope_base_url=url,
        frontend_dist=tmp_path,
        **overrides,
    )


def test_dashscope_end_to_end(tmp_path, cloud):
    state, url = cloud
    with TestClient(dashscope_app(tmp_path, url)) as client:
        health = client.get("/api/health").json()
        assert health["ready"] is True
        assert health["engine"] == "dashscope"
        assert health["label"] == "阿里云百炼" and health["remote"] is True and health["supports_seed"] is True
        assert "qwen-image-3.0-pro" in health["detail"]

        done = run_job(client, prompt="把背景换成海边", seed=7)
        assert done["status"] == "done", done
        assert done["seed"] == 7
        assert (done["width"], done["height"]) == CLOUD_1MP
        assert is_inverted(result_image(client, done).getpixel((10, 10)))

    sent = state.received[-1]
    assert sent["headers"]["authorization"] == f"Bearer {GOOD_KEY}"
    body = sent["body"]
    assert body["model"] == "qwen-image-3.0-pro"
    content = body["input"]["messages"][0]["content"]
    assert content[0]["image"].startswith("data:image/jpeg;base64,")
    assert content[1] == {"text": "把背景换成海边"}
    params = body["parameters"]
    assert params == {"n": 1, "size": "1168*880", "seed": 7, "watermark": False}  # no prompt_extend unless set


def test_dashscope_prompt_extend_and_large_photos(tmp_path, cloud):
    state, url = cloud
    app = dashscope_app(tmp_path, url, dashscope_prompt_extend=False, max_side=4096)
    with TestClient(app) as client:
        done = run_job(client, image=png_bytes((3000, 2000)))
        assert done["status"] == "done", done
    body = state.received[-1]["body"]
    assert body["parameters"]["prompt_extend"] is False
    uploaded = Image.open(io.BytesIO(base64.b64decode(body["input"]["messages"][0]["content"][0]["image"].split(",")[1])))
    assert uploaded.width * uploaded.height <= 1024 * 1024 * 1.05  # scaled down before upload


@pytest.mark.parametrize(
    ("mode", "key", "expected"),
    [
        ("moderation", GOOD_KEY, ["内容审核没通过", "DataInspectionFailed"]),
        ("arrears", GOOD_KEY, ["欠费", "Arrearage"]),
        ("ok", "sk-wrong", ["API Key 不对", "InvalidApiKey"]),
    ],
)
def test_dashscope_errors_are_explained(tmp_path, cloud, mode, key, expected):
    state, url = cloud
    state.dashscope_mode = mode
    with TestClient(dashscope_app(tmp_path, url, key=key)) as client:
        done = run_job(client)
        assert done["status"] == "error"
        for text in expected:
            assert text in done["error"], done["error"]


def test_dashscope_progress_moves_while_waiting(tmp_path, cloud):
    state, url = cloud
    state.dashscope_delay = 1.6
    with TestClient(dashscope_app(tmp_path, url)) as client:
        done = run_job(client)
        assert done["status"] == "done"
        waiting = [p for p, m in done["_history"] if m == "云端生成中"]
        assert len(set(waiting)) >= 3 and max(waiting) < 0.92, done["_history"]


def test_dashscope_without_key_is_not_ready(tmp_path):
    with TestClient(dashscope_app(tmp_path, "http://127.0.0.1:9", key="")) as client:
        health = client.get("/api/health").json()
        assert health["ready"] is False
        assert "DASHSCOPE_API_KEY" in health["detail"]


def test_region_names():
    assert region_name("https://dashscope-intl.aliyuncs.com") == "新加坡"
    assert region_name("https://dashscope.aliyuncs.com") == "北京"
    assert region_name("https://ws-123.eu-central-1.maas.aliyuncs.com") == "法兰克福"


# ------------------------------------------------------------------ Gemini
def gemini_app(tmp_path, url, **overrides):
    return create_test_app(
        engine="gemini", gemini_api_key=GOOD_KEY, gemini_base_url=url, frontend_dist=tmp_path, **overrides
    )


def test_gemini_end_to_end_skips_thought_images(tmp_path, cloud):
    state, url = cloud
    state.gemini_mode = "thought_then_image"
    with TestClient(gemini_app(tmp_path, url)) as client:
        health = client.get("/api/health").json()
        assert health["ready"] is True and health["supports_seed"] is False
        assert health["label"] == "Google Gemini"

        done = run_job(client, prompt="给她换一件白衬衫", seed=5)
        assert done["status"] == "done", done
        assert done["seed"] is None  # Gemini cannot reproduce a result from a seed
        assert (done["width"], done["height"]) == (640, 480)
        assert is_inverted(result_image(client, done).getpixel((10, 10)))  # not the red draft

    sent = state.received[-1]
    assert sent["path"] == "gemini-nano-banana-2.1:generateContent"
    assert sent["headers"]["x-goog-api-key"] == GOOD_KEY
    parts = sent["body"]["contents"][0]["parts"]
    assert parts[0]["inline_data"]["mime_type"] == "image/jpeg"
    assert parts[1] == {"text": "给她换一件白衬衫"}
    assert sent["body"]["generationConfig"] == {"responseModalities": ["TEXT", "IMAGE"]}


def test_gemini_2k_and_aspect_trim(tmp_path, cloud):
    state, url = cloud
    state.gemini_output_size = (1024, 784)  # 2% off 4:3
    with TestClient(gemini_app(tmp_path, url, cloud_resolution="2k")) as client:
        done = run_job(client)
        assert done["status"] == "done", done
        assert (done["width"], done["height"]) == (1024, 768)
    assert state.received[-1]["body"]["generationConfig"]["imageConfig"] == {"imageSize": "2K"}


@pytest.mark.parametrize(
    ("mode", "expected"),
    [
        ("blocked_prompt", ["拦下了这个请求", "PROHIBITED_CONTENT"]),
        ("image_safety", ["安全策略", "IMAGE_SAFETY", "I can't edit this image."]),
        ("quota", ["开通结算", "RESOURCE_EXHAUSTED"]),
        ("bad_key", ["API Key 不对"]),
    ],
)
def test_gemini_errors_are_explained(tmp_path, cloud, mode, expected):
    state, url = cloud
    state.gemini_mode = mode
    with TestClient(gemini_app(tmp_path, url)) as client:
        done = run_job(client)
        assert done["status"] == "error"
        for text in expected:
            assert text in done["error"], done["error"]


# ------------------------------------------------------------------ fal
@pytest.fixture
def fake_fal(cloud, monkeypatch):
    state, url = cloud
    clients: list[FakeFalClient] = []

    def factory(key):
        assert key == "fal-test-key"
        client = FakeFalClient(state, url)
        clients.append(client)
        return client

    monkeypatch.setattr("app.engines.fal_engine.create_client", factory)
    return clients


def fal_app(tmp_path, **overrides):
    return create_test_app(engine="fal", fal_key="fal-test-key", frontend_dist=tmp_path, **overrides)


def test_fal_end_to_end(tmp_path, fake_fal):
    with TestClient(fal_app(tmp_path)) as client:
        health = client.get("/api/health").json()
        assert health["ready"] is True and health["label"] == "fal.ai"
        done = run_job(client, prompt="把衣服换成白衬衫", seed=11)
        assert done["status"] == "done", done
        assert (done["width"], done["height"]) == CLOUD_1MP
        assert is_inverted(result_image(client, done).getpixel((10, 10)))
        messages = [m for _, m in done["_history"]]
        assert any("排队" in m for m in messages) or any(m == "云端生成中" for m in messages)

    fal = fake_fal[-1]
    model, args = fal.submitted[-1]
    assert model == "fal-ai/qwen-image-edit-2511"
    assert args["prompt"] == "把衣服换成白衬衫"
    assert args["image_urls"] == list(fal.uploads)  # the uploaded CDN URL
    assert args["seed"] == 11 and args["num_images"] == 1
    assert args["image_size"] == {"width": 1168, "height": 880}  # billed per megapixel


@pytest.mark.parametrize(
    ("mode", "expected"),
    [("nsfw", "安全检查"), ("error", "CUDA out of memory")],
)
def test_fal_failures(tmp_path, fake_fal, monkeypatch, mode, expected):
    original = FakeFalClient.__init__

    def init(self, *a, **kw):
        original(self, *a, **kw)
        self.mode = mode

    monkeypatch.setattr(FakeFalClient, "__init__", init)
    with TestClient(fal_app(tmp_path)) as client:
        done = run_job(client)
        assert done["status"] == "error"
        assert expected in done["error"], done["error"]


def test_fal_timeout_cancels_the_request(tmp_path, fake_fal, monkeypatch):
    original = FakeFalClient.__init__

    def init(self, *a, **kw):
        original(self, *a, **kw)
        self.in_progress_events = 40

    monkeypatch.setattr(FakeFalClient, "__init__", init)
    with TestClient(fal_app(tmp_path, cloud_timeout=0.4)) as client:
        done = run_job(client)
        assert done["status"] == "error" and "超时" in done["error"]
    assert fake_fal[-1].handles[-1].cancelled is True


def test_fal_model_specs_and_extra_args(tmp_path):
    assert model_spec("fal-ai/qwen-image-edit-2511")["image_field"] == "image_urls"
    assert model_spec("fal-ai/flux-pro/kontext")["image_field"] == "image_url"
    assert model_spec("fal-ai/some-new-edit")["image_field"] == "image_urls"
    assert model_spec("fal-ai/some-new-edit", "image_url")["image_field"] == "image_url"

    engine = FalEngine(key="k", model="fal-ai/flux-pro/kontext", extra_args={"guidance_scale": 3.5})
    args = engine.arguments("https://cdn/x.jpg", "p", 1, (640, 480))
    assert args["image_url"] == "https://cdn/x.jpg"
    assert "image_size" not in args and args["guidance_scale"] == 3.5

    with pytest.raises(ValueError, match="FAL_EXTRA_ARGS"):
        from dataclasses import replace

        from app.config import load_settings

        create_engine(replace(load_settings(), engine="fal", fal_extra_args="{not json"))


def test_fal_without_key_is_not_ready(tmp_path):
    with TestClient(create_test_app(engine="fal", fal_key="", frontend_dist=tmp_path)) as client:
        health = client.get("/api/health").json()
        assert health["ready"] is False and "FAL_KEY" in health["detail"]


# ------------------------------------------------------------------ MiniMax
def minimax_app(tmp_path, url, key=GOOD_KEY, **overrides):
    return create_test_app(
        engine="minimax", minimax_api_key=key, minimax_base_url=url, frontend_dist=tmp_path, **overrides
    )


@pytest.mark.parametrize("mode", ["ok", "url"])
def test_minimax_end_to_end(tmp_path, cloud, mode):
    state, url = cloud
    state.minimax_mode = mode
    with TestClient(minimax_app(tmp_path, url)) as client:
        health = client.get("/api/health").json()
        assert health["ready"] is True and health["label"] == "MiniMax" and health["supports_seed"] is False
        assert "MiniMax-H3-Image" in health["detail"]

        done = run_job(client, prompt="把背景换成雪山", seed=3)
        assert done["status"] == "done", done
        assert done["seed"] is None  # no seed parameter on this API
        assert (done["width"], done["height"]) == CLOUD_1MP
        assert is_inverted(result_image(client, done).getpixel((10, 10)))

    sent = state.received[-1]
    assert sent["headers"]["authorization"] == f"Bearer {GOOD_KEY}"
    body = sent["body"]
    assert body["model"] == "MiniMax-H3-Image"
    assert body["prompt"] == "把背景换成雪山"
    assert body["images"][0]["image_url"].startswith("data:image/jpeg;base64,")
    assert body["size"] == "1168x880"  # explicit ~1 MP instead of the 4K default
    assert body["response_format"] == "b64_json" and body["n"] == 1
    assert "seed" not in body


@pytest.mark.parametrize(
    ("mode", "key", "expected"),
    [
        ("plan_unsupported", GOOD_KEY, ["套餐档位不支持这个模型", "2068"]),
        ("sensitive_prompt", GOOD_KEY, ["内容安全检查没通过", "1026"]),
        ("unsafe_output", GOOD_KEY, ["生成的图片没通过内容安全检查", "output image failed"]),
        ("ok", "sk-wrong", ["API Key 无效", "站点不对", "2049"]),
    ],
)
def test_minimax_errors_are_explained(tmp_path, cloud, mode, key, expected):
    state, url = cloud
    state.minimax_mode = mode
    with TestClient(minimax_app(tmp_path, url, key=key)) as client:
        done = run_job(client)
        assert done["status"] == "error"
        for text in expected:
            assert text in done["error"], done["error"]


def test_minimax_finds_the_site_of_the_key(tmp_path, cloud):
    state, url = cloud
    state.minimax_key_site = "cn"
    with TestClient(minimax_app(tmp_path, f"{url}/intl,{url}/cn")) as client:
        assert "自动识别站点" in client.get("/api/health").json()["detail"]
        first = run_job(client)
        assert first["status"] == "done", first
        # the other site said 401 straight away; only the key's own site generated
        assert [r["site"] for r in state.received] == ["intl", "cn"]
        assert f"{url}/cn" in client.get("/api/health").json()["detail"]

        state.received.clear()
        second = run_job(client)
        assert second["status"] == "done", second
        assert [r["site"] for r in state.received] == ["cn"]  # remembered


def test_minimax_site_search_failures(tmp_path, cloud):
    state, url = cloud
    with TestClient(minimax_app(tmp_path, f"{url}/intl,{url}/cn", key="sk-wrong")) as client:
        done = run_job(client)
    assert done["status"] == "error"
    for text in ["没有一个站点接受", "不认这个 API Key", "2049", "MINIMAX_API_KEY"]:
        assert text in done["error"], done["error"]

    state.received.clear()  # the first site can't be reached: the next one is tried
    with TestClient(minimax_app(tmp_path, f"http://127.0.0.1:9,{url}/cn")) as client:
        done = run_job(client)
    assert done["status"] == "done", done
    assert [r["site"] for r in state.received] == ["cn"]


def test_minimax_recorded_responses():
    """Default settings against the bodies the real API returned on 2026-12-04
    for a 国内站 key (the image is replaced by a small one)."""
    import asyncio

    import httpx

    from app.engines.minimax import MiniMaxEngine

    jpeg = io.BytesIO()
    Image.new("RGB", (912, 1120), (40, 90, 160)).save(jpeg, format="JPEG")
    accepted = {
        "created": 1796381304,
        "data": [{"b64_json": base64.b64encode(jpeg.getvalue()).decode(), "size": "912x1120",
                  "revised_prompt": "The stylized geometric person ... wearing newly added round-framed glasses"}],
        "output_format": "jpeg",
        "usage": {"generated_images": 1, "total_tokens": 9953},
        "request_id": "0761cd6cc6b0133c2f4632701d6a23b4",
    }
    wrong_site = {
        "type": "error",
        "error": {"type": "authorized_error", "message": "invalid api key (2049)", "http_code": "401"},
        "request_id": "0761cd6a822135745ca5b9630e3b4d25",
    }
    hosts = []

    def handler(request: httpx.Request) -> httpx.Response:
        hosts.append(request.url.host)
        if request.url.host == "api.minimax.io":
            return httpx.Response(401, json=wrong_site)
        return httpx.Response(200, json=accepted)

    async def run():
        engine = MiniMaxEngine(api_key="sk-cp-test")  # MINIMAX_BASE_URL left empty
        engine.client = httpx.AsyncClient(transport=httpx.MockTransport(handler))
        try:
            return engine, await engine.edit(Image.new("RGB", (900, 1100)), "x", 0, lambda p, m: None)
        finally:
            await engine.shutdown()

    engine, result = asyncio.run(run())
    assert result.size == (912, 1120)
    assert hosts == ["api.minimax.io", "api.minimax.cn"]
    assert engine.site == "https://api.minimax.cn"


def test_minimax_sizes_and_timeout():
    from app.engines.minimax import AUTO_SITES, MiniMaxEngine, edit_size, parse_sites, region_name

    assert edit_size(640, 480, 1024 * 1024) == (1168, 880)
    for width, height in [(4000, 1000), (1000, 4000), (3000, 1000)]:  # clamped to the 1:3..3:1 limit
        w, h = edit_size(width, height, 1024 * 1024)
        assert w <= 3 * h and h <= 3 * w and w % 16 == 0 and h % 16 == 0
        assert 655_360 <= w * h <= 1024 * 1024
    assert region_name("https://api.minimax.io") == "国际站"
    assert region_name("https://api.minimax.cn") == "国内站"
    assert parse_sites("") == parse_sites("auto") == AUTO_SITES
    assert parse_sites("https://api.minimax.cn/") == ("https://api.minimax.cn",)
    assert MiniMaxEngine(api_key="k").site is None
    assert MiniMaxEngine(api_key="k", base_url="https://api.minimax.cn").site == "https://api.minimax.cn"
    assert MiniMaxEngine(api_key="k", timeout=300).timeout >= 600  # server may take up to 600 s


def test_minimax_without_key_is_not_ready(tmp_path):
    with TestClient(minimax_app(tmp_path, "http://127.0.0.1:9", key="")) as client:
        health = client.get("/api/health").json()
        assert health["ready"] is False and "MINIMAX_API_KEY" in health["detail"]


# ------------------------------------------------------------------ multi-engine selection
def test_multi_engine_minimax_and_gemini_selection(tmp_path, cloud):
    state, url = cloud
    app = create_test_app(
        engine="minimax",
        extra_engines=("gemini",),
        minimax_api_key=GOOD_KEY,
        minimax_base_url=url,
        gemini_api_key=GOOD_KEY,
        gemini_base_url=url,
        frontend_dist=tmp_path,
    )
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["default_engine"] == "minimax"
        by_id = {e["id"]: e for e in health["engines"]}
        assert set(by_id) >= {"minimax", "gemini"}
        assert by_id["minimax"]["ready"] is True
        assert by_id["gemini"]["ready"] is True
        assert "gemini-3.1-flash-image" in by_id["gemini"]["models"]
        assert "MiniMax-H3-Image-Highspeed" in by_id["minimax"]["models"]

        # Submit explicitly to Gemini with a non-default model variant
        resp = client.post(
            "/api/edit",
            files={"image": ("photo.png", png_bytes(), "image/png")},
            data={"prompt": "换成海边日落", "engine": "gemini", "model": "gemini-3.1-flash-image"},
        )
        assert resp.status_code == 200, resp.text
        job = resp.json()
        assert job["engine"] == "gemini"
        assert job["model"] == "gemini-3.1-flash-image"
        assert job["seed"] is None

        deadline = time.monotonic() + 15.0
        while time.monotonic() < deadline:
            done = client.get(f"/api/jobs/{job['job_id']}").json()
            if done["status"] in ("done", "error"):
                break
            time.sleep(0.03)
        assert done["status"] == "done", done
        assert state.received[-1]["path"] == "gemini-3.1-flash-image:generateContent"

        # Submit explicitly to MiniMax with Highspeed variant
        resp2 = client.post(
            "/api/edit",
            files={"image": ("photo.png", png_bytes(), "image/png")},
            data={"prompt": "换成白衬衫", "engine": "minimax", "model": "MiniMax-H3-Image-Highspeed"},
        )
        assert resp2.status_code == 200, resp2.text
        job2 = resp2.json()
        while time.monotonic() < deadline:
            done2 = client.get(f"/api/jobs/{job2['job_id']}").json()
            if done2["status"] in ("done", "error"):
                break
            time.sleep(0.03)
        assert done2["status"] == "done", done2
        assert state.received[-1]["body"]["model"] == "MiniMax-H3-Image-Highspeed"

        # Unknown engine returns 400
        bad = client.post(
            "/api/edit",
            files={"image": ("photo.png", png_bytes(), "image/png")},
            data={"prompt": "test", "engine": "nonexistent"},
        )
        assert bad.status_code == 400

