"""Videos use-case: prompt -> master video (myidea.md §5 Module 3).

V1 runs synchronously (≤30s, 720p, 1 job) — free-tier safe.
Rows link trend_id -> prompt_id -> video_id for analytics.
"""

import tempfile
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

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

    async def generate(self, db, *, prompt_id: str, provider: str = "auto",
                       duration: int = 10, ratio: str = "9:16",
                       user_id: str = "local") -> Job:
        duration = max(5, min(30, int(duration or 10)))
        if ratio not in ("16:9", "9:16", "1:1"):
            ratio = "9:16"
        prompt = (await db.execute(select(Prompt).where(Prompt.id == prompt_id))).scalars().first()
        if prompt is None:
            raise ValueError("prompt not found")
        job = Job(user_id=user_id, type="video_generate", status="running", progress=5,
                  payload={"prompt_id": prompt_id, "provider": provider,
                           "duration": duration, "ratio": ratio},
                  checkpoint="generating")
        db.add(job)
        await db.commit()
        await db.refresh(job)
        try:
            title = (prompt.enhanced or prompt.raw or "Untitled")[:120]
            trend_title = ""
            poster_url = ""
            # Best-effort trend context: prompts carry trend_id; look up cached meta.
            if prompt.trend_id:
                from app.infrastructure.db_models import TrendCache

                match = prompt.trend_id
                if match.startswith(("tmdb-", "yt-")):
                    pass  # live trend id, no DB row — use prompt text as query
                else:
                    cached = (await db.execute(
                        select(TrendCache).where(TrendCache.id == match))).scalars().first()
                    if cached and cached.metadata_json:
                        poster_url = cached.metadata_json.get("poster", "")
                        trend_title = cached.title
            job.progress = 30
            got = await self._factory.generate(
                title=title, query=trend_title or title, poster_url=poster_url,
                duration=duration, ratio=ratio, provider=provider)
            job.progress = 70
            job.checkpoint = "storing"
            fname = f"{job.id}.mp4"
            url = await self._storage.put_file(fname, got["path"], content_type="video/mp4")
            status = "done" if got.get("real") else "stub"
            video = MasterVideo(user_id=user_id, source_id="", trend_id=prompt.trend_id,
                                prompt_id=prompt.id, s3_url=url,
                                duration=duration, status=status)
            db.add(video)
            await db.commit()
            await db.refresh(video)
            src = Source(user_id=user_id, type="ai_generated", title=title,
                         metadata_json={"prompt_id": prompt.id, "trend_id": prompt.trend_id,
                                        "renderer": got.get("renderer", "")},
                         video_url=url, thumbnail=poster_url, virality_score=0)
            db.add(src)
            await db.commit()
            await db.refresh(src)
            video.source_id = src.id
            _mark(db, job, status="done", progress=100, checkpoint="done",
                  result={"master_video_id": video.id, "video_url": url,
                          "source_id": src.id, "renderer": got.get("renderer", ""),
                          "playable": bool(got.get("real"))})
            await db.commit()
            await db.refresh(job)
            return job
        except Exception as exc:
            _mark(db, job, status="failed", checkpoint="generate_failed",
                  error=str(exc)[:2000])
            await db.commit()
            await db.refresh(job)
            raise

    async def get_video(self, db, video_id: str) -> MasterVideo | None:
        return (await db.execute(
            select(MasterVideo).where(MasterVideo.id == video_id))).scalars().first()


def video_out(v: MasterVideo) -> dict:
    return {"id": v.id, "source_id": v.source_id, "trend_id": v.trend_id,
            "prompt_id": v.prompt_id, "s3_url": v.s3_url,
            "duration": v.duration, "status": v.status}
