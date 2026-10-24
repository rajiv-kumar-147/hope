"""Module 3: prompts from-trend/enhance + video generate (isolated tmp DB)."""

import os

import pytest
from fastapi.testclient import TestClient

os.environ["SKIP_SCHEDULER"] = "True"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_m3.db").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    from app.core import config as cfg
    from app.core import db as dbmod

    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None
    import asyncio

    asyncio.run(dbmod.init_db())
    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None


def test_from_trend_prefills(client):
    r = client.post("/api/prompts/from-trend", json={
        "trend": {"id": "tmdb-1", "title": "Kalki 2898", "overview": "Sci-fi epic", "source": "tmdb"},
        "style": "Cinematic", "ratio": "9:16"})
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert "Kalki" in body["data"]["suggestion"]
    assert body["data"]["prompt"]["id"]


def test_enhance_template_fallback_no_keys(client):
    r = client.post("/api/prompts/enhance", json={
        "raw": "gothic girl dancing in school", "trend_context": "Wednesday viral dance",
        "style": "Cinematic", "ratio": "9:16"})
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["data"]["llm"] in ("gemini", "groq", "template")
    assert len(body["data"]["enhanced"]) > 20
    assert body["data"]["prompt"]["enhanced"]
    assert isinstance(body["data"]["shot_list"], list)


def test_enhance_empty_rejected(client):
    r = client.post("/api/prompts/enhance", json={"raw": "", "style": "Cinematic"})
    assert r.json()["success"] is False


def test_generate_video_end_to_end(client):
    pr = client.post("/api/prompts/enhance", json={
        "raw": "sci-fi city flyover at dusk", "style": "Cinematic"}).json()
    pid = pr["data"]["prompt"]["id"]
    g = client.post("/api/videos/generate", json={
        "prompt_id": pid, "provider": "auto", "duration": 5, "ratio": "9:16"})
    assert g.status_code == 200
    job = g.json()
    assert job["success"] is True
    assert job["data"]["status"] == "done"
    vid = job["data"]["result"]["master_video_id"]
    v_url = job["data"]["result"]["video_url"]
    assert v_url.startswith("/media/") or v_url.startswith("http")
    got = client.get(f"/api/videos/{vid}")
    assert got.json()["success"] is True
    assert got.json()["data"]["prompt_id"] == pid


def test_generate_bad_prompt(client):
    r = client.post("/api/videos/generate", json={"prompt_id": "0" * 32})
    assert r.json()["success"] is False


def test_video_404(client):
    assert client.get("/api/videos/" + "0" * 32).json()["success"] is False
