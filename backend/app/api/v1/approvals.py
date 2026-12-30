"""Web approval endpoints (same state machine the Telegram bot uses)."""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_clips_uc, get_db, ok
from app.application.usecases.workflow import ApprovalUseCase, WorkflowUseCase
from app.core.config import get_settings
from app.infrastructure.db_models import Clip, ClipApproval, WorkflowJob

router = APIRouter(tags=["approvals"])


class ApproveIn(BaseModel):
    user_id: str = ""


class RejectIn(BaseModel):
    reason: str = ""


class EditIn(BaseModel):
    title: str | None = None
    description: str | None = None
    hashtags: str | list[str] | None = None


class RegenerateIn(BaseModel):
    strategy: str = "scene"
    subtitles: bool = True
    subtitle_lang: str = "hinglish"


def _out(a: ClipApproval, clip: Clip | None = None,
         workflow: WorkflowJob | None = None) -> dict:
    data = {"clip_id": a.clip_id, "workflow_job_id": a.workflow_job_id,
            "position": a.position, "state": a.state,
            "approved_by": a.approved_by,
            "approved_at": a.approved_at.isoformat() if a.approved_at else "",
            "note": a.note, "published_url": a.published_url}
    if clip is not None:
        data.update({"title": clip.title, "description": clip.description,
                     "hashtags": clip.hashtags, "s3_url": clip.s3_url,
                     "thumb": clip.thumb,
                     "duration": round((clip.end or 0) - (clip.start or 0), 2)})
    if workflow is not None:
        data["workflow_kind"] = str((workflow.payload or {}).get("kind") or "")
    return data


@router.get("/approvals")
async def list_approvals(state: str = Query(default=""),
                         job_id: str = Query(default=""),
                         limit: int = Query(default=50, ge=1, le=200),
                         db: AsyncSession = Depends(get_db)):
    try:
        q = select(ClipApproval).order_by(ClipApproval.created_at.desc()).limit(limit)
        if state:
            q = q.where(ClipApproval.state == state)
        if job_id:
            q = q.where(ClipApproval.workflow_job_id == job_id)
        rows = (await db.execute(q)).scalars().all()
        out = []
        for a in rows:
            clip = (await db.execute(
                select(Clip).where(Clip.id == a.clip_id))).scalars().first()
            workflow = None
            if a.workflow_job_id:
                workflow = (await db.execute(select(WorkflowJob).where(
                    WorkflowJob.id == a.workflow_job_id))).scalars().first()
            out.append(_out(a, clip, workflow))
        return ok({"count": len(out), "items": out})
    except Exception as exc:
        return fail("approvals_failed", str(exc)[:500])


@router.get("/clips/{clip_id}/approval")
async def get_approval(clip_id: str, db: AsyncSession = Depends(get_db)):
    try:
        a = await ApprovalUseCase().get(db, clip_id)
        if a is None:
            return fail("not_found", "no approval row for clip")
        clip = (await db.execute(
            select(Clip).where(Clip.id == clip_id))).scalars().first()
        workflow = None
        if a.workflow_job_id:
            workflow = (await db.execute(select(WorkflowJob).where(
                WorkflowJob.id == a.workflow_job_id))).scalars().first()
        return ok(_out(a, clip, workflow))
    except Exception as exc:
        return fail("approval_failed", str(exc)[:500])


@router.post("/clips/{clip_id}/approve")
async def approve(clip_id: str, body: ApproveIn,
                  db: AsyncSession = Depends(get_db)):
    try:
        user = body.user_id or get_settings().DEFAULT_USER_ID
        uc = ApprovalUseCase()
        await uc.ensure(db, clip_id, state="AWAITING_APPROVAL")
        a = await uc.approve(db, clip_id, user)
        return ok(_out(a))
    except Exception as exc:
        return fail("approve_failed", str(exc)[:500])


@router.post("/clips/{clip_id}/reject")
async def reject(clip_id: str, body: RejectIn,
                 db: AsyncSession = Depends(get_db)):
    try:
        uc = ApprovalUseCase()
        await uc.ensure(db, clip_id, state="AWAITING_APPROVAL")
        a = await uc.reject(db, clip_id, body.reason or "rejected via web")
        return ok(_out(a))
    except Exception as exc:
        return fail("reject_failed", str(exc)[:500])


@router.post("/clips/{clip_id}/skip")
async def skip(clip_id: str, db: AsyncSession = Depends(get_db)):
    try:
        uc = ApprovalUseCase()
        await uc.ensure(db, clip_id, state="AWAITING_APPROVAL")
        a = await uc.reject(db, clip_id, "skipped")
        return ok(_out(a))
    except Exception as exc:
        return fail("skip_failed", str(exc)[:500])


@router.post("/clips/{clip_id}/edit")
async def edit(clip_id: str, body: EditIn, db: AsyncSession = Depends(get_db)):
    try:
        tags = body.hashtags
        if isinstance(tags, list):
            tags = ",".join(t.strip().lstrip("#") for t in tags if t.strip())
        clip = await ApprovalUseCase().set_metadata(
            db, clip_id, title=body.title, description=body.description,
            hashtags=tags)
        a = await ApprovalUseCase().get(db, clip_id)
        return ok({"clip": {"id": clip.id, "title": clip.title,
                            "description": clip.description,
                            "hashtags": clip.hashtags},
                   "approval": _out(a) if a else None})
    except Exception as exc:
        return fail("edit_failed", str(exc)[:500])


@router.post("/clips/{clip_id}/thumbnail")
async def regenerate_thumbnail(clip_id: str,
                               db: AsyncSession = Depends(get_db),
                               clips_uc=Depends(get_clips_uc)):
    try:
        clip = (await db.execute(
            select(Clip).where(Clip.id == clip_id))).scalars().first()
        if clip is None:
            return fail("not_found", "clip not found")
        approval = await ApprovalUseCase().get(db, clip_id)
        if approval is not None and approval.workflow_job_id:
            wf = (await db.execute(select(WorkflowJob).where(
                WorkflowJob.id == approval.workflow_job_id))).scalars().first()
            if wf is not None and str(
                    (wf.payload or {}).get("kind") or "") == "faceless":
                return fail("thumbnail_scope",
                            "AI thumbnails apply to movie clips and reels only")
        thumb = await clips_uc.regenerate_thumbnail(db, clip)
        return ok({"clip_id": clip.id, "thumb": thumb})
    except Exception as exc:
        return fail("thumbnail_failed", str(exc)[:500])


@router.post("/clips/{clip_id}/regenerate")
async def regenerate(clip_id: str, body: RegenerateIn,
                     db: AsyncSession = Depends(get_db),
                     clips_uc=Depends(get_clips_uc)):
    try:
        clip = (await db.execute(
            select(Clip).where(Clip.id == clip_id))).scalars().first()
        if clip is None:
            return fail("not_found", "clip not found")
        length = max(3, int(round((clip.end or 0) - (clip.start or 0))))
        job = await clips_uc.generate(
            db, master_video_id=clip.master_video_id, count=1,
            min_len=length, max_len=length, ratio="9:16",
            strategy=body.strategy or "scene", subtitles=body.subtitles,
            subtitle_lang=body.subtitle_lang,
            user_id=get_settings().DEFAULT_USER_ID)
        new_ids = (job.result or {}).get("clip_ids", [])
        uc = ApprovalUseCase()
        await uc.ensure(db, clip_id, state="AWAITING_APPROVAL")
        try:
            await uc.regenerating(db, clip_id)
            await uc.reject(db, clip_id, "regenerated")
        except Exception:
            pass
        return ok({"job_id": job.id, "clip_ids": new_ids,
                   "replaced_clip_id": clip_id})
    except Exception as exc:
        return fail("regenerate_failed", str(exc)[:500])


@router.get("/workflows")
async def list_workflows(state: str = Query(default=""),
                         limit: int = Query(default=20, ge=1, le=100),
                         db: AsyncSession = Depends(get_db)):
    try:
        q = select(WorkflowJob).order_by(WorkflowJob.created_at.desc()).limit(limit)
        if state:
            q = q.where(WorkflowJob.state == state)
        rows = (await db.execute(q)).scalars().all()
        uc = WorkflowUseCase()
        return ok({"count": len(rows),
                   "items": [await uc.summary(db, r) for r in rows]})
    except Exception as exc:
        return fail("workflows_failed", str(exc)[:500])


@router.get("/workflows/{job_id}")
async def get_workflow(job_id: str, db: AsyncSession = Depends(get_db)):
    try:
        uc = WorkflowUseCase()
        job = await uc.get(db, job_id)
        if job is None:
            return fail("not_found", "workflow job not found")
        approvals = await ApprovalUseCase().list_for_job(db, job_id)
        return ok({"job": await uc.summary(db, job),
                   "approvals": [_out(a) for a in approvals]})
    except Exception as exc:
        return fail("workflow_failed", str(exc)[:500])
