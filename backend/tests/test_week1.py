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
