"""Facebook Page/video Insights sync, ranking, and next-reel feedback."""

import asyncio
import os

import httpx
import pytest
from fastapi.testclient import TestClient

os.environ["SKIP_SCHEDULER"] = "True"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_fb.db").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    from app.core import config as cfg
    from app.core import db as dbmod

    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None
    asyncio.run(dbmod.init_db())
    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c
    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None


def _mock_graph_payload():
    return {
        "page": {
            "id": "1456876480833672",
            "name": "Entertainment Adda",
            "followers": 12,
            "fans": 10,
            "link": "https://www.facebook.com/1456876480833672",
            "picture_url": "",
        },
        "videos": [
            {
                "video_id": "v1", "title": "Money fact reel",
                "description": "They hid this room for 50 years. The final wall? I did not expect it.",
                "permalink_url": "https://www.facebook.com/reel/v1",
                "created_time": None, "length_seconds": 28.0,
                "views": 500, "likes": 40, "comments": 5, "shares": 0,
                "play_count": 510, "avg_watch_ms": 22000, "view_time_ms": 11000000,
            },
            {
                "video_id": "v2", "title": "Second reel",
                "description": "Another hook.",
                "permalink_url": "https://www.facebook.com/reel/v2",
                "created_time": None, "length_seconds": 30.0,
                "views": 120, "likes": 3, "comments": 1, "shares": 0,
                "play_count": 0, "avg_watch_ms": 0, "view_time_ms": 0,
            },
            {
                "video_id": "v3", "title": "", "description": "No title video edge case",
                "permalink_url": "", "created_time": None,
                "length_seconds": 20.0, "views": 80, "likes": 2,
                "comments": 0, "shares": 0, "play_count": 0,
                "avg_watch_ms": 0, "view_time_ms": 0,
            },
        ],
        "video_count": 3,
        "total_video_views": 700,
        "page_insights": {
            "period_days": 7, "period_views": 900,
            "period_video_views": 700, "period_page_views": 20,
            "period_engagements": 50, "period_new_follows": 4,
            "follows": 12, "daily": {"views": [{"date": "2026-12-28", "value": 900}], "video_views": []},
        },
        "note": "",
        "fetched_at": None,
    }


def test_facebook_sync_leaderboard_and_recommendation(client, monkeypatch):
    from app.core import config as cfg

    monkeypatch.setenv("FACEBOOK_PAGE_ID", "1456876480833672")
    monkeypatch.setenv("FACEBOOK_PAGE_TOKEN", "test-token")
    cfg.get_settings.cache_clear()
    payload = _mock_graph_payload()

    async def fake_fetch(*args, **kwargs):
        return payload

    monkeypatch.setattr(
        "app.application.usecases.analytics.fetchers.fetch_facebook_insights",
        fake_fetch)
    r = client.post("/api/analytics/facebook/sync", json={"period_days": 7}).json()
    assert r["success"] is True, r
    fb = r["data"]
    assert fb["has_data"] is True
    assert fb["page"]["page_name"] == "Entertainment Adda"
    assert fb["page"]["period_views"] == 900
    assert [v["video_id"] for v in fb["videos"]] == ["v1", "v2", "v3"]
    assert fb["videos"][0]["views"] == 500
    assert fb["recommendation"]["available"] is True
    assert "Money fact reel" in fb["recommendation"]["suggested_topic"]
    assert "They hid this room for 50 years" in fb["recommendation"]["suggested_hook"]

    # Sync again: existing rows are updated, not duplicated.
    r2 = client.post("/api/analytics/facebook/sync", json={}).json()
    assert r2["success"] is True
    assert len(r2["data"]["videos"]) == 3

    summary = client.get("/api/analytics").json()
    assert summary["success"] is True
    assert summary["data"]["facebook_insights"]["page"]["video_count"] == 3
    assert summary["data"]["facebook_insights"]["recommendation"]["available"] is True

    # Learning brief receives observed Facebook evidence for next-reel scripts.
    from app.application.usecases.analytics import AnalyticsUseCase
    from app.core.db import get_session_factory

    async def brief():
        async with get_session_factory()() as db:
            return await AnalyticsUseCase().learning_brief(db, "local", "facebook")

    text = asyncio.run(brief())
    assert "Facebook Page observed performance" in text
    assert "Money fact reel" in text
    assert "not a view guarantee" in text


def test_facebook_sync_unconfigured_returns_clean_error(client, monkeypatch):
    from app.core import config as cfg

    monkeypatch.setenv("FACEBOOK_PAGE_ID", "")
    monkeypatch.setenv("FACEBOOK_PAGE_TOKEN", "")
    cfg.get_settings.cache_clear()
    r = client.post("/api/analytics/facebook/sync", json={}).json()
    assert r["success"] is False
    assert "not configured" in r["error"]["message"]


def test_facebook_insights_fetcher_pagination_and_metric_fallback():
    from app.infrastructure.analytics import fetchers

    calls = {"videos": 0, "video_insights": []}

    def handler(request: httpx.Request) -> httpx.Response:
        url = request.url
        path = url.path
        params = request.url.params
        if path.endswith("/page1"):
            return httpx.Response(200, json={
                "id": "page1", "name": "Page", "followers_count": 5,
                "fan_count": 4, "link": "/page1", "picture": {"data": {"url": ""}}})
        if path.endswith("/page1/videos"):
            calls["videos"] += 1
            if calls["videos"] == 1:
                return httpx.Response(200, json={
                    "data": [{"id": "v1", "title": "One", "views": 30}],
                    "paging": {"cursors": {"after": "c2"}, "next": "https://next"}})
            assert params.get("after") == "c2"
            return httpx.Response(200, json={
                "data": [{"id": "v2", "title": "Two", "views": 90}],
                "paging": {"cursors": {}}})
        if path.endswith("/page1/insights"):
            if "," in (params.get("metric") or ""):
                return httpx.Response(400, json={"error": {"message": "invalid metric"}})
            metric = params.get("metric")
            if metric == "page_media_view":
                return httpx.Response(200, json={"data": [{
                    "name": metric, "values": [{"value": 77, "end_time": "2026-12-28T00:00:00+0000"}]}]})
            return httpx.Response(400, json={"error": {"message": "invalid metric"}})
        if path.endswith("/v2/video_insights"):
            if "," in (params.get("metric") or ""):
                return httpx.Response(400, json={"error": {"message": "bad metric"}})
            metric = params.get("metric")
            if metric == "blue_reels_play_count":
                return httpx.Response(200, json={"data": [{
                    "name": metric, "values": [{"value": 88}]}]})
            if metric == "post_video_avg_time_watched":
                return httpx.Response(500, json={"error": {"message": "unknown"}})
            return httpx.Response(200, json={"data": []})
        return httpx.Response(404, json={"error": {"message": f"unexpected {path}"}})

    async def go():
        async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)) as c:
            return await fetchers.fetch_facebook_insights(
                "page1", "secret-token", client=c, period_days=7)

    data = asyncio.run(go())
    assert [v["video_id"] for v in data["videos"]] == ["v2", "v1"]
    assert data["videos"][0]["views"] == 90
    assert data["videos"][0]["play_count"] == 88
    assert data["videos"][0]["avg_watch_ms"] == 0
    assert data["page_insights"]["period_views"] == 77
    assert data["page_insights"]["period_engagements"] == 0
    assert "invalid metric" not in data["note"]

    # Token must be redacted from fallback error messages.
    async def fail():
        async with httpx.AsyncClient(transport=httpx.MockTransport(
                lambda request: httpx.Response(400, json={
                    "error": {"message": "bad token secret-token"}}))) as c:
            return await fetchers.fetch_facebook("v1", "secret-token", client=c)

    failed = asyncio.run(fail())
    assert failed["views"] == 0
    assert "secret-token" not in failed["note"]
    assert "redacted" in failed["note"]
