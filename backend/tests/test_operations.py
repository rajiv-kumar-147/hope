"""Normalized, secret-free operations feed and frontend assets."""

import asyncio
import os

import pytest
from fastapi.testclient import TestClient

os.environ["SKIP_SCHEDULER"] = "True"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_operations.db").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    from app.core import config as cfg
    from app.core import db as dbmod

    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None
    asyncio.run(dbmod.init_db())
    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as test_client:
        yield test_client
    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None


def _seed():
    from app.core.db import get_session_factory
    from app.infrastructure.db_models import Job, WorkflowJob

    async def go():
        async with get_session_factory()() as db:
            db.add(Job(id="generic-active", type="friend_fetch", status="running",
                       progress=30, checkpoint="Downloading", payload={"api_key": "do-not-show"}))
            db.add(WorkflowJob(id="workflow-failed", state="FAILED", movie_title="Failed reel",
                               payload={"kind": "faceless", "access_token": "do-not-show"},
                               result={"stage": "voice", "progress": 100},
                               error="authorization=do-not-show provider failed"))
            await db.commit()
    asyncio.run(go())


def test_operations_filters_active_and_normalizes(client):
    _seed()
    data = client.get("/api/operations", params={"status": "active"}).json()["data"]
    assert data["count"] == 1
    assert data["items"][0]["id"] == "generic-active"
    assert data["items"][0]["kind"] == "job"
    assert data["items"][0]["status_group"] == "active"

    failed = client.get("/api/operations", params={"status": "failed"}).json()["data"]
    assert failed["count"] == 1
    assert failed["items"][0]["id"] == "workflow-failed"


def test_operation_detail_redacts_secrets(client):
    _seed()
    response = client.get("/api/operations/workflow/workflow-failed").json()
    assert response["success"] is True
    rendered = str(response)
    assert "do-not-show" not in rendered
    assert "[redacted]" in rendered
    assert response["data"]["allowed_actions"] == ["retry"]


def test_frontend_assets_are_served(client):
    index = client.get("/")
    script = client.get("/assets/js/app.js")
    style = client.get("/assets/styles/tokens.css")
    assert index.status_code == script.status_code == style.status_code == 200
    assert "type=\"module\"" in index.text
    assert "renderOverview" in script.text
