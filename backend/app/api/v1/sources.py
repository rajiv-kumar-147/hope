"""Sources + jobs endpoints (myidea.md §8)."""

from fastapi import APIRouter, Depends, UploadFile
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_db, get_sources_uc, ok
from app.core.config import get_settings
from app.infrastructure.db_models import Job, Source

router = APIRouter(tags=["sources"])


class SourceIn(BaseModel):
    type: str = Field(description="movie|youtube|upload|telegram|ai_generated")
    title: str = ""
    video_url: str = ""
    metadata: dict = {}
    telegram_file_id: str = ""
    thumbnail: str = ""
    score: int = 0


@router.post("/sources")
async def create_source(body: SourceIn, db: AsyncSession = Depends(get_db),
                        uc=Depends(get_sources_uc)):
    try:
        src = await uc.create(db, type=body.type, title=body.title,
                              video_url=body.video_url, metadata=body.metadata,
                              telegram_file_id=body.telegram_file_id,
                              thumbnail=body.thumbnail, score=body.score,
                              user_id=get_settings().DEFAULT_USER_ID)
        return ok({"id": src.id, "video_url": src.video_url, "title": src.title})
    except Exception as exc:
        return fail("source_failed", str(exc)[:500])


@router.post("/sources/upload")
async def upload_source(file: UploadFile, db: AsyncSession = Depends(get_db),
                         uc=Depends(get_sources_uc)):
    try:
        data = await file.read()
        url = await uc.upload_bytes(file.filename or "upload.mp4", data,
                                    file.content_type or "video/mp4")
        src = await uc.create(db, type="upload", title=file.filename or "upload",
                              video_url=url, user_id=get_settings().DEFAULT_USER_ID)
        return ok({"id": src.id, "video_url": url})
    except Exception as exc:
        return fail("upload_failed", str(exc)[:500])


@router.get("/sources")
async def list_sources(db: AsyncSession = Depends(get_db), limit: int = 20):
    rows = (await db.execute(select(Source).order_by(Source.created_at.desc()).limit(limit))).scalars().all()
    return ok([{"id": r.id, "type": r.type, "title": r.title, "video_url": r.video_url,
                "thumbnail": r.thumbnail, "score": r.virality_score} for r in rows])


@router.get("/jobs/{job_id}")
async def get_job(job_id: str, db: AsyncSession = Depends(get_db)):
    job = (await db.execute(select(Job).where(Job.id == job_id))).scalars().first()
    if job is None:
        return fail("not_found", "job not found")
    progress = job.progress
    checkpoint = job.checkpoint
    status = job.status
    if job.status == "running":
        try:
            from app.core.cache import build_cache
            cache = build_cache()
            live = await cache.get_json(f"job_live:{job_id}")
            if live:
                progress = live.get("progress", progress)
                checkpoint = live.get("checkpoint", checkpoint)
                status = live.get("status", status)
        except Exception:
            pass

    return ok({"id": job.id, "type": job.type, "status": status,
               "progress": progress, "payload": job.payload,
               "result": job.result, "error": job.error,
               "checkpoint": checkpoint})
