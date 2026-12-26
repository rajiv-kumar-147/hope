"""Videos use-case: prompt -> master video (myidea.md §5 Module 3).

Generation is queued and runs in the background because paid video models
(Kling/PiAPI/Replicate) routinely need more than nginx's 60s request timeout.
A conditional ``queued -> running`` claim makes the inline task and the
scheduler safe to race: only one of them ever generates a given job.
"""

import asyncio
import tempfile
from datetime import datetime
from pathlib import Path

from sqlalchemy import select, update

from app.core.db import run_with_db_keepalive
from app.core.storage import Storage
from app.infrastructure.db_models import Job, MasterVideo, Prompt, Source
from app.infrastructure.generators.factory import VideoGeneratorFactory


def _mark(db, job: Job, **fields) -> None:
    for k, v in fields.items():
        setattr(job, k, v)
    job.updated_at = datetime.utcnow()


class VideosUseCase:
    def __init__(self, storage: Storage, factory: VideoGeneratorFactory) -> None:
        self._storage = storage
        self._factory = factory

    async def _create_job(self, db, *, prompt_id: str, provider: str,
                          duration: int, ratio: str, user_id: str) -> Job:
        prompt = (await db.execute(
            select(Prompt).where(Prompt.id == prompt_id))).scalars().first()
        if prompt is None:
            raise ValueError("prompt not found")
        job = Job(user_id=user_id, type="video_generate", status="queued",
                  progress=5,
                  payload={"prompt_id": prompt_id, "provider": provider,
                           "duration": duration, "ratio": ratio},
                  checkpoint="queued")
        db.add(job)
        await db.commit()
        await db.refresh(job)
        return job

    async def _heartbeat(self, job_id: str, stop: asyncio.Event) -> None:
        from app.core.db import get_session_factory

        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=60)
                return
            except asyncio.TimeoutError:
                pass
            try:
                async with get_session_factory()() as hb:
                    await hb.execute(update(Job).where(
                        Job.id == job_id, Job.status == "running").values(
                            updated_at=datetime.utcnow()))
                    await hb.commit()
            except Exception:
                pass

    async def run(self, job_id: str) -> None:
        """Background worker. Safe to call twice; only one caller claims it."""
        from app.core.db import get_session_factory

        async with get_session_factory()() as db:
            claimed = await db.execute(update(Job).where(
                Job.id == job_id, Job.status == "queued").values(
                    status="running", progress=10,
                    checkpoint="generating",
                    updated_at=datetime.utcnow()))
            await db.commit()
            if claimed.rowcount != 1:
                return
            job = (await db.execute(
                select(Job).where(Job.id == job_id))).scalars().first()
            if job is None:
                return
            payload = job.payload or {}
            prompt = (await db.execute(select(Prompt).where(
                Prompt.id == payload.get("prompt_id", "")))).scalars().first()
            if prompt is None:
                _mark(db, job, status="failed", checkpoint="prompt_missing",
                      error="prompt not found")
                await db.commit()
                return
            stop = asyncio.Event()
            beat = asyncio.create_task(self._heartbeat(job.id, stop))
            try:
                title = (prompt.enhanced or prompt.raw or "Untitled")[:120]
                trend_title = ""
                poster_url = ""
                if prompt.trend_id:
                    from app.infrastructure.db_models import TrendCache

                    match = prompt.trend_id
                    if not match.startswith(("tmdb-", "yt-")):
                        cached = (await db.execute(select(TrendCache).where(
                            TrendCache.id == match))).scalars().first()
                        if cached and cached.metadata_json:
                            poster_url = cached.metadata_json.get("poster", "")
                            trend_title = cached.title
                job.progress = 30
                await db.commit()
                got = await run_with_db_keepalive(
                    db, self._factory.generate(
                        title=title, query=trend_title or title,
                        poster_url=poster_url,
                        duration=int(payload.get("duration") or 10),
                        ratio=payload.get("ratio") or "9:16",
                        provider=payload.get("provider") or "auto"))
                job.progress = 70
                job.checkpoint = "storing"
                await db.commit()
                url = await self._storage.put_file(
                    f"{job.id}.mp4", got["path"], content_type="video/mp4")
                status = "done" if got.get("real") else "stub"
                video = MasterVideo(
                    user_id=job.user_id, source_id="", trend_id=prompt.trend_id,
                    prompt_id=prompt.id, s3_url=url,
                    duration=int(payload.get("duration") or 10), status=status)
                db.add(video)
                await db.commit()
                await db.refresh(video)
                src = Source(user_id=job.user_id, type="ai_generated",
                             title=title,
                             metadata_json={
                                 "prompt_id": prompt.id,
                                 "trend_id": prompt.trend_id,
                                 "renderer": got.get("renderer", ""),
                                 "provider": got.get("provider", ""),
                                 "tried": got.get("tried", [])},
                             video_url=url, thumbnail=poster_url,
                             virality_score=0)
                db.add(src)
                await db.commit()
                await db.refresh(src)
                video.source_id = src.id
                _mark(db, job, status="done", progress=100, checkpoint="done",
                      result={"master_video_id": video.id, "video_url": url,
                              "source_id": src.id,
                              "renderer": got.get("renderer", ""),
                              "provider": got.get("provider", ""),
                              "tried": got.get("tried", []),
                              "playable": bool(got.get("real"))})
                await db.commit()
            except Exception as exc:
                _mark(db, job, status="failed", checkpoint="generate_failed",
                      error=str(exc)[:2000])
                await db.commit()
            finally:
                stop.set()
                beat.cancel()

    async def generate(self, db, *, prompt_id: str, provider: str = "auto",
                       duration: int = 10, ratio: str = "9:16",
                       user_id: str = "local") -> Job:
        duration = max(5, min(30, int(duration or 10)))
        if ratio not in ("16:9", "9:16", "1:1"):
            ratio = "9:16"
        job = await self._create_job(
            db, prompt_id=prompt_id, provider=(provider or "auto").lower(),
            duration=duration, ratio=ratio, user_id=user_id)
        try:
            asyncio.create_task(self.run(job.id))
        except RuntimeError:
            pass
        return job

    async def process_pending(self, *, limit: int = 3) -> int:
        """Scheduler entrypoint: restart queued jobs lost on a redeploy."""
        from app.core.db import get_session_factory

        async with get_session_factory()() as db:
            rows = list((await db.execute(
                select(Job.id).where(
                    Job.type == "video_generate",
                    Job.status == "queued").order_by(
                        Job.created_at.asc()).limit(max(1, limit)))).scalars())
        for job_id in rows:
            await self.run(job_id)
        return len(rows)

    async def get_video(self, db, video_id: str) -> MasterVideo | None:
        return (await db.execute(
            select(MasterVideo).where(MasterVideo.id == video_id))).scalars().first()


def video_out(v: MasterVideo) -> dict:
    return {"id": v.id, "source_id": v.source_id, "trend_id": v.trend_id,
            "prompt_id": v.prompt_id, "s3_url": v.s3_url,
            "duration": v.duration, "status": v.status}
