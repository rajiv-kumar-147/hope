"""Module 6: publish schedule/list/cancel + retry/dead-letter (isolated tmp DB)."""

import os

import pytest
from fastapi.testclient import TestClient

os.environ["SKIP_SCHEDULER"] = "True"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_m6.db").resolve()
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


def _packaged_clip(client) -> str:
    pr = client.post("/api/prompts/enhance", json={
        "raw": "sci-fi trailer breakdown", "style": "Cinematic"}).json()
    pid = pr["data"]["prompt"]["id"]
    vid = client.post("/api/videos/generate",
                      json={"prompt_id": pid, "duration": 10}).json(
                      )["data"]["result"]["master_video_id"]
    cid = client.post("/api/clips/generate",
                      json={"master_video_id": vid, "count": 1}).json(
                      )["data"]["result"]["clip_ids"][0]
    client.post(f"/api/clips/{cid}/package", json={"platform": "youtube"})
    return cid


def test_dry_run_now_completes(client):
    cid = _packaged_clip(client)
    r = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": ["youtube"], "dry_run": True}).json()
    assert r["success"] is True, r
    assert r["data"]["posts"][0]["status"] == "done"
    assert r["data"]["posts"][0]["external_post_id"] == "dry_run"


def test_factory_registers_all_platforms():
    from app.infrastructure.publishers import factory as pub_factory

    assert set(pub_factory.PLATFORMS) == {
        "facebook", "instagram", "youtube", "tiktok", "telegram"}
    for name in pub_factory.PLATFORMS:
        assert pub_factory.create(name).platform == name
    try:
        pub_factory.create("myspace")
        raise AssertionError("should have raised")
    except ValueError:
        pass


def test_youtube_body_is_multipart_related():
    from app.infrastructure.publishers.youtube import build_multipart_related

    body, ctype = build_multipart_related(
        {"snippet": {"title": "t"}}, b"\x00\x00video")
    assert ctype.startswith('multipart/related; boundary="')
    assert b"application/json" in body
    assert b"video/mp4" in body
    assert b"\x00\x00video" in body


def test_telegram_dry_run_and_real_needs_config(client):
    cid = _packaged_clip(client)
    dry = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": ["telegram"], "dry_run": True}).json()
    assert dry["success"] is True, dry
    assert dry["data"]["posts"][0]["status"] == "done"
    real = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": ["telegram"]}).json()
    assert real["success"] is True
    post = real["data"]["posts"][0]
    assert post["status"] in ("queued", "dead")
    assert "telegram not configured" in (post["error"] or "")
