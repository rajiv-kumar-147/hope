"""Faceless AI reels: topic -> script -> images -> voice -> reel -> approval."""

import asyncio

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_db, get_publish_uc, ok
from app.application.usecases.faceless import FacelessReelUseCase
from app.application.usecases.workflow import ApprovalUseCase, WorkflowUseCase
from app.core.config import get_settings

router = APIRouter(tags=["faceless"])


class FacelessIn(BaseModel):
    topic: str = ""
    niche: str = ""
    language: str = "hi"
    scenes: int = Field(default=6, ge=3, le=10)
    seconds: int = Field(default=35, ge=15, le=90)
    platform: str = "facebook"
    series: str = ""
    full_url: str = ""
    auto_trend: bool = True
    region: str = "IN"
    seeds: list[str] = []
    chat_id: str = ""
    auto_publish: bool = False


def _uc() -> FacelessReelUseCase:
    return FacelessReelUseCase()


@router.post("/faceless/reels")
async def create_reel(body: FacelessIn, db: AsyncSession = Depends(get_db)):
    try:
        seeds = list(body.seeds or [])
        job = await _uc().create(
            db, topic=body.topic, niche=body.niche, language=body.language,
            scenes=body.scenes, seconds=body.seconds, platform=body.platform,
            series=body.series, full_url=body.full_url,
            user_id=get_settings().DEFAULT_USER_ID, seeds=seeds[:10],
            auto_trend=body.auto_trend, region=body.region,
            chat_id=body.chat_id, auto_publish=body.auto_publish)
        asyncio.create_task(_uc().run(job.id))
        payload = job.payload or {}
        return ok({"job_id": job.id, "state": job.state,
                   "angle": payload.get("angle_text", ""),
                   "angle_id": payload.get("angle_id", ""),
                   "poll": f"/api/faceless/reels/{job.id}",
                   "seeds": seeds[:10]})
    except Exception as exc:
        return fail("faceless_create_failed", str(exc)[:500])


@router.get("/faceless/reels")
async def list_reels(limit: int = Query(default=20, ge=1, le=100),
                     db: AsyncSession = Depends(get_db)):
    try:
        rows = await WorkflowUseCase().list_jobs(db, "", limit * 2)
        items = [r for r in rows if (r.payload or {}).get("kind") == "faceless"][:limit]
        out = []
        for r in items:
            res = r.result or {}
            payload = r.payload or {}
            out.append({"job_id": r.id, "state": r.state, "title": r.movie_title,
                        "angle": payload.get("angle_text", ""),
                        "angle_id": payload.get("angle_id", ""),
                        "platform": r.platform, "progress": res.get("progress", 0),
                        "stage": res.get("stage", ""), "clip_id": res.get("clip_id", ""),
                        "quality_score": float(
                            (res.get("script") or {}).get("quality_score") or 0),
                        "video_url": res.get("video_url", ""),
                        "error": r.error or ""})
        return ok({"count": len(out), "items": out})
    except Exception as exc:
        return fail("faceless_list_failed", str(exc)[:500])


@router.get("/faceless/reels/{job_id}")
async def get_reel(job_id: str, db: AsyncSession = Depends(get_db)):
    try:
        return ok(await _uc().get(db, job_id))
    except Exception as exc:
        return fail("faceless_get_failed", str(exc)[:500])


@router.post("/faceless/reels/{job_id}/retry")
async def retry_reel(job_id: str, db: AsyncSession = Depends(get_db)):
    try:
        job = await WorkflowUseCase().get(db, job_id)
        if job is None or (job.payload or {}).get("kind") != "faceless":
            return fail("not_found", "faceless job not found")
        if job.state != "FAILED":
            return fail("bad_state", f"job is {job.state}, not FAILED")
        await WorkflowUseCase().set_state(db, job, "QUEUED", reason="retry", error="")
        asyncio.create_task(_uc().run(job.id))
        return ok({"job_id": job.id, "state": job.state})
    except Exception as exc:
        return fail("faceless_retry_failed", str(exc)[:500])


@router.post("/faceless/reels/{job_id}/publish")
async def publish_reel(job_id: str, db: AsyncSession = Depends(get_db),
                       publish_uc=Depends(get_publish_uc)):
    try:
        job = await WorkflowUseCase().get(db, job_id)
        if job is None or (job.payload or {}).get("kind") != "faceless":
            return fail("not_found", "faceless job not found")
        clip_id = (job.result or {}).get("clip_id", "")
        if not clip_id:
            return fail("not_ready", "reel is not rendered yet")
        approval = await ApprovalUseCase().ensure(db, clip_id, job.id, 0,
                                                  state="AWAITING_APPROVAL")
        if approval.state == "AWAITING_APPROVAL":
            approval = await ApprovalUseCase().approve(db, clip_id, "web")
        if approval.state not in ("APPROVED", "PUBLISHED"):
            return fail("not_approved", f"clip is {approval.state}")
        _, posts = await publish_uc.schedule(
            db, clip_ids=[clip_id], platforms=[job.platform], dry_run=False,
            user_id=job.user_id)
        post = posts[0]
        await db.refresh(post)
        if post.status == "done":
            try:
                await WorkflowUseCase().set_state(
                    db, job, "COMPLETED", reason="faceless reel published")
            except Exception:
                pass
        return ok({"post_id": post.id, "status": post.status,
                   "external_post_id": post.external_post_id,
                   "error": post.error or ""})
    except Exception as exc:
        return fail("faceless_publish_failed", str(exc)[:500])
