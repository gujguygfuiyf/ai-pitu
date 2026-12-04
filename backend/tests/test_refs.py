"""Editing one version with other versions as reference images."""

import time

from fastapi.testclient import TestClient

from app.main import create_test_app
from app.suggest import with_references

from .test_api import png_bytes
from .test_cloud import cloud, gemini_app, minimax_app  # noqa: F401  (fixture)


def post_edit(client, refs=0, **data):
    files = [("image", ("p.png", png_bytes(), "image/png"))]
    files += [("refs", (f"r{i}.png", png_bytes(), "image/png")) for i in range(refs)]
    return client.post("/api/edit", files=files, data={"prompt": "眼睛变形了，参考 01 恢复眼睛", **data})


def wait(client, job_id):
    for _ in range(200):
        data = client.get(f"/api/jobs/{job_id}").json()
        if data["status"] in ("done", "error"):
            return data
        time.sleep(0.05)
    raise AssertionError("job did not finish")


def test_legend_names_versions():
    assert with_references("换背景", "03", []) == "换背景"
    text = with_references("参考 01 恢复眼睛", "03", ["01", "02"])
    assert "你会收到 3 张图片" in text
    assert "图1：要修改的照片（版本 03）" in text
    assert "图2：参考图（版本 01）" in text and "图3：参考图（版本 02）" in text
    assert text.endswith("要求：参考 01 恢复眼睛")


def test_gemini_gets_every_picture_and_the_legend(tmp_path, cloud):  # noqa: F811
    state, url = cloud
    with TestClient(gemini_app(tmp_path, url)) as client:
        assert client.get("/api/health").json()["max_refs"] == 4
        r = post_edit(client, refs=2, base_label="03", ref_labels="01,02")
        assert r.status_code == 200, r.text
        assert wait(client, r.json()["job_id"])["status"] == "done"
    parts = state.received[-1]["body"]["contents"][0]["parts"]
    assert [("inline_data" in p) for p in parts] == [True, True, True, False]
    assert "图2：参考图（版本 01）" in parts[-1]["text"] and "图1：要修改的照片（版本 03）" in parts[-1]["text"]


def test_minimax_gets_every_picture(tmp_path, cloud):  # noqa: F811
    state, url = cloud
    with TestClient(minimax_app(tmp_path, url)) as client:
        r = post_edit(client, refs=1, base_label="02", ref_labels="01")
        assert wait(client, r.json()["job_id"])["status"] == "done"
    body = state.received[-1]["body"]
    assert len(body["images"]) == 2
    assert "图2：参考图（版本 01）" in body["prompt"]


def test_reference_limits(tmp_path, cloud):  # noqa: F811
    state, url = cloud
    with TestClient(create_test_app(engine="mock", mock_seconds=0.0, frontend_dist=tmp_path)) as client:
        assert client.get("/api/health").json()["max_refs"] == 0
        r = post_edit(client, refs=1)
        assert r.status_code == 400 and "不支持参考图" in r.json()["detail"]
        assert post_edit(client).status_code == 200  # no refs: as before
    with TestClient(gemini_app(tmp_path, url)) as client:
        r = post_edit(client, refs=5)
        assert r.status_code == 400 and "最多能带 4 张" in r.json()["detail"]
