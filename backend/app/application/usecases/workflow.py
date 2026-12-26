"""Persistent job + clip approval state machines.

Job:   CREATED -> AWAITING_MOVIE_CONFIRMATION -> QUEUED -> DOWNLOADING ->
       PROCESSING -> CLIPS_GENERATED -> AWAITING_CLIP_APPROVAL -> PUBLISHING ->
       COMPLETED  (FAILED / CANCELLED are terminal, FAILED can retry to QUEUED)

Clip:  GENERATED -> AWAITING_APPROVAL -> APPROVED -> PUBLISHING -> PUBLISHED
       (REJECTED / REGENERATING / UPLOAD_FAILED are side states)

All clip mutations are conditional updates, so duplicate Telegram callbacks
cannot approve/publish the same clip twice.
"""

import uuid
from datetime import datetime

from sqlalchemy import func, select, update

from app.infrastructure.db_models import (Clip, ClipApproval, MoviePart,
                                          ScheduledPost, StateTransition,
                                          WorkflowJob)

JOB_STATES = {
    "CREATED", "AWAITING_MOVIE_CONFIRMATION", "QUEUED", "DOWNLOADING",
    "PROCESSING", "CLIPS_GENERATED", "AWAITING_CLIP_APPROVAL",
    "PUBLISHING", "COMPLETED", "FAILED", "CANCELLED",
}
CLIP_STATES = {
    "GENERATED", "AWAITING_APPROVAL", "APPROVED", "REJECTED", "REGENERATING",
    "PUBLISHING", "PUBLISHED", "UPLOAD_FAILED",
}

JOB_TRANSITIONS = {
    "CREATED": {"AWAITING_MOVIE_CONFIRMATION", "QUEUED", "CANCELLED", "FAILED"},
    "AWAITING_MOVIE_CONFIRMATION": {"QUEUED", "CANCELLED", "FAILED"},
    "QUEUED": {"DOWNLOADING", "PROCESSING", "CANCELLED", "FAILED"},
    "DOWNLOADING": {"PROCESSING", "FAILED", "CANCELLED"},
    "PROCESSING": {"CLIPS_GENERATED", "FAILED", "CANCELLED"},
    "CLIPS_GENERATED": {"AWAITING_CLIP_APPROVAL", "COMPLETED", "FAILED"},
    "AWAITING_CLIP_APPROVAL": {"PUBLISHING", "COMPLETED", "FAILED", "CANCELLED"},
    "PUBLISHING": {"AWAITING_CLIP_APPROVAL", "COMPLETED", "FAILED"},
    "COMPLETED": set(),
    "FAILED": {"QUEUED", "CANCELLED"},
    "CANCELLED": set(),
}

CLIP_TRANSITIONS = {
    "GENERATED": {"AWAITING_APPROVAL", "REJECTED", "REGENERATING"},
    "AWAITING_APPROVAL": {"APPROVED", "REJECTED", "REGENERATING"},
    "APPROVED": {"PUBLISHING", "REJECTED"},
    "REJECTED": {"REGENERATING"},
    "REGENERATING": {"AWAITING_APPROVAL", "REJECTED", "UPLOAD_FAILED"},
    "PUBLISHING": {"PUBLISHED", "UPLOAD_FAILED"},
    "PUBLISHED": set(),
    "UPLOAD_FAILED": {"PUBLISHING", "REJECTED"},
}


def facebook_is_video(duration_seconds: float) -> bool:
    """True when the Facebook publisher routes the clip to /videos, not Reels."""
    from app.core.config import get_settings

    s = get_settings()
    if not s.FACEBOOK_REELS:
        return True
    long_seconds = max(0, int(s.FACEBOOK_LONG_VIDEO_SECONDS or 0))
    return bool(long_seconds and float(duration_seconds or 0) > long_seconds)


def post_url(platform: str, external_id: str, *, is_video: bool = False) -> str:
    platform = (platform or "").lower()
    external_id = external_id or ""
    if not external_id:
        return ""
    if platform == "facebook":
        if not is_video:
            return f"https://www.facebook.com/reel/{external_id}/"
        from app.core.config import get_settings

        page = (get_settings().FACEBOOK_PAGE_ID or "").strip()
        video_id = external_id.split("_", 1)[1] if "_" in external_id else external_id
        if page:
            return f"https://www.facebook.com/{page}/videos/{video_id}/"
        return f"https://www.facebook.com/watch/?v={video_id}"
    if platform == "instagram":
        return f"https://www.instagram.com/reel/{external_id}/"
    if platform == "youtube":
        return f"https://youtu.be/{external_id}"
    if platform == "tiktok":
        return f"https://www.tiktok.com/@me/video/{external_id}"
    return external_id


async def _log(db, entity_type: str, entity_id: str, old: str, new: str,
               reason: str = "") -> None:
    db.add(StateTransition(entity_type=entity_type, entity_id=entity_id,
                           from_state=old or "", to_state=new or "",
                           reason=(reason or "")[:2000]))
    await db.commit()


class WorkflowUseCase:
    async def create_job(self, db, *, user_id: str, movie_title: str = "",
                         source_id: str = "", master_video_id: str = "",
                         platform: str = "facebook", series_key: str = "",
                         full_url: str = "", payload: dict | None = None,
                         state: str = "CREATED") -> WorkflowJob:
        if state not in JOB_STATES:
            raise ValueError(f"unknown job state: {state}")
        job = WorkflowJob(
            id=uuid.uuid4().hex, user_id=user_id, state=state,
            source_id=source_id or "", master_video_id=master_video_id or "",
            movie_title=(movie_title or "")[:512], platform=platform or "facebook",
            series_key=series_key or "", full_url=full_url or "",
            payload=payload or {}, result={})
        db.add(job)
        await db.commit()
        await db.refresh(job)
        await _log(db, "job", job.id, "", state, "created")
        return job

    async def get(self, db, job_id: str) -> WorkflowJob | None:
        return (await db.execute(
            select(WorkflowJob).where(WorkflowJob.id == job_id))).scalars().first()

    async def list_jobs(self, db, user_id: str = "", limit: int = 20) -> list[WorkflowJob]:
        q = select(WorkflowJob).order_by(WorkflowJob.created_at.desc()).limit(limit)
        if user_id:
            q = q.where(WorkflowJob.user_id == user_id)
        return list((await db.execute(q)).scalars().all())

    async def active_job(self, db, user_id: str) -> WorkflowJob | None:
        return (await db.execute(
            select(WorkflowJob).where(
                WorkflowJob.user_id == user_id,
                WorkflowJob.state.notin_(["COMPLETED", "FAILED", "CANCELLED"]))
            .order_by(WorkflowJob.created_at.desc()))).scalars().first()

    async def set_state(self, db, job: WorkflowJob, state: str,
                        reason: str = "", **fields) -> WorkflowJob:
        if state not in JOB_STATES:
            raise ValueError(f"unknown job state: {state}")
        allowed = JOB_TRANSITIONS.get(job.state, set())
        if state != job.state and state not in allowed:
            raise ValueError(f"invalid job transition {job.state} -> {state}")
        old = job.state
        job.state = state
        for k, v in fields.items():
            if hasattr(job, k):
                setattr(job, k, v)
        job.updated_at = datetime.utcnow()
        await db.commit()
        await db.refresh(job)
        if old != state:
            await _log(db, "job", job.id, old, state, reason)
        return job

    async def cancel(self, db, job_id: str, user_id: str = "") -> WorkflowJob:
        job = await self.get(db, job_id)
        if job is None:
            raise ValueError("job not found")
        if user_id and job.user_id != user_id:
            raise PermissionError("job belongs to another user")
        if job.state in ("PUBLISHING", "COMPLETED", "CANCELLED"):
            raise ValueError(f"cannot cancel job in state {job.state}")
        await self.set_state(db, job, "CANCELLED", reason="user cancelled")
        approvals = (await db.execute(
            select(ClipApproval).where(ClipApproval.workflow_job_id == job.id)
        )).scalars().all()
        clip_ids = [a.clip_id for a in approvals]
        if clip_ids:
            await db.execute(
                update(ScheduledPost).where(
                    ScheduledPost.clip_id.in_(clip_ids),
                    ScheduledPost.status == "queued").values(status="cancelled"))
            await db.commit()
        return job

    async def summary(self, db, job: WorkflowJob) -> dict:
        rows = (await db.execute(
            select(ClipApproval).where(ClipApproval.workflow_job_id == job.id)
        )).scalars().all()
        counts: dict[str, int] = {}
        for r in rows:
            counts[r.state] = counts.get(r.state, 0) + 1
        parts = await MoviePartUseCase().counts(db, job.id)
        return {"job_id": job.id, "state": job.state, "movie": job.movie_title,
                "platform": job.platform, "clips": len(rows), "counts": counts,
                "movie_parts": parts, "error": job.error or ""}


class ApprovalUseCase:
    async def ensure(self, db, clip_id: str, workflow_job_id: str = "",
                     position: int = 0, state: str = "GENERATED") -> ClipApproval:
        row = (await db.execute(
            select(ClipApproval).where(ClipApproval.clip_id == clip_id))).scalars().first()
        if row is not None:
            if workflow_job_id and not row.workflow_job_id:
                row.workflow_job_id = workflow_job_id
                row.position = position
                await db.commit()
            return row
        row = ClipApproval(clip_id=clip_id, workflow_job_id=workflow_job_id,
                           position=position, state=state)
        db.add(row)
        await db.commit()
        await db.refresh(row)
        await _log(db, "clip", clip_id, "", state, "created")
        return row

    async def get(self, db, clip_id: str) -> ClipApproval | None:
        return (await db.execute(
            select(ClipApproval).where(ClipApproval.clip_id == clip_id))).scalars().first()

    async def require(self, db, clip_id: str) -> ClipApproval:
        row = await self.get(db, clip_id)
        if row is None:
            raise ValueError("clip has no approval record")
        return row

    async def list_for_job(self, db, job_id: str) -> list[ClipApproval]:
        return list((await db.execute(
            select(ClipApproval).where(ClipApproval.workflow_job_id == job_id)
            .order_by(ClipApproval.position))).scalars().all())

    async def next_pending(self, db, job_id: str) -> ClipApproval | None:
        return (await db.execute(
            select(ClipApproval).where(
                ClipApproval.workflow_job_id == job_id,
                ClipApproval.state == "AWAITING_APPROVAL")
            .order_by(ClipApproval.position))).scalars().first()

    async def _transition(self, db, clip_id: str, from_states: set[str],
                          to_state: str, reason: str = "", **fields) -> ClipApproval:
        if to_state not in CLIP_STATES:
            raise ValueError(f"unknown clip state: {to_state}")
        row = await self.require(db, clip_id)
        if row.state not in from_states and row.state != to_state:
            raise ValueError(f"clip is {row.state}, expected {sorted(from_states)}")
        values = {"state": to_state, "updated_at": datetime.utcnow(), **fields}
        res = await db.execute(
            update(ClipApproval).where(
                ClipApproval.clip_id == clip_id,
                ClipApproval.state.in_(from_states)).values(**values))
        await db.commit()
        if res.rowcount == 0:
            # Duplicate/racing callback: return current row, never re-apply.
            return await self.require(db, clip_id)
        await _log(db, "clip", clip_id, row.state, to_state, reason)
        return await self.require(db, clip_id)

    async def _sync_movie_part(self, db, clip_id: str, **values) -> None:
        """Mirror reel approval/publish state onto the movie part summary."""
        values["updated_at"] = datetime.utcnow()
        await db.execute(
            update(MoviePart).where(MoviePart.reel_clip_id == clip_id)
            .values(**values))
        await db.commit()

    async def approve(self, db, clip_id: str, approved_by: str) -> ClipApproval:
        row = await self._transition(
            db, clip_id, {"GENERATED", "AWAITING_APPROVAL"}, "APPROVED",
            reason=f"approved by {approved_by}",
            approved_by=approved_by, approved_at=datetime.utcnow())
        await self._sync_movie_part(db, clip_id, reel_status="approved")
        return row

    async def reject(self, db, clip_id: str, reason: str = "") -> ClipApproval:
        row = await self._transition(
            db, clip_id, {"AWAITING_APPROVAL", "GENERATED", "APPROVED", "UPLOAD_FAILED"},
            "REJECTED", reason=reason or "rejected")
        await self._sync_movie_part(db, clip_id, reel_status="rejected")
        return row

    async def regenerating(self, db, clip_id: str) -> ClipApproval:
        row = await self._transition(
            db, clip_id, {"AWAITING_APPROVAL", "REJECTED", "GENERATED"},
            "REGENERATING", reason="regenerate requested")
        await self._sync_movie_part(db, clip_id, reel_status="generating")
        return row

    async def mark_publishing(self, db, clip_id: str) -> ClipApproval:
        return await self._transition(
            db, clip_id, {"APPROVED", "UPLOAD_FAILED"}, "PUBLISHING")

    async def mark_published(self, db, clip_id: str, url: str = "") -> ClipApproval:
        row = await self._transition(
            db, clip_id, {"PUBLISHING", "APPROVED"}, "PUBLISHED",
            reason=f"published: {url[:300]}", published_url=url or "")
        await self._sync_movie_part(
            db, clip_id, reel_status="published", reel_url=url or "",
            reel_error="")
        return row

    async def mark_upload_failed(self, db, clip_id: str, error: str = "") -> ClipApproval:
        row = await self._transition(
            db, clip_id, {"PUBLISHING", "APPROVED"}, "UPLOAD_FAILED",
            reason=(error or "upload failed")[:2000])
        await self._sync_movie_part(
            db, clip_id, reel_status="upload_failed",
            reel_error=(error or "upload failed")[:500])
        return row

    async def retry_upload(self, db, clip_id: str) -> ClipApproval:
        """Re-arm a clip whose previous upload failed, without user review.

        Used by the movie pipeline when a large full part was rejected by the
        platform and is retried with a different upload strategy.
        """
        row = await self._transition(
            db, clip_id, {"UPLOAD_FAILED", "PUBLISHING"}, "APPROVED",
            reason="upload retry")
        await self._sync_movie_part(
            db, clip_id, reel_status="pending", reel_error="")
        return row

    async def set_note(self, db, clip_id: str, note: str) -> ClipApproval:
        row = await self.require(db, clip_id)
        row.note = (note or "")[:2000]
        row.updated_at = datetime.utcnow()
        await db.commit()
        await db.refresh(row)
        return row

    async def set_metadata(self, db, clip_id: str, *, title: str | None = None,
                           description: str | None = None,
                           hashtags: str | None = None) -> Clip:
        clip = (await db.execute(select(Clip).where(Clip.id == clip_id))).scalars().first()
        if clip is None:
            raise ValueError("clip not found")
        if title is not None:
            clip.title = title[:512]
        if description is not None:
            clip.description = description[:2000]
        if hashtags is not None:
            clip.hashtags = hashtags[:2000]
        await db.commit()
        await db.refresh(clip)
        return clip

    async def counts(self, db, job_id: str) -> dict:
        rows = await self.list_for_job(db, job_id)
        out: dict[str, int] = {}
        for r in rows:
            out[r.state] = out.get(r.state, 0) + 1
        return out

    async def total(self, db, job_id: str) -> int:
        return int((await db.execute(
            select(func.count()).select_from(ClipApproval).where(
                ClipApproval.workflow_job_id == job_id))).scalar() or 0)


class MoviePartUseCase:
    """Persist full-part -> reel progress for the cinema pipeline."""

    async def create(self, db, *, workflow_job_id: str, user_id: str,
                     series_key: str, part: int,
                     long_clip_id: str = "") -> MoviePart:
        row = (await db.execute(
            select(MoviePart).where(
                MoviePart.workflow_job_id == workflow_job_id,
                MoviePart.part == int(part)))).scalars().first()
        if row is not None:
            # A retry cuts a fresh long part; reset progress for the new file
            # so it is uploaded and reeled again instead of pointing at bytes
            # that may already have been swept.
            if long_clip_id and row.long_clip_id != long_clip_id:
                row.long_clip_id = long_clip_id
                row.long_url = ""
                row.long_status = "pending"
                row.long_error = ""
                row.reel_clip_id = ""
                row.reel_url = ""
                row.reel_status = "pending"
                row.reel_error = ""
                row.updated_at = datetime.utcnow()
                await db.commit()
                await db.refresh(row)
            return row
        row = MoviePart(
            workflow_job_id=workflow_job_id, user_id=str(user_id),
            series_key=series_key or "", part=int(part),
            long_clip_id=long_clip_id or "")
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return row

    async def get(self, db, part_id: str) -> MoviePart | None:
        return (await db.execute(
            select(MoviePart).where(MoviePart.id == part_id))).scalars().first()

    async def for_job(self, db, job_id: str) -> list[MoviePart]:
        return list((await db.execute(
            select(MoviePart).where(MoviePart.workflow_job_id == job_id)
            .order_by(MoviePart.part))).scalars().all())

    async def for_long_clip(self, db, clip_id: str) -> MoviePart | None:
        return (await db.execute(
            select(MoviePart).where(
                MoviePart.long_clip_id == clip_id))).scalars().first()

    async def for_reel_clip(self, db, clip_id: str) -> MoviePart | None:
        return (await db.execute(
            select(MoviePart).where(
                MoviePart.reel_clip_id == clip_id))).scalars().first()

    async def update(self, db, row: MoviePart, **fields) -> MoviePart:
        for key, value in fields.items():
            if hasattr(row, key):
                setattr(row, key, value)
        row.updated_at = datetime.utcnow()
        await db.commit()
        await db.refresh(row)
        return row

    async def counts(self, db, job_id: str) -> dict:
        rows = await self.for_job(db, job_id)
        out = {
            "total": len(rows),
            "long_uploaded": sum(1 for r in rows
                                 if r.long_status == "uploaded"),
            "long_pending": sum(1 for r in rows if r.long_status in (
                "pending", "uploading")),
            "long_failed": sum(1 for r in rows
                               if r.long_status == "failed"),
            "long_skipped": sum(1 for r in rows
                                if r.long_status == "skipped"),
            "reels_pending": sum(1 for r in rows if r.reel_status in (
                "pending", "generating")),
            "reels_awaiting": sum(1 for r in rows
                                  if r.reel_status == "awaiting_approval"),
            "reels_approved": sum(1 for r in rows
                                  if r.reel_status == "approved"),
            "reels_ready": sum(1 for r in rows if r.reel_status in (
                "awaiting_approval", "approved", "published")),
            "reels_published": sum(1 for r in rows
                                   if r.reel_status == "published"),
            "reels_rejected": sum(1 for r in rows
                                  if r.reel_status == "rejected"),
            "reels_failed": sum(1 for r in rows
                                if r.reel_status in ("failed",
                                                     "upload_failed")),
        }
        return out

    @staticmethod
    def out(row: MoviePart) -> dict:
        return {
            "id": row.id, "part": int(row.part or 0),
            "series_key": row.series_key or "",
            "long_clip_id": row.long_clip_id or "",
            "long_url": row.long_url or "",
            "long_status": row.long_status or "",
            "long_error": row.long_error or "",
            "reel_clip_id": row.reel_clip_id or "",
            "reel_url": row.reel_url or "",
            "reel_status": row.reel_status or "",
            "reel_error": row.reel_error or "",
        }
