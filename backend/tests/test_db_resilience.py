"""Long jobs must survive dropped DB connections and bad ffmpeg outcomes."""

import asyncio
from datetime import datetime, timedelta
from pathlib import Path

import pytest

from app.core.db import run_with_db_keepalive


class _FakeSession:
    def __init__(self, fail_pings: int = 0):
        self.pings = 0
        self.rollbacks = 0
        self.fail_pings = fail_pings

    async def execute(self, *args, **kwargs):
        self.pings += 1
        if self.fail_pings:
            self.fail_pings -= 1
            raise RuntimeError("connection was closed")

    async def rollback(self):
        self.rollbacks += 1


def test_keepalive_pings_while_long_work_runs():
    async def run():
        async def work():
            await asyncio.sleep(0.12)
            return "done"

        db = _FakeSession()
        out = await run_with_db_keepalive(db, work(), interval=0.02)
        assert out == "done"
        # The connection must never sit idle for the whole ffmpeg cut.
        assert db.pings >= 2
        assert db.rollbacks == 0

    asyncio.run(run())


def test_keepalive_recovers_from_a_dead_ping():
    async def run():
        async def work():
            await asyncio.sleep(0.12)
            return 42

        db = _FakeSession(fail_pings=1)
        out = await run_with_db_keepalive(db, work(), interval=0.02)
        assert out == 42
        assert db.pings >= 2
        assert db.rollbacks == 1

    asyncio.run(run())


def test_keepalive_propagates_work_errors():
    async def run():
        async def work():
            raise ValueError("provider failed")

        db = _FakeSession()
        with pytest.raises(ValueError, match="provider failed"):
            await run_with_db_keepalive(db, work(), interval=0.02)

    asyncio.run(run())


def test_long_movie_part_cut_failure_is_loud(monkeypatch, tmp_path):
    """A 10-15 min part must never fall back to copying the whole movie."""
    from app.infrastructure.clippers import ffmpeg_clipper as fc

    monkeypatch.setattr(fc, "get_ffmpeg_bin", lambda: "ffmpeg")

    def _boom(*args, **kwargs):
        raise RuntimeError("ffmpeg timed out")

    copied: list[str] = []
    monkeypatch.setattr(fc.subprocess, "run", _boom)
    monkeypatch.setattr(fc.shutil, "copyfile",
                        lambda *args: copied.append(str(args[0])))
    src = tmp_path / "movie.mkv"
    src.write_bytes(b"x" * 4096)
    with pytest.raises(RuntimeError, match="clip cut failed"):
        fc.cut_clip(str(src), 0, 600, str(tmp_path / "part.mp4"), "9:16")
    assert copied == []


def test_short_clip_still_uses_stub_fallback(monkeypatch, tmp_path):
    from app.infrastructure.clippers import ffmpeg_clipper as fc

    monkeypatch.setattr(fc, "get_ffmpeg_bin", lambda: "")

    def _copy(src, dest):
        Path(dest).write_bytes(Path(src).read_bytes())

    monkeypatch.setattr(fc.shutil, "copyfile", _copy)
    src = tmp_path / "source.mp4"
    src.write_bytes(b"x" * 2048)
    out = fc.cut_clip(str(src), 0, 10, str(tmp_path / "clip.mp4"), "9:16")
    assert out["real"] is False
    assert Path(tmp_path / "clip.mp4").is_file()


def test_stale_sweep_does_not_requeue_inline_clip_jobs(tmp_path, monkeypatch):
    """Only AI-video jobs are queue-consumed; clip jobs run inline."""
    db_file = (tmp_path / "hope_jobs.db").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    monkeypatch.setenv("TELEGRAM_ADMIN_IDS", "111")
    from app.core import config as cfg
    from app.core import db as dbmod
    from app.infrastructure.db_models import Job
    from app.workers.jobs_runner import resume_stale_jobs

    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None
    asyncio.run(dbmod.init_db())

    async def seed():
        async with dbmod.get_session_factory()() as db:
            old = datetime.utcnow() - timedelta(minutes=30)
            db.add_all([
                Job(type="clip_generate", status="running",
                    created_at=old, updated_at=old),
                Job(type="video_generate", status="running",
                    created_at=old, updated_at=old),
            ])
            await db.commit()

    asyncio.run(seed())
    asyncio.run(resume_stale_jobs())
    try:
        async def check():
            from sqlalchemy import select

            async with dbmod.get_session_factory()() as db:
                rows = (await db.execute(select(Job))).scalars().all()
                by_type = {r.type: r for r in rows}
                assert by_type["clip_generate"].status == "running"
                assert by_type["video_generate"].status == "queued"
                assert by_type["video_generate"].checkpoint.startswith(
                    "resumed_from:")

        asyncio.run(check())
    finally:
        cfg.get_settings.cache_clear()
        dbmod._engine = None
        dbmod._SessionFactory = None


def test_stale_sweep_fails_abandoned_queued_workflow_jobs(tmp_path, monkeypatch):
    """A QUEUED workflow job that never started must not stay stuck forever."""
    db_file = (tmp_path / "hope_wf_stale.db").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    monkeypatch.setenv("TELEGRAM_ADMIN_IDS", "111")
    from app.core import config as cfg
    from app.core import db as dbmod
    from app.infrastructure.db_models import WorkflowJob
    from app.workers.jobs_runner import resume_stale_jobs

    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None
    asyncio.run(dbmod.init_db())

    async def seed():
        async with dbmod.get_session_factory()() as db:
            old = datetime.utcnow() - timedelta(minutes=30)
            db.add_all([
                WorkflowJob(id="stale-queued", user_id="111", state="QUEUED",
                            created_at=old, updated_at=old),
                WorkflowJob(id="fresh-queued", user_id="111", state="QUEUED",
                            created_at=datetime.utcnow(),
                            updated_at=datetime.utcnow()),
            ])
            await db.commit()

    asyncio.run(seed())
    asyncio.run(resume_stale_jobs())
    try:
        async def check():
            from sqlalchemy import select

            async with dbmod.get_session_factory()() as db:
                rows = (await db.execute(select(WorkflowJob))).scalars().all()
                by_id = {r.id: r for r in rows}
                assert by_id["stale-queued"].state == "FAILED"
                assert "retry" in by_id["stale-queued"].error.lower()
                assert by_id["fresh-queued"].state == "QUEUED"

        asyncio.run(check())
    finally:
        cfg.get_settings.cache_clear()
        dbmod._engine = None
        dbmod._SessionFactory = None
