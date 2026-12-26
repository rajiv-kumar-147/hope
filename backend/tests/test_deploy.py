"""Deploy pack: dashboard serving + CORS + blueprint files (isolated tmp DB)."""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

os.environ["SKIP_SCHEDULER"] = "True"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_dep.db").resolve()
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


def test_dashboard_served(client):
    r = client.get("/")
    assert r.status_code == 200
    assert "Hope" in r.text
    assert "/api/" in r.text


def test_cors_allows_browser_dashboard(client):
    r = client.get("/healthz", headers={"Origin": "https://example.com"})
    assert r.status_code == 200
    assert r.headers.get("access-control-allow-origin") == "*"


def test_healthz_reports_all_publishers(client):
    pubs = client.get("/healthz").json()["publishers"]
    assert set(pubs) == {"facebook", "instagram", "youtube", "tiktok", "telegram"}


def test_blueprint_files_exist():
    from app.core.config import PROJECT_ROOT

    docker = (PROJECT_ROOT / "Dockerfile").read_text()
    assert "ffmpeg" in docker and "uvicorn app.main:app" in docker
    render = (PROJECT_ROOT / "render.yaml").read_text()
    assert "healthCheckPath: /healthz" in render and "R2_BUCKET" in render
    front = (PROJECT_ROOT / "frontend" / "index.html").read_text(encoding="utf-8")
    for marker in ("/api/trending", "/api/videos/generate",
                   "/api/clips/generate", "/api/publish", "/api/analytics"):
        assert marker in front, marker
