"""Week 1 regression: trending/sources/telegram/jobs + core fallbacks.

Isolated: each run uses a tmp SQLite file so the dev DB is never touched.
Run:  pytest -q   (from backend/, or Hope/ with --rootdir backend)
"""

import os
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

os.environ["SKIP_SCHEDULER"] = "True"


@pytest.fixture()
def client(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_test.db").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    # Fresh settings + fresh engine so the tmp URL actually takes effect.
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


def test_healthz(client):
    r = client.get("/healthz")
    assert r.status_code == 200
    body = r.json()
    assert body["ok"] is True
    assert body["storage"] in ("local", "r2")


def test_paths_anchored_to_project_root():
    """Relative ./data/... must resolve under Hope/, never backend/data/ via CWD."""
    from app.core.config import PROJECT_ROOT, get_settings

    get_settings.cache_clear()
    s = get_settings()
    assert Path(s.LOCAL_STORAGE_DIR).is_absolute()
    assert str(Path(s.LOCAL_STORAGE_DIR)).startswith(str(PROJECT_ROOT))
    assert "backend" + os.sep + "data" not in s.LOCAL_STORAGE_DIR.replace("/", os.sep)
    assert PROJECT_ROOT.name == "Hope"


def test_trending_graceful_no_keys(client):
    r = client.get("/api/trending", params={"region": "IN", "limit": 5})
    assert r.status_code == 200
    body = r.json()
    assert body["success"] is True
    assert body["data"]["origin"] in ("cache", "live", "fallback")


def test_search_empty_no_keys(client):
    r = client.get("/api/search", params={"q": "test"})
    assert r.status_code == 200
    assert r.json()["success"] is True


def test_sources_crud_and_validation(client):
    bad = client.post("/api/sources", json={"type": "nope", "title": "x"})
    assert bad.json()["success"] is False

    ok = client.post("/api/sources", json={
        "type": "movie", "title": "Verify", "video_url": "http://x", "metadata": {}})
    assert ok.status_code == 200
    assert ok.json()["success"] is True
    sid = ok.json()["data"]["id"]
    assert sid

    lst = client.get("/api/sources")
    assert any(row["id"] == sid for row in lst.json()["data"])


def test_upload_small_file(client):
    files = {"file": ("t.mp4", b"12345", "video/mp4")}
    r = client.post("/api/sources/upload", files=files)
    assert r.status_code == 200
    assert r.json()["success"] is True
    url = r.json()["data"]["video_url"]
    assert url.startswith("/media/") or url.startswith("http")


def test_jobs_404(client):
    r = client.get("/api/jobs/00000000000000000000000000000000")
    assert r.json()["success"] is False
    assert r.json()["error"]["code"] == "not_found"


def test_telegram_unconfigured_fails_cleanly(client, monkeypatch):
    monkeypatch.setenv("TG_API_ID", "0")
    monkeypatch.setenv("TELEGRAM_SESSION_STRING", "")
    from app.core import config as cfg
    cfg.get_settings.cache_clear()

    r1 = client.post("/api/telegram/friend/search", json={"query": "Kalki"})
    assert r1.json()["success"] is False
    r2 = client.post("/api/telegram/channel/fetch", json={"file_id": "x"})
    assert r2.json()["success"] is False

    cfg.get_settings.cache_clear()


def test_cache_and_security():
    import asyncio

    from app.core.cache import Cache
    from app.core import security as sec

    async def _go():
        c = Cache()
        assert c.backend == "memory"
        await c.set_json("k1", {"a": 1}, 60)
        assert await c.get_json("k1") == {"a": 1}

    asyncio.run(_go())
    assert sec.decrypt_str(sec.encrypt_str("tok123")) == "tok123"
