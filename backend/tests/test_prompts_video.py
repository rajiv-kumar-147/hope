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
