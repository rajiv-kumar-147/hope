"""Clips endpoints (myidea.md §8).

POST /clips/generate {master_video_id, count≤5, min_len, max_len, strategy}
GET  /clips?master_video_id=xxx
GET  /clips/{clip_id}
PUT  /clips/{clip_id} {title, description, hashtags, status}
"""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_clips_uc, get_db, ok
from app.application.usecases.clips import clip_out
from app.core.config import get_settings

router = APIRouter(tags=["clips"])


class GenerateIn(BaseModel):
    master_video_id: str = Field(min_length=1, max_length=64)
    count: int = Field(default=3, ge=1, le=10)
    min_len: int = Field(default=5, ge=3, le=600)
    max_len: int = Field(default=15, ge=3, le=600)
    ratio: str = Field(default="9:16")
    strategy: str = "auto"
    thumbnail_text: str = ""
    subtitles: bool = False
    subtitle_lang: str = "hinglish"
    outro_text: str = ""


class UpdateIn(BaseModel):
    title: str | None = None
    description: str | None = None
    hashtags: list[str] | str | None = None
    status: str | None = None


def _job_out(job) -> dict:
    return {"id": job.id, "type": job.type, "status": job.status,
            "progress": job.progress, "payload": job.payload,
            "result": job.result, "error": job.error,
            "checkpoint": job.checkpoint}


@router.post("/clips/generate")
async def generate(body: GenerateIn, db: AsyncSession = Depends(get_db),
                   uc=Depends(get_clips_uc)):
    try:
        job = await uc.generate(
            db, master_video_id=body.master_video_id, count=body.count,
            min_len=body.min_len, max_len=body.max_len, ratio=body.ratio,
            strategy=body.strategy, thumbnail_text=body.thumbnail_text,
            subtitles=body.subtitles, subtitle_lang=body.subtitle_lang,
            outro_text=body.outro_text,
            user_id=get_settings().DEFAULT_USER_ID)
        return ok(_job_out(job))
    except Exception as exc:
        return fail("clip_failed", str(exc)[:1000])


@router.get("/clips")
async def list_clips(master_video_id: str = Query(min_length=1, max_length=64),
                     db: AsyncSession = Depends(get_db),
                     uc=Depends(get_clips_uc)):
    try:
        rows = await uc.list_for_master(db, master_video_id)
        return ok({"count": len(rows), "items": [clip_out(r) for r in rows]})
    except Exception as exc:
        return fail("clips_failed", str(exc)[:500])


@router.get("/clips/{clip_id}")
async def get_clip(clip_id: str, db: AsyncSession = Depends(get_db),
                   uc=Depends(get_clips_uc)):
    try:
        row = await uc.get(db, clip_id)
        if row is None:
            return fail("not_found", "clip not found")
        return ok(clip_out(row))
    except Exception as exc:
        return fail("clip_failed", str(exc)[:500])


@router.put("/clips/{clip_id}")
async def update_clip(clip_id: str, body: UpdateIn, db: AsyncSession = Depends(get_db),
                      uc=Depends(get_clips_uc)):
    try:
        row = await uc.update(db, clip_id, **body.model_dump(exclude_unset=True))
        return ok(clip_out(row))
    except Exception as exc:
        return fail("clip_update_failed", str(exc)[:500])
