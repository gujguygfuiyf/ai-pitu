"""Per-photo edit suggestions (/api/suggest) and the identity guard."""

from fastapi.testclient import TestClient

from app.main import create_test_app
from app.suggest import FALLBACK, KEEP_IDENTITY, parse_suggestions, with_identity_guard

from .fake_cloud import GOOD_KEY
from .test_api import png_bytes
from .test_cloud import cloud  # noqa: F401  (fixture)


def suggest_app(tmp_path, url, key=GOOD_KEY, model="gemini-3.1-flash-lite"):
    return create_test_app(
        engine="mock", mock_seconds=0.0, frontend_dist=tmp_path / "none",
        gemini_api_key=key, gemini_base_url=url, gemini_suggest_model=model,
    )


def post(client):
    return client.post("/api/suggest", files={"image": ("p.png", png_bytes(), "image/png")}).json()


def test_suggestions_come_from_gemini_and_are_cached(tmp_path, cloud):  # noqa: F811
    state, url = cloud
    with TestClient(suggest_app(tmp_path, url)) as client:
        first = post(client)
        assert first["source"] == "gemini"
        assert first["suggestions"][0] == {"text": "把草地换成雪地", "lock": True}
        assert first["suggestions"][2]["lock"] is False
        sent = state.received[-1]
        assert sent["path"] == "gemini-3.1-flash-lite:generateContent"
        assert sent["body"]["generationConfig"]["responseMimeType"] == "application/json"
        assert post(client) == first
        assert len([r for r in state.received if r["service"] == "gemini"]) == 1  # second answer from cache


def test_suggestions_fall_back(tmp_path, cloud):  # noqa: F811
    state, url = cloud
    with TestClient(suggest_app(tmp_path, url, key="")) as client:
        assert post(client) == {"suggestions": FALLBACK, "source": "fallback", "reason": "没有配置 GEMINI_API_KEY"}
    with TestClient(suggest_app(tmp_path, url, key="bad")) as client:
        out = post(client)
        assert out["source"] == "fallback" and "400" in out["reason"]
    state.gemini_suggest_text = "这不是 JSON"
    with TestClient(suggest_app(tmp_path, url)) as client:
        assert post(client)["source"] == "fallback"
    with TestClient(suggest_app(tmp_path, "http://127.0.0.1:9")) as client:
        assert post(client)["reason"] == "连不上 Google Gemini"


def test_parse_suggestions_cleans_up():
    data = {"candidates": [{"content": {"parts": [
        {"text": "draft", "thought": True},
        {"text": '```json\n{"suggestions": [{"text": " 换成  雪景。", "keep_face": true}, '
                 '{"text": "换成  雪景", "keep_face": false}, {"text": "' + "长" * 50 + '", "keep_face": true}, '
                 '{"text": "加一只猫", "keep_face": false}]}\n```'},
    ]}}]}
    assert parse_suggestions(data) == [{"text": "换成 雪景", "lock": True}, {"text": "加一只猫", "lock": False}]
    assert parse_suggestions({}) == []


def test_identity_guard_is_added_only_with_a_face(tmp_path, cloud):  # noqa: F811
    assert with_identity_guard("换背景", False) == "换背景"
    assert with_identity_guard("换背景 ", True) == "换背景\n" + KEEP_IDENTITY
    state, url = cloud
    app = create_test_app(engine="gemini", frontend_dist=tmp_path / "none", gemini_api_key=GOOD_KEY, gemini_base_url=url)
    with TestClient(app) as client:
        for has_face in ("true", "false"):
            r = client.post("/api/edit", files={"image": ("p.png", png_bytes(), "image/png")},
                            data={"prompt": "把背景换成雪山", "has_face": has_face})
            assert r.status_code == 200
            for _ in range(100):
                if client.get(f"/api/jobs/{r.json()['job_id']}").json()["status"] in ("done", "error"):
                    break
                import time; time.sleep(0.05)
    texts = [p["text"] for r in state.received if r["service"] == "gemini"
             for p in r["body"]["contents"][0]["parts"] if "text" in p]
    assert texts == ["把背景换成雪山\n" + KEEP_IDENTITY, "把背景换成雪山"]
