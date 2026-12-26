"""Retention guards: sequences, workflows, queued platforms, orphans."""

import asyncio
import os
from datetime import datetime, timedelta

from sqlalchemy import select, update
from sqlalchemy.ext.asyncio import async_sessionmaker, create_async_engine

from app.application.usecases.retention import RetentionUseCase
from app.core.db import Base
from app.core.storage import Storage
from app.infrastructure.db_models import (Clip, MovieSequence, ScheduledPost,
                                          Source)


def _touch(path, age_hours=0):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(b"video-bytes")
    if age_hours:
        stamp = (datetime.utcnow() - timedelta(hours=age_hours)).timestamp()
        os.utime(path, (stamp, stamp))


async def _open(tmp_path):
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{(tmp_path / 'retention.db').as_posix()}")
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    return engine, async_sessionmaker(engine, expire_on_commit=False)


def test_source_waits_for_active_sequence_then_is_deleted(tmp_path):
    media = tmp_path / "media"
    storage = Storage(local_dir=str(media))

    async def run():
        engine, session = await _open(tmp_path)
        _touch(media / "movie.mp4")
        async with session() as db:
            db.add(Source(id="s1", user_id="u", type="telegram",
                          title="Movie", video_url="/media/movie.mp4"))
            db.add(Clip(id="c1", user_id="u", master_video_id="s1",
                        s3_url="/media/clip.mp4", created_at=datetime.utcnow()))
            db.add(MovieSequence(user_id="u", series_key="movie", source_id="s1",
                                 status="in_progress"))
            await db.commit()

            uc = RetentionUseCase(storage)
            first = await uc.sweep_sources(db)
            assert first["purged"] == 0
            assert first["reasons"]["sequence_active"] == 1
            assert (media / "movie.mp4").is_file()

            await db.execute(update(MovieSequence).values(status="completed"))
            await db.commit()
            second = await uc.sweep_sources(db)
            assert second["purged"] == 1
            assert not (media / "movie.mp4").exists()
            source = (await db.execute(
                select(Source).where(Source.id == "s1"))).scalars().first()
            assert source.video_url == ""
            assert source.metadata_json["retention"]["bytes"] == 11
        await engine.dispose()

    asyncio.run(run())


def test_clip_waits_for_every_platform_and_real_success(tmp_path):
    media = tmp_path / "media"
    storage = Storage(local_dir=str(media))

    async def run():
        engine, session = await _open(tmp_path)
        _touch(media / "clip.mp4")
        _touch(media / "clip.jpg")
        _touch(media / "dry.mp4")
        async with session() as db:
            now = datetime.utcnow() - timedelta(hours=1)
            db.add(Clip(id="c1", user_id="u", master_video_id="m1",
                        s3_url="/media/clip.mp4", thumb="/media/clip.jpg",
                        created_at=now))
            db.add(Clip(id="c2", user_id="u", master_video_id="m2",
                        s3_url="/media/dry.mp4", created_at=now))
            db.add(ScheduledPost(clip_id="c1", platform="youtube",
                                 status="done", external_post_id="y",
                                 dry_run=False, run_at=now))
            db.add(ScheduledPost(clip_id="c1", platform="instagram",
                                 status="queued", run_at=now))
            db.add(ScheduledPost(clip_id="c2", platform="tiktok",
                                 status="done", external_post_id="dry_run",
                                 dry_run=True, run_at=now))
            db.add(Clip(id="c3", user_id="u", master_video_id="m3",
                        s3_url="https://cdn.elsewhere/clip.mp4",
                        created_at=now))
            db.add(ScheduledPost(clip_id="c3", platform="youtube",
                                 status="done", external_post_id="y3",
                                 dry_run=False, run_at=now))
            await db.commit()

            uc = RetentionUseCase(storage)
            pending = await uc.sweep_clips(db, ignore_grace=True)
            assert pending["purged"] == 0
            assert pending["reasons"]["posts_pending"] == 1
            assert pending["reasons"]["no_real_success"] == 1
            assert pending["reasons"]["remote_url"] == 1
            assert (media / "clip.mp4").is_file()

            await db.execute(update(ScheduledPost).where(
                ScheduledPost.clip_id == "c1",
                ScheduledPost.platform == "instagram").values(status="done"))
            await db.commit()
            done = await uc.sweep_clips(db, ignore_grace=True)
            assert done["purged"] == 1
            assert not (media / "clip.mp4").exists()
            assert not (media / "clip.jpg").exists()
            clip = (await db.execute(
                select(Clip).where(Clip.id == "c1"))).scalars().first()
            assert clip.s3_url == "" and clip.thumb == ""
            # Dry-run-only clip is never purged.
            assert (media / "dry.mp4").is_file()
            # Foreign URLs are never cleared by our retention.
            remote = (await db.execute(
                select(Clip).where(Clip.id == "c3"))).scalars().first()
            assert remote.s3_url == "https://cdn.elsewhere/clip.mp4"
        await engine.dispose()

    asyncio.run(run())


def test_storage_ownership_and_traversal():
    import tempfile

    from app.core.storage import Storage

    root = tempfile.mkdtemp(prefix="hope_own_")
    storage = Storage(local_dir=root)
    assert storage.owns_url("/media/a.mp4") is True
    assert storage.owns_url("/media/../secret.mp4") is False
    assert storage.owns_url("https://cdn.example/a.mp4") is False
    assert storage.owned_prefixes() == ["/media/"]


def test_orphan_sweep_keeps_references_and_fresh_files(tmp_path):
    media = tmp_path / "media"
    storage = Storage(local_dir=str(media))

    async def run():
        engine, session = await _open(tmp_path)
        _touch(media / "old-orphan.mp4", age_hours=72)
        _touch(media / "old-referenced.mp4", age_hours=72)
        _touch(media / "fresh-orphan.mp4", age_hours=1)
        _touch(media / ".state" / "credential_validation.json", age_hours=72)
        async with session() as db:
            db.add(Clip(id="c1", user_id="u", master_video_id="m1",
                        s3_url="/media/old-referenced.mp4"))
            await db.commit()
            out = await RetentionUseCase(storage).sweep_orphans(
                db, older_than_hours=48)
            assert out["purged"] == 1
            assert not (media / "old-orphan.mp4").exists()
            assert (media / "old-referenced.mp4").is_file()
            assert (media / "fresh-orphan.mp4").is_file()
            assert (media / ".state" / "credential_validation.json").is_file()
        await engine.dispose()

    asyncio.run(run())
