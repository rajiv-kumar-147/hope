"""Module 4: master video -> clips (isolated tmp DB)."""

import os

import pytest
from fastapi.testclient import TestClient

from tests.helpers import generate_video

os.environ["SKIP_SCHEDULER"] = "True"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_m4.db").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    monkeypatch.setenv("CLIP_AI_THUMBNAILS", "False")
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


def _make_video(client) -> str:
    pr = client.post("/api/prompts/enhance", json={
        "raw": "city flyover dusk neon", "style": "Cinematic"}).json()
    pid = pr["data"]["prompt"]["id"]
    return generate_video(client, prompt_id=pid, duration=10)


def test_generate_clips_end_to_end(client):
    vid = _make_video(client)
    g = client.post("/api/clips/generate", json={
        "master_video_id": vid, "count": 2, "min_len": 5,
        "max_len": 5, "strategy": "viral_hook"})
    assert g.status_code == 200
    job = g.json()
    assert job["success"] is True, job
    assert job["data"]["status"] == "done"
    assert len(job["data"]["result"]["clip_ids"]) == 2

    lst = client.get("/api/clips", params={"master_video_id": vid}).json()
    assert lst["success"] is True
    assert lst["data"]["count"] == 2
    first = lst["data"]["items"][0]
    assert first["s3_url"].startswith("/media/") or first["s3_url"].startswith("http")
    assert first["status"] == "draft"

    got = client.get(f"/api/clips/{first['id']}").json()
    assert got["success"] is True

    upd = client.put(f"/api/clips/{first['id']}", json={
        "title": "New title", "hashtags": ["shorts", "viral"],
        "status": "approved"}).json()
    assert upd["success"] is True
    assert upd["data"]["title"] == "New title"
    assert upd["data"]["status"] == "approved"


def test_generate_bad_video(client):
    r = client.post("/api/clips/generate", json={"master_video_id": "0" * 32})
    assert r.json()["success"] is False


def test_clip_404_and_bad_status(client):
    assert client.get("/api/clips/" + "0" * 32).json()["success"] is False
    vid = _make_video(client)
    g = client.post("/api/clips/generate", json={"master_video_id": vid, "count": 1})
    cid = g.json()["data"]["result"]["clip_ids"][0]
    bad = client.put(f"/api/clips/{cid}", json={"status": "nope"}).json()
    assert bad["success"] is False
