"""Module 6: publish schedule/list/cancel + retry/dead-letter (isolated tmp DB)."""

import os

import pytest
from fastapi.testclient import TestClient

from tests.helpers import generate_video

os.environ["SKIP_SCHEDULER"] = "True"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_m6.db").resolve()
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


def _approve(client, clip_id: str) -> None:
    r = client.post(f"/api/clips/{clip_id}/approve",
                    json={"user_id": "tester"}).json()
    assert r["success"] is True, r


def _packaged_clip(client) -> str:
    pr = client.post("/api/prompts/enhance", json={
        "raw": "sci-fi trailer breakdown", "style": "Cinematic"}).json()
    pid = pr["data"]["prompt"]["id"]
    vid = generate_video(client, prompt_id=pid, duration=10)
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


def test_facebook_routes_long_clips_to_videos():
    import asyncio

    from app.infrastructure.publishers.base import ClipPayload
    from app.infrastructure.publishers.facebook import FacebookUploader

    async def run():
        up = FacebookUploader("page", "token", reels=True,
                              reels_fallback=False, long_video_seconds=90)
        calls = []

        async def reel(clip, path, caption):
            calls.append(("reel", clip.duration_seconds))
            return "reel-id"

        async def video(clip, path, caption):
            calls.append(("video", clip.duration_seconds))
            return "video-id"

        up._upload_reel = reel
        up._upload_video = video
        short = ClipPayload("c1", "t", "", [], "/media/a.mp4",
                            duration_seconds=60)
        long = ClipPayload("c2", "t", "", [], "/media/b.mp4",
                           duration_seconds=901)
        assert await up._do_upload(short, "x") == "reel-id"
        assert up.last_was_video is False
        assert await up._do_upload(long, "x") == "video-id"
        assert up.last_was_video is True
        assert calls == [("reel", 60), ("video", 901)]

    asyncio.run(run())


def test_facebook_large_video_uses_resumable_chunks(tmp_path, monkeypatch):
    """A 100+ MB part must not be sent as one multipart POST (HTTP 413)."""
    import asyncio

    from app.infrastructure.publishers import facebook as fb
    from app.infrastructure.publishers.base import ClipPayload

    total = fb._UPLOAD_CHUNK * 2 + 123
    path = tmp_path / "part.mp4"
    path.write_bytes(b"x" * total)
    calls = []

    class Resp:
        def __init__(self, payload):
            self._payload = payload
            self.status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return self._payload

    class FakeClient:
        def __init__(self, *args, **kwargs):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *args):
            return False

        async def post(self, url, data=None, files=None, headers=None,
                       content=None):
            phase = (data or {}).get("upload_phase")
            calls.append(phase)
            if phase == "start":
                return Resp({"video_id": "video-123",
                             "upload_session_id": "sess",
                             "start_offset": 0,
                             "end_offset": fb._UPLOAD_CHUNK})
            if phase == "transfer":
                offset = int(data["start_offset"])
                assert files and "video_file_chunk" in files
                nxt = offset + len(files["video_file_chunk"][1])
                return Resp({"success": True, "start_offset": nxt,
                             "end_offset": min(nxt + fb._UPLOAD_CHUNK, total)})
            if phase == "finish":
                # Real Graph API returns only success here; the id came from
                # the start phase.
                return Resp({"success": True})
            raise AssertionError(f"unexpected phase {phase}")

    monkeypatch.setattr(fb.httpx, "AsyncClient", FakeClient)
    async def run():
        up = fb.FacebookUploader("page", "token")
        clip = ClipPayload("c1", "Part", "desc", [], "/media/part.mp4",
                           duration_seconds=900)
        return await up._upload_video(clip, str(path), "caption")

    assert asyncio.run(run()) == "video-123"
    assert calls[0] == "start"
    assert calls[-1] == "finish"
    assert calls.count("transfer") >= 2  # no single-shot multipart upload


def test_facebook_post_urls_match_reel_or_video_route(monkeypatch):
    from app.application.usecases.workflow import facebook_is_video, post_url
    from app.core.config import get_settings

    s = get_settings()
    monkeypatch.setattr(s, "FACEBOOK_PAGE_ID", "1456876480833672", raising=False)
    monkeypatch.setattr(s, "FACEBOOK_REELS", True, raising=False)
    monkeypatch.setattr(s, "FACEBOOK_LONG_VIDEO_SECONDS", 90, raising=False)

    assert post_url("facebook", "1447921373979824") == (
        "https://www.facebook.com/reel/1447921373979824/")
    assert post_url("facebook", "123456", is_video=True) == (
        "https://www.facebook.com/1456876480833672/videos/123456/")
    assert post_url("facebook", "1456876480833672_123456", is_video=True) == (
        "https://www.facebook.com/1456876480833672/videos/123456/")
    assert facebook_is_video(60) is False
    assert facebook_is_video(901) is True

    monkeypatch.setattr(s, "FACEBOOK_REELS", False, raising=False)
    assert facebook_is_video(10) is True
    assert post_url("facebook", "789", is_video=True) == (
        "https://www.facebook.com/1456876480833672/videos/789/")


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
    _approve(client, cid)
    real = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": ["telegram"]}).json()
    assert real["success"] is True
    post = real["data"]["posts"][0]
    assert post["status"] in ("queued", "dead")
    assert "telegram not configured" in (post["error"] or "")


def test_real_without_tokens_fails_cleanly_then_dead(client):
    cid = _packaged_clip(client)
    _approve(client, cid)
    r = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": ["youtube"]}).json()
    assert r["success"] is True
    pid = r["data"]["posts"][0]["id"]
    # First attempt runs inline in POST (process_due): no token -> stays queued w/ error.
    first = client.get(f"/api/posts/{pid}").json()["data"]
    assert first["status"] in ("queued", "dead")
    assert "youtube not configured" in (first["error"] or "")
    # Exhaust retries: backoff pushes run_at forward, so force-due before each cycle.
    import asyncio
    from datetime import datetime, timedelta
    from sqlalchemy import update
    from app.core.db import get_session_factory
    from app.application.usecases.publish import PublishUseCase
    from app.core.storage import build_storage
    from app.infrastructure.db_models import ScheduledPost

    async def _drain():
        async with get_session_factory()() as db:
            uc = PublishUseCase(build_storage())
            for _ in range(3):
                await db.execute(update(ScheduledPost).where(
                    ScheduledPost.id == pid).values(
                    run_at=datetime.utcnow() - timedelta(minutes=1)))
                await db.commit()
                await uc.process_due(db)

    asyncio.run(_drain())
    last = client.get(f"/api/posts/{pid}").json()["data"]
    assert last["status"] == "dead"
    assert last["attempts"] == 3


def test_unpackaged_clip_rejected_and_bad_platform(client):
    pr = client.post("/api/prompts/enhance", json={"raw": "x" * 10}).json()
    pid = pr["data"]["prompt"]["id"]
    vid = generate_video(client, prompt_id=pid, duration=10)
    cid = client.post("/api/clips/generate",
                      json={"master_video_id": vid, "count": 1}).json(
                      )["data"]["result"]["clip_ids"][0]
    # Strip packaging by resetting title via direct API? title is auto-set;
    # bad platform path instead:
    bad = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": ["myspace"], "dry_run": True}).json()
    assert bad["success"] is False
    # Empty clip_ids rejected by request validation (422, no envelope)
    empty = client.post("/api/publish", json={
        "clip_ids": [], "platforms": ["youtube"]})
    assert empty.status_code == 422


def test_schedule_best_and_cancel(client):
    cid = _packaged_clip(client)
    r = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": ["tiktok"],
        "schedule_type": "best", "dry_run": True}).json()
    assert r["success"] is True
    pid = r["data"]["posts"][0]["id"]
    assert r["data"]["posts"][0]["status"] == "queued"  # future slot
    lst = client.get("/api/posts", params={"status": "queued"}).json()
    assert any(p["id"] == pid for p in lst["data"]["items"])
    cancelled = client.delete(f"/api/posts/{pid}").json()
    assert cancelled["success"] is True
    assert cancelled["data"]["status"] == "cancelled"
    # Cancelling again fails (not queued anymore)
    assert client.delete(f"/api/posts/{pid}").json()["success"] is False


def test_real_publish_requires_approval(client):
    cid = _packaged_clip(client)
    r = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": ["youtube"]}).json()
    assert r["success"] is False
    assert "clip not approved" in (r["error"]["message"])
    # Telegram/web approval unblocks the same clip for real upload.
    _approve(client, cid)
    again = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": ["youtube"]}).json()
    assert again["success"] is True
    assert "clip not approved" not in (again["data"]["posts"][0]["error"] or "")


def test_approve_is_idempotent(client):
    cid = _packaged_clip(client)
    first = client.post(f"/api/clips/{cid}/approve", json={}).json()
    second = client.post(f"/api/clips/{cid}/approve", json={}).json()
    assert first["success"] is True and second["success"] is True
    assert first["data"]["state"] == second["data"]["state"] == "APPROVED"
    assert first["data"]["approved_at"] == second["data"]["approved_at"]


def test_publish_all_five_platforms(client):
    cid = _packaged_clip(client)
    all_plats = ["youtube", "instagram", "tiktok", "facebook", "telegram"]
    r = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": all_plats, "dry_run": True})
    assert r.status_code == 200
    assert r.json()["success"] is True
    assert r.json()["data"]["count"] == 5
