"""Videos endpoints (myidea.md §8).

POST /videos/generate {prompt_id, provider, duration, ratio} -> queued job
GET  /videos/jobs/{job_id} -> job status (queued/running/done/failed)
GET  /videos/{video_id} -> master video row

Generation is queued because paid models (Kling/PiAPI/Replicate) routinely
need more than nginx's 60s request timeout. The response is immediate; poll
the job endpoint (or ``/api/jobs/{id}``) for progress.
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_db, get_videos_uc, ok
from app.application.usecases.videos import video_out
from app.core.config import get_settings
from app.infrastructure.db_models import Job

router = APIRouter(tags=["videos"])


class GenerateIn(BaseModel):
    prompt_id: str = Field(min_length=1, max_length=64)
    provider: str = "auto"
    duration: int = Field(default=10, ge=5, le=30)
    ratio: str = "9:16"


def _job_out(job) -> dict:
    return {"id": job.id, "type": job.type, "status": job.status,
            "progress": job.progress, "payload": job.payload,
            "result": job.result, "error": job.error,
            "checkpoint": job.checkpoint,
            "poll": f"/api/videos/jobs/{job.id}"}


@router.post("/videos/generate")
async def generate(body: GenerateIn, db: AsyncSession = Depends(get_db),
                   uc=Depends(get_videos_uc)):
    try:
        job = await uc.generate(
            db, prompt_id=body.prompt_id, provider=body.provider,
            duration=body.duration, ratio=body.ratio,
            user_id=get_settings().DEFAULT_USER_ID)
        return ok(_job_out(job))
    except Exception as exc:
        return fail("generate_failed", str(exc)[:1000])


@router.get("/videos/jobs/{job_id}")
async def get_video_job(job_id: str, db: AsyncSession = Depends(get_db)):
    try:
        job = (await db.execute(select(Job).where(
            Job.id == job_id,
            Job.type == "video_generate"))).scalars().first()
        if job is None:
            return fail("not_found", "job not found")
        return ok(_job_out(job))
    except Exception as exc:
        return fail("job_failed", str(exc)[:500])


@router.get("/videos/{video_id}")
async def get_video(video_id: str, db: AsyncSession = Depends(get_db),
                    uc=Depends(get_videos_uc)):
    try:
        v = await uc.get_video(db, video_id)
        if v is None:
            return fail("not_found", "video not found")
        return ok(video_out(v))
    except Exception as exc:
        return fail("video_failed", str(exc)[:500])
