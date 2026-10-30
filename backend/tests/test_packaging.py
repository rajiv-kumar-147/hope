"""Module 5: clip packaging (isolated tmp DB)."""

import os

import pytest
from fastapi.testclient import TestClient

os.environ["SKIP_SCHEDULER"] = "True"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_m5.db").resolve()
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


def _make_clip(client) -> str:
    pr = client.post("/api/prompts/enhance", json={
        "raw": "avengers endgame deleted scene", "style": "Cinematic"}).json()
    pid = pr["data"]["prompt"]["id"]
    vid = client.post("/api/videos/generate",
                      json={"prompt_id": pid, "duration": 10}).json(
                      )["data"]["result"]["master_video_id"]
    g = client.post("/api/clips/generate",
                    json={"master_video_id": vid, "count": 1}).json()
    return g["data"]["result"]["clip_ids"][0]


def test_package_youtube(client):
    cid = _make_clip(client)
    r = client.post(f"/api/clips/{cid}/package", json={"platform": "youtube"}).json()
    assert r["success"] is True, r
    assert len(r["data"]["title"]) <= 100
    assert 8 <= len(r["data"]["hashtags"]) <= 12
    assert "shorts" in r["data"]["hashtags"]
    assert r["data"]["llm"] in ("gemini", "groq", "template")
    got = client.get(f"/api/clips/{cid}").json()
    assert got["data"]["title"] == r["data"]["title"]
    assert got["data"]["description"]


def test_package_tiktok_tag(client):
    cid = _make_clip(client)
    r = client.post(f"/api/clips/{cid}/package", json={"platform": "tiktok"}).json()
    assert r["success"] is True
    assert "fyp" in r["data"]["hashtags"]


def test_package_telegram(client):
    cid = _make_clip(client)
    r = client.post(f"/api/clips/{cid}/package", json={"platform": "telegram"}).json()
    assert r["success"] is True
    assert "movies" in r["data"]["hashtags"]


def test_package_bad_clip(client):
    r = client.post("/api/clips/" + "0" * 32 + "/package", json={"platform": "youtube"})
    assert r.json()["success"] is False
