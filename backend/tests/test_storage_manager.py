"""Storage manager: inventory categories, guarded deletion, cleanup, API."""

import asyncio
import os
from datetime import datetime, timedelta

import pytest
from sqlalchemy import select
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.application.usecases.storage_manager import StorageUseCase
from app.core.db import Base
from app.core.storage import Storage
from app.infrastructure.db_models import (Clip, MasterVideo, MoviePart,
                                          ScheduledPost, Source)


def _touch(path, size=10, age_hours=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"x" * size)
    if age_hours:
        stamp = (datetime.utcnow() - timedelta(hours=age_hours)).timestamp()
        os.utime(path, (stamp, stamp))


async def _open(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'storage_mgr.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_inventory_categories_and_sizes(tmp_path):
    media = tmp_path / "media"
    storage = Storage(local_dir=str(media))

    async def run():
        engine, session = await _open(tmp_path)
        _touch(media / "movie.mp4", 10)
        _touch(media / "movie.jpg", 3)
        _touch(media / "clip.mp4", 20)
        _touch(media / "clip.jpg", 4)
        _touch(media / "master.mp4", 30)
        _touch(media / "part-full.mp4", 25)
        _touch(media / "orphan.mp4", 5)
        async with session() as db:
            db.add(Source(id="s1", user_id="u", type="movie", title="Big Movie",
                          video_url="/media/movie.mp4",
                          thumbnail="/media/movie.jpg"))
            db.add(Clip(id="c1", user_id="u", master_video_id="m1",
                        title="Reel clip", s3_url="/media/clip.mp4",
                        thumb="/media/clip.jpg"))
            db.add(MasterVideo(id="m1", user_id="u", s3_url="/media/master.mp4"))
            db.add(MoviePart(id="p1", workflow_job_id="w1", part=1,
                             long_clip_id="cl", long_url="/media/part-full.mp4",
                             long_status="uploaded", reel_status="uploaded"))
            await db.commit()

            uc = StorageUseCase(storage)
            out = await uc.overview(db)
            summary = out["summary"]
            by_key = {row["key"]: row for row in summary["categories"]}
            assert by_key["movies"]["bytes"] == 10
            assert by_key["clips"]["bytes"] == 45
            assert by_key["videos"]["bytes"] == 30
            assert by_key["thumbnails"]["bytes"] == 7
            assert by_key["orphans"]["bytes"] == 5
            assert summary["managed_bytes"] == 97
            assert summary["orphan_bytes"] == 5
            assert summary["total_bytes"] == 97
            assert out["total_assets"] == 7

            clips = await uc.overview(db, kind="clips")
            assert [a["size_bytes"] for a in clips["assets"]] == [25, 20]
            found = await uc.overview(db, q="big movie")
            names = {a["name"] for a in found["assets"]}
            assert names == {"movie.mp4", "movie.jpg"}
            movie = next(a for a in found["assets"] if a["name"] == "movie.mp4")
            assert movie["category"] == "movies"
        await engine.dispose()

    asyncio.run(run())


def test_guarded_delete_clears_db_and_blocks_active_work(tmp_path):
    media = tmp_path / "media"
    storage = Storage(local_dir=str(media))

    async def run():
        engine, session = await _open(tmp_path)
        _touch(media / "movie.mp4", 10)
        _touch(media / "movie.jpg", 3)
        _touch(media / "clip.mp4", 20)
        _touch(media / "clip.jpg", 4)
        _touch(media / "busy.mp4", 8)
        async with session() as db:
            db.add(Source(id="s1", user_id="u", type="upload", title="Movie",
                          video_url="/media/movie.mp4",
                          thumbnail="/media/movie.jpg"))
            db.add(Clip(id="c1", user_id="u", master_video_id="m1",
                        s3_url="/media/clip.mp4", thumb="/media/clip.jpg"))
            db.add(Clip(id="c2", user_id="u", master_video_id="m1",
                        s3_url="/media/busy.mp4"))
            db.add(ScheduledPost(clip_id="c2", platform="youtube",
                                 status="queued", run_at=datetime.utcnow()))
            await db.commit()

            uc = StorageUseCase(storage)
            out = await uc.delete_file(db, "/media/clip.mp4")
            assert out["deleted"] is True
            assert out["bytes_freed"] == 24
            assert not (media / "clip.mp4").exists()
            assert not (media / "clip.jpg").exists()
            clip = (await db.execute(
                select(Clip).where(Clip.id == "c1"))).scalars().first()
            assert clip.s3_url == "" and clip.thumb == ""

            with pytest.raises(ValueError, match="in use"):
                await uc.delete_file(db, "/media/busy.mp4")
            assert (media / "busy.mp4").is_file()
            forced = await uc.delete_file(db, "/media/busy.mp4", force=True)
            assert forced["deleted"] is True
            assert not (media / "busy.mp4").exists()

            source = await uc.delete_file(db, "/media/movie.mp4")
            assert source["deleted"] is True
            assert not (media / "movie.mp4").exists()
            assert not (media / "movie.jpg").exists()
            src = (await db.execute(
                select(Source).where(Source.id == "s1"))).scalars().first()
            assert src.video_url == "" and src.thumbnail == ""

            for bad in ("https://cdn.example/x.mp4", "/media/../secret.mp4", ""):
                with pytest.raises(ValueError):
                    await uc.delete_file(db, bad)
        await engine.dispose()

    asyncio.run(run())


def test_bulk_delete_and_orphan_cleanup_keeps_movie_part(tmp_path):
    media = tmp_path / "media"
    storage = Storage(local_dir=str(media))

    async def run():
        engine, session = await _open(tmp_path)
        _touch(media / "a.mp4", 6)
        _touch(media / "b.mp4", 7)
        _touch(media / "old-orphan.mp4", 5, age_hours=72)
        _touch(media / "part.mp4", 9, age_hours=72)
        async with session() as db:
            db.add(MoviePart(id="p1", workflow_job_id="w1", part=2,
                             long_clip_id="cl", long_url="/media/part.mp4",
                             long_status="uploaded", reel_status="uploaded"))
            await db.commit()

            uc = StorageUseCase(storage)
            out = await uc.delete_files(db, ["/media/a.mp4", "/media/b.mp4",
                                             "/media/missing.mp4"])
            assert out["deleted"] == 2
            assert out["bytes_freed"] == 13
            assert out["errors"] == []
            assert not (media / "a.mp4").exists()
            assert not (media / "b.mp4").exists()

            preview = await uc.cleanup_orphans(
                db, older_than_hours=48, dry_run=True)
            assert preview["purged"] == 1
            assert (media / "old-orphan.mp4").is_file()
            done = await uc.cleanup_orphans(
                db, older_than_hours=48, dry_run=False)
            assert done["purged"] == 1
            assert not (media / "old-orphan.mp4").exists()
            assert (media / "part.mp4").is_file()
        await engine.dispose()

    asyncio.run(run())


@pytest.fixture()
def client(tmp_path, monkeypatch):
    from fastapi.testclient import TestClient

    media = (tmp_path / "media").resolve()
    media.mkdir()
    db_file = (tmp_path / "hope_storage.db").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(media))
    from app.core import config as cfg
    from app.core import db as dbmod

    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None
    asyncio.run(dbmod.init_db())
    from app.main import app

    with TestClient(app, raise_server_exceptions=False) as c:
        yield c, media
    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None


def test_storage_api_endpoints(client):
    c, media = client
    _touch(media / "movie.mp4", 12)
    r = c.post("/api/sources", json={
        "type": "upload", "title": "API movie",
        "video_url": "/media/movie.mp4"})
    assert r.json()["success"] is True

    overview = c.get("/api/storage").json()
    assert overview["success"] is True, overview
    data = overview["data"]
    assert data["summary"]["total_bytes"] == 12
    assert data["assets"][0]["name"] == "movie.mp4"
    assert data["assets"][0]["category"] == "movies"

    rejected = c.post("/api/storage/delete", json={
        "url": "/media/../movie.mp4"}).json()
    assert rejected["success"] is False

    preview = c.post("/api/storage/cleanup", json={"dry_run": True}).json()
    assert preview["success"] is True

    deleted = c.post("/api/storage/delete", json={
        "url": "/media/movie.mp4"}).json()
    assert deleted["success"] is True, deleted
    assert deleted["data"]["bytes_freed"] == 12
    assert not (media / "movie.mp4").exists()
    after = c.get("/api/storage").json()["data"]
    assert after["summary"]["total_bytes"] == 0
    assert after["assets"] == []
    sources = c.get("/api/sources").json()["data"]
    assert sources[0]["video_url"] == ""

    empty = c.post("/api/storage/bulk-delete", json={"urls": []}).json()
    assert empty["success"] is False
    sweep = c.post("/api/storage/retention", json={"dry_run": True}).json()
    assert sweep["success"] is True
