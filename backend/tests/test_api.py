import io
import json
import socket
import threading
import time

import pytest
import uvicorn
from fastapi.testclient import TestClient
from PIL import Image

from app.main import create_test_app

from .fake_comfy import create_fake_comfy
from .fixtures import qwen_2511


def png_bytes(size=(640, 480), color=(200, 150, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def wait_for_job(client: TestClient, job_id: str, timeout: float = 15.0) -> dict:
    deadline = time.monotonic() + timeout
    seen_progress = []
    while time.monotonic() < deadline:
        data = client.get(f"/api/jobs/{job_id}").json()
        seen_progress.append(data["progress"])
        if data["status"] in ("done", "error"):
            data["_progress_history"] = seen_progress
            return data
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def submit(client: TestClient, prompt="把背景换成海边", image=None, seed=None):
    data = {"prompt": prompt}
    if seed is not None:
        data["seed"] = str(seed)
    return client.post(
        "/api/edit",
        files={"image": ("photo.png", image or png_bytes(), "image/png")},
        data=data,
    )


# --------------------------------------------------------------------- mock
def test_mock_engine_end_to_end(tmp_path):
    app = create_test_app(engine="mock", mock_seconds=0.2, frontend_dist=tmp_path)
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["engine"] == "mock" and health["ready"] is True

        resp = submit(client, seed=123)
        assert resp.status_code == 200, resp.text
        job = resp.json()
        assert job["seed"] == 123

        done = wait_for_job(client, job["job_id"])
        assert done["status"] == "done"
        assert done["progress"] == 1.0
        # ~1 MP like Qwen-Image-Edit (1184x896, multiples of 32), then trimmed to exactly 4:3
        assert (done["width"], done["height"]) == (1184, 888)

        result = client.get(done["result_url"])
        assert result.status_code == 200
        assert result.headers["content-type"] == "image/png"
        assert Image.open(io.BytesIO(result.content)).size == (1184, 888)


def test_validation_errors(tmp_path):
    app = create_test_app(engine="mock", mock_seconds=0.0, frontend_dist=tmp_path)
    with TestClient(app) as client:
        assert submit(client, prompt="   ").status_code == 400
        assert submit(client, prompt="x" * 501).status_code == 400
        bad = submit(client, image=b"not an image")
        assert bad.status_code == 400 and "图片" in bad.json()["detail"]
        assert client.get("/api/jobs/doesnotexist").status_code == 404


def test_large_images_are_downscaled_before_the_engine(tmp_path):
    app = create_test_app(engine="mock", mock_seconds=0.0, frontend_dist=tmp_path, max_side=512)
    with TestClient(app) as client:
        job = submit(client, image=png_bytes((3000, 1500))).json()
        done = wait_for_job(client, job["job_id"])
        assert done["status"] == "done"


# ------------------------------------------------------------- fake comfyui
def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def fake_comfy():
    servers = []

    def start(fail_with=None, step_delay=0.05):
        app = create_fake_comfy(fail_with=fail_with, step_delay=step_delay)
        port = free_port()
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
        thread = threading.Thread(target=server.run, daemon=True)
        thread.start()
        deadline = time.monotonic() + 10
        while not server.started and time.monotonic() < deadline:
            time.sleep(0.02)
        servers.append((server, thread))
        return app, f"http://127.0.0.1:{port}"

    yield start
    for server, thread in servers:
        server.should_exit = True
        thread.join(timeout=5)


def write_workflow(tmp_path):
    path = tmp_path / "qwen_edit_api.json"
    path.write_text(json.dumps(qwen_2511()), encoding="utf-8")
    return path


def test_comfyui_engine_end_to_end(tmp_path, fake_comfy):
    comfy_app, url = fake_comfy()
    app = create_test_app(
        engine="comfyui", comfy_url=url, comfy_workflow=write_workflow(tmp_path), frontend_dist=tmp_path
    )
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["ready"] is True, health
        assert "RTX 5070" in health["detail"]

        job = submit(client, prompt="给她换一件白衬衫", seed=99).json()
        done = wait_for_job(client, job["job_id"])
        assert done["status"] == "done", done
        assert (done["width"], done["height"]) == (1024, 768)
        assert max(done["_progress_history"]) == 1.0

        sent = comfy_app.state.received[-1]
        assert sent["170:151"]["inputs"]["prompt"] == "给她换一件白衬衫"
        assert sent["41"]["inputs"]["image"].startswith("aipitu_")
        assert sent["170:169"]["inputs"]["seed"] == 99
        assert "83" not in sent

        img = Image.open(io.BytesIO(client.get(done["result_url"]).content))
        assert img.getpixel((10, 10)) == (55, 105, 135)  # fake server inverts (200,150,120)


def test_comfyui_sampler_progress_reaches_the_ui(tmp_path, fake_comfy):
    _, url = fake_comfy(step_delay=0.25)
    app = create_test_app(
        engine="comfyui", comfy_url=url, comfy_workflow=write_workflow(tmp_path), frontend_dist=tmp_path
    )
    with TestClient(app) as client:
        job = submit(client).json()
        started = time.monotonic()
        done = wait_for_job(client, job["job_id"])
        assert done["status"] == "done"
        intermediate = [p for p in done["_progress_history"] if 0.1 < p < 0.97]
        assert intermediate, done["_progress_history"]  # websocket progress arrived
        # finishes right after the last step (websocket wake-up), not on a slow poll tick
        assert time.monotonic() - started < 2.5


def test_comfyui_execution_error_is_reported(tmp_path, fake_comfy):
    _, url = fake_comfy(fail_with="CUDA out of memory")
    app = create_test_app(
        engine="comfyui", comfy_url=url, comfy_workflow=write_workflow(tmp_path), frontend_dist=tmp_path
    )
    with TestClient(app) as client:
        job = submit(client).json()
        done = wait_for_job(client, job["job_id"])
        assert done["status"] == "error"
        assert "CUDA out of memory" in done["error"]


def test_comfyui_health_without_server_or_workflow(tmp_path):
    app = create_test_app(
        engine="comfyui",
        comfy_url="http://127.0.0.1:9",
        comfy_workflow=tmp_path / "missing.json",
        frontend_dist=tmp_path,
    )
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["ready"] is False
        assert "workflows/README.md" in health["detail"]

    app = create_test_app(
        engine="comfyui", comfy_url="http://127.0.0.1:9", comfy_workflow=write_workflow(tmp_path), frontend_dist=tmp_path
    )
    with TestClient(app) as client:
        health = client.get("/api/health").json()
        assert health["ready"] is False
        assert "ComfyUI" in health["detail"]
