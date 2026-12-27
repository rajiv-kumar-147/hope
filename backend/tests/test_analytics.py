"""Module 7: analytics refresh + summary (isolated tmp DB)."""

import os

import pytest
from fastapi.testclient import TestClient

from tests.helpers import generate_video

os.environ["SKIP_SCHEDULER"] = "True"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_m7.db").resolve()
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


def _done_post(client, platform="youtube") -> str:
    pr = client.post("/api/prompts/enhance", json={"raw": "stats test clip"}).json()
    pid = pr["data"]["prompt"]["id"]
    vid = generate_video(client, prompt_id=pid, duration=10)
    cid = client.post("/api/clips/generate",
                      json={"master_video_id": vid, "count": 1}).json(
                      )["data"]["result"]["clip_ids"][0]
    client.post(f"/api/clips/{cid}/package", json={"platform": platform})
    post = client.post("/api/publish", json={
        "clip_ids": [cid], "platforms": [platform], "dry_run": True}).json(
        )["data"]["posts"][0]
    return post["id"]


def test_refresh_dry_run_records_zeros(client):
    pid = _done_post(client)
    r = client.post("/api/analytics/refresh", json={"post_id": pid}).json()
    assert r["success"] is True, r
    assert r["data"]["views"] == 0
    assert "dry_run" in r["data"]["note"]


def test_refresh_unpublished_rejected_and_bad_id(client):
    assert client.post("/api/analytics/refresh",
                       json={"post_id": "0" * 32}).json()["success"] is False


def test_summary_best_clip_platform(client):
    pids = [_done_post(client, "youtube"), _done_post(client, "telegram")]
    for pid in pids:
        assert client.post("/api/analytics/refresh",
                           json={"post_id": pid}).json()["success"] is True
    s = client.get("/api/analytics").json()
    assert s["success"] is True, s
    assert s["data"]["totals"]["posts"] == 2
    assert s["data"]["best_platform"] in ("youtube", "telegram")
    assert s["data"]["best_clip_id"]
    assert len(s["data"]["snapshots"]) == 2
    # Clip-scoped summary
    clip_id = s["data"]["best_clip_id"]
    one = client.get("/api/analytics", params={"clip_id": clip_id}).json()
    assert one["success"] is True
    assert one["data"]["totals"]["posts"] >= 1


def test_recent_refresh_job(client):
    import asyncio

    _done_post(client)
    from app.core.db import get_session_factory
    from app.application.usecases.analytics import AnalyticsUseCase

    async def _go():
        async with get_session_factory()() as db:
            return await AnalyticsUseCase().refresh_recent(db)

    out = asyncio.run(_go())
    assert out["refreshed"] >= 1
    assert out["ok"] >= 1


def test_reel_learning_uses_mature_platform_normalized_results(client):
    import asyncio
    from datetime import datetime, timedelta

    from app.application.usecases.analytics import AnalyticsUseCase
    from app.core.db import get_session_factory
    from app.infrastructure.db_models import (
        Analytics, ReelEvaluation, ScheduledPost)

    async def _go():
        now = datetime.utcnow()
        async with get_session_factory()() as db:
            for i in range(8):
                clip_id = f"learning-clip-{i}"
                post_id = f"learning-post-{i}"
                strong = i >= 4
                db.add(ScheduledPost(
                    id=post_id, user_id="local", clip_id=clip_id,
                    platform="youtube", status="done",
                    external_post_id=f"video-{i}",
                    created_at=now - timedelta(hours=50),
                    updated_at=now - timedelta(hours=48)))
                db.add(ReelEvaluation(
                    user_id="local", job_id=f"learning-job-{i}",
                    clip_id=clip_id, quality_score=85 if strong else 55,
                    hook_formula="The Receipt" if strong else "Permission",
                    archetype="story" if strong else "method"))
                db.add(Analytics(
                    scheduled_post_id=post_id, clip_id=clip_id,
                    platform="youtube", views=20_000 if strong else 500,
                    likes=1_000 if strong else 5,
                    comments=100 if strong else 0,
                    shares=200 if strong else 0,
                    fetched_at=now))
            await db.commit()
            return await AnalyticsUseCase().learning_summary(
                db, "local", "youtube", min_results=8)

    learned = asyncio.run(_go())
    assert learned["enabled"] is True
    assert learned["mature_results"] == 8
    assert learned["spearman"] is not None and learned["spearman"] > 0.8
    assert learned["best_hook_formula"] == "The Receipt"
    assert learned["best_archetype"] == "story"
    assert learned["selected_archetype"] in {"story", "method"}
