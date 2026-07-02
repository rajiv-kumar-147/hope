"""Telegram fetch use-cases. Jobs are resumable via jobs.checkpoint (myidea.md §4.1)."""

import shutil
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.core.storage import Storage
from app.domain.entities import FriendOption
from app.infrastructure.db_models import Job, Source


async def _get_job(db, job_id: str) -> Job:
    job = (await db.execute(select(Job).where(Job.id == job_id))).scalars().first()
    if job is None:
        raise ValueError("job not found")
    return job


async def _mark(db, job: Job, **fields) -> Job:
    for k, v in fields.items():
        setattr(job, k, v)
    job.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(job)
    return job


class FriendFetchUseCase:
    """Two-step friend-bot flow: search -> options, then select -> file -> Source."""

    def __init__(self, storage: Storage, default_bot: str = "") -> None:
        self._storage = storage
        self._default_bot = default_bot

    async def search(self, db, query: str, bot: str = "", user_id: str = "local") -> Job:
        from app.infrastructure.movies import telethon_big as tb

        bot = bot or self._default_bot
        if not bot:
            raise ValueError("friend bot username not configured")
        job = Job(user_id=user_id, type="friend_fetch", status="running", progress=5,
                  payload={"query": query, "bot": bot}, checkpoint="searching")
        db.add(job)
        await db.commit()
        await db.refresh(job)
        try:
            res = await tb.fetch_options(bot, query)
            await _mark(db, job, status="awaiting_selection", progress=40,
                        result={"options": [o.__dict__ for o in res.options], "note": res.note},
                        checkpoint="options_ready")
            return job
        except Exception as exc:
            await _mark(db, job, status="failed", error=str(exc)[:2000], checkpoint="search_failed")
            raise

    async def select(self, db, job_id: str, option_key: str) -> Job:
        from app.infrastructure.movies import telethon_big as tb

        job = await _get_job(db, job_id)
        if job.status != "awaiting_selection":
            raise ValueError(f"job is {job.status}, cannot select")
        opts = (job.result or {}).get("options", [])
        raw = next((o for o in opts if o.get("key") == option_key), None)
        if raw is None:
            raise ValueError("option expired; search again")
        option = FriendOption(**{k: raw.get(k, v) for k, v in
                                  {"key": "", "label": "", "kind": "text",
                                   "message_id": 0, "row": 0, "col": 0, "line": 0}.items()})
        bot = (job.payload or {}).get("bot", self._default_bot)
        await _mark(db, job, status="running", progress=0, checkpoint="starting_download")
        await db.commit()

        from app.core.cache import build_cache
        import time
        cache = build_cache()
        last_report = 0.0

        async def _cb(done: int, total: int) -> None:
            nonlocal last_report
            now = time.time()
            if now - last_report >= 0.6 or done >= total:
                last_report = now
                pct = int(done * 100 / max(1, total))
                done_mb = round(done / (1024 * 1024), 1)
                total_mb = round(total / (1024 * 1024), 1)
                msg = f"Downloading: {pct}% ({done_mb}MB / {total_mb}MB)"
                job.progress = pct
                job.checkpoint = msg
                try:
                    await cache.set_json(f"job_live:{job.id}", {
                        "progress": pct,
                        "checkpoint": msg,
                        "done_mb": done_mb,
                        "total_mb": total_mb,
                        "status": "running"
                    }, ex=180)
                except Exception:
                    pass

        tmpdir = tempfile.mkdtemp(prefix="hope_friend_")
        try:
            got = await tb.download_option(bot, option, tmpdir, progress_cb=_cb)
            await cache.set_json(f"job_live:{job.id}", {
                "progress": 98,
                "checkpoint": f"Storing {got.file_name} ({round(got.size/(1024*1024),1)}MB)...",
                "status": "running"
            }, ex=180)
            url = await self._storage.put_file(got.file_name, str(Path(tmpdir) / got.file_name),
                                               content_type="video/mp4")
            src = Source(user_id=job.user_id, type="telegram", title=got.file_name,
                         metadata_json={"bot": bot, "option": option.label, "size": got.size},
                         video_url=url, thumbnail="", virality_score=0)
            db.add(src)
            await db.commit()
            await _mark(db, job, status="done", progress=100,
                        result={**(job.result or {}), "source_id": src.id,
                                "video_url": url, "file": got.file_name, "size": got.size},
                        checkpoint="done")
            await db.commit()
            await cache.delete(f"job_live:{job.id}")
            return job
        except Exception as exc:
            await _mark(db, job, status="failed", error=str(exc)[:2000], checkpoint="download_failed")
            await db.commit()
            await cache.delete(f"job_live:{job.id}")
            raise
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)


class ChannelFetchUseCase:
    """Own-channel fast path: Bot API file_id download (<20MB) -> Source."""

    def __init__(self, storage: Storage) -> None:
        self._storage = storage

    async def fetch(self, db, file_id: str, title: str = "", user_id: str = "local") -> Job:
        from app.infrastructure.movies.telegram_bot import build_bot_api

        client = build_bot_api()
        if not client.configured:
            raise ValueError("TELEGRAM_BOT_TOKEN not configured")
        job = Job(user_id=user_id, type="channel_fetch", status="running", progress=10,
                  payload={"file_id": file_id}, checkpoint="downloading")
        db.add(job)
        await db.commit()
        await db.refresh(job)
        tmpdir = tempfile.mkdtemp(prefix="hope_tg_")
        dest = str(Path(tmpdir) / f"{uuid.uuid4().hex}.mp4")

        def _cb(pct: int) -> None:
            job.progress = 10 + int(pct * 0.7)

        try:
            await client.download_to(file_id, dest, progress_cb=_cb)
            url = await self._storage.put_file(title or "telegram.mp4", dest, content_type="video/mp4")
            src = Source(user_id=user_id, type="telegram", title=title or "Telegram video",
                         metadata_json={"via": "bot_api"}, video_url=url,
                         telegram_file_id=file_id, thumbnail="", virality_score=0)
            db.add(src)
            await db.commit()
            await _mark(db, job, status="done", progress=100,
                        result={"source_id": src.id, "video_url": url}, checkpoint="done")
            return job
        except Exception as exc:
            await _mark(db, job, status="failed", error=str(exc)[:2000], checkpoint="download_failed")
            raise
        finally:
            shutil.rmtree(tmpdir, ignore_errors=True)
