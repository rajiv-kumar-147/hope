"""Publish use-case: schedule -> due poll -> upload with 3x retry (myidea.md §5).

Idempotent: external_post_id set once on real success; a post already done
is never re-uploaded. dry_run validates + completes without platform APIs.
"""

from datetime import datetime, timedelta

import httpx
from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.application.usecases.workflow import (ApprovalUseCase,
                                               facebook_is_video, post_url)
from app.core.config import get_settings
from app.core.storage import Storage
from app.infrastructure.db_models import (Clip, Job, PublishRecord,
                                          ScheduledPost)
from app.infrastructure.publishers import factory as pub_factory
from app.infrastructure.publishers.base import ClipPayload

MAX_ATTEMPTS = 3
ACCOUNT = "primary"


def post_out(p: ScheduledPost) -> dict:
    return {"id": p.id, "clip_id": p.clip_id, "platform": p.platform,
            "run_at": p.run_at.isoformat() if p.run_at else "",
            "status": p.status, "external_post_id": p.external_post_id,
            "error": p.error, "attempts": p.attempts, "dry_run": p.dry_run}


def _next_best_time() -> datetime:
    """Best-time heuristic V1: next 18:00 UTC."""
    now = datetime.utcnow()
    target = now.replace(hour=18, minute=0, second=0, microsecond=0)
    if target <= now:
        target += timedelta(days=1)
    return target


class PublishUseCase:
    def __init__(self, storage: Storage) -> None:
        self._storage = storage

    async def schedule(self, db, *, clip_ids: list[str], platforms: list[str],
                       schedule_type: str = "now", run_at: str = "",
                       dry_run: bool = False,
                       user_id: str = "local") -> tuple[Job, list[ScheduledPost]]:
        platforms = [p.lower() for p in platforms]
        for p in platforms:
            if p not in pub_factory.PLATFORMS:
                raise ValueError(f"unknown platform: {p}")
        if not clip_ids:
            raise ValueError("no clip_ids")
        if len(clip_ids) * len(platforms) > 20:
            raise ValueError("max 20 posts per request on free tier")
        now = datetime.utcnow()
        if schedule_type == "now":
            base = now
        elif schedule_type == "best":
            base = _next_best_time()
        elif schedule_type == "custom":
            try:
                base = datetime.fromisoformat(run_at)
            except ValueError:
                raise ValueError("custom needs ISO run_at") from None
            if base < now - timedelta(minutes=1):
                raise ValueError("run_at is in the past")
        else:
            raise ValueError("schedule_type: now|best|custom")
        posts: list[ScheduledPost] = []
        for cid in clip_ids:
            clip = (await db.execute(select(Clip).where(Clip.id == cid))).scalars().first()
            if clip is None:
                raise ValueError(f"clip not found: {cid}")
            if not (clip.title or "").strip():
                raise ValueError(f"clip not packaged (run package first): {cid}")
            approval = await ApprovalUseCase().get(db, cid)
            if get_settings().REQUIRE_APPROVAL and not dry_run:
                if approval is None or approval.state not in ("APPROVED", "PUBLISHED"):
                    state = approval.state if approval else "none"
                    raise ValueError(f"clip not approved: {cid} (state={state})")
            for plat in platforms:
                existing = (await db.execute(
                    select(ScheduledPost).where(
                        ScheduledPost.clip_id == cid,
                        ScheduledPost.platform == plat,
                        ScheduledPost.dry_run.is_(False),
                        ScheduledPost.status.in_(["queued", "done"]))
                )).scalars().first()
                if existing is not None:
                    state = "published" if existing.status == "done" else "scheduled"
                    raise ValueError(f"clip already {state} on {plat}: {cid}")
                posts.append(ScheduledPost(
                    user_id=user_id, clip_id=cid, platform=plat,
                    run_at=base, status="queued", dry_run=dry_run))
                db.add(posts[-1])
        job = Job(user_id=user_id, type="publish", status="done", progress=100,
                  payload={"clip_ids": clip_ids, "platforms": platforms,
                           "schedule_type": schedule_type, "dry_run": dry_run},
                  result={}, checkpoint="scheduled")
        db.add(job)
        await db.commit()
        for p in posts:
            await db.refresh(p)
        await db.refresh(job)
        job.result = {"post_ids": [p.id for p in posts]}
        await db.commit()
        # Fire immediately-due dry runs inline so POST returns final state.
        await self.process_due(db, now=now)
        for p in posts:
            await db.refresh(p)
        return job, posts

    async def process_due(self, db, now: datetime | None = None,
                          clip_ids: list[str] | None = None) -> dict:
        """Upload due queued posts. Returns {"processed","done","failed"}."""
        now = now or datetime.utcnow()
        q = select(ScheduledPost).where(
            ScheduledPost.status == "queued", ScheduledPost.run_at <= now,
            ScheduledPost.attempts < MAX_ATTEMPTS)
        if clip_ids:
            q = q.where(ScheduledPost.clip_id.in_(clip_ids))
        rows = (await db.execute(q)).scalars().all()
        done = failed = 0
        published_clips: set[str] = set()
        for post in rows:
            if post.status != "queued":  # idempotency guard
                continue
            if post.external_post_id:  # already posted, never double-post
                post.status = "done"
                continue
            if post.dry_run:
                post.status = "done"
                post.external_post_id = "dry_run"
                post.updated_at = datetime.utcnow()
                done += 1
                continue
            post.attempts += 1
            try:
                ext_id, is_video = await self._upload_one(db, post)
                post.status = "done"
                post.external_post_id = ext_id
                post.error = ""
                published_clips.add(post.clip_id)
                try:
                    url = post_url(post.platform, ext_id, is_video=is_video)
                    await ApprovalUseCase().mark_published(db, post.clip_id, url)
                except Exception:
                    pass
                done += 1
            except Exception as exc:
                post.error = str(exc)[:2000]
                if post.attempts >= MAX_ATTEMPTS:
                    post.status = "dead"  # dead-letter, needs human look
                    try:
                        await ApprovalUseCase().mark_upload_failed(
                            db, post.clip_id, post.error)
                    except Exception:
                        pass
                # else stays queued; scheduler backs off via run_at push
                post.run_at = now + timedelta(minutes=2 ** post.attempts)
                failed += 1
            post.updated_at = datetime.utcnow()
        await db.commit()
        if published_clips:
            # Delete a clip only after *every* platform for it is terminal.
            # A still-queued platform makes sweep_clips skip it.
            try:
                from app.application.usecases.retention import RetentionUseCase

                await RetentionUseCase(self._storage).sweep_clips(
                    db, clip_ids=list(published_clips),
                    ignore_grace=True, limit=len(published_clips))
            except Exception:
                pass
        return {"processed": len(rows), "done": done, "failed": failed}

    async def _upload_one(self, db, post: ScheduledPost) -> tuple[str, bool]:
        clip = (await db.execute(
            select(Clip).where(Clip.id == post.clip_id))).scalars().first()
        if clip is None:
            raise RuntimeError("clip deleted; cancelling post")
        duration = max(0.0, float((clip.end or 0.0) - (clip.start or 0.0)))
        is_video = bool(post.platform == "facebook"
                        and facebook_is_video(duration))

        approval_uc = ApprovalUseCase()
        if get_settings().REQUIRE_APPROVAL:
            approval = await approval_uc.get(db, clip.id)
            if approval is None or approval.state not in (
                    "APPROVED", "UPLOAD_FAILED", "PUBLISHING"):
                state = approval.state if approval else "none"
                raise RuntimeError(f"clip not approved (state={state})")

        # Duplicate-upload guard: claim (clip, platform, account) atomically.
        rec = (await db.execute(
            select(PublishRecord).where(
                PublishRecord.clip_id == clip.id,
                PublishRecord.platform == post.platform,
                PublishRecord.account == ACCOUNT))).scalars().first()
        if rec is not None:
            if rec.status == "done":
                return rec.external_post_id, is_video
            if rec.status in ("uploading", "unknown"):
                raise RuntimeError(
                    "upload already in progress or timed out; not retrying "
                    "blindly to avoid a duplicate post")
            rec.status = "uploading"
            rec.error = ""
            await db.commit()
        else:
            rec = PublishRecord(clip_id=clip.id, platform=post.platform,
                                account=ACCOUNT, status="uploading")
            db.add(rec)
            try:
                await db.commit()
            except IntegrityError:
                await db.rollback()
                rec = (await db.execute(
                    select(PublishRecord).where(
                        PublishRecord.clip_id == clip.id,
                        PublishRecord.platform == post.platform,
                        PublishRecord.account == ACCOUNT))).scalars().first()
                if rec is not None and rec.status == "done":
                    return rec.external_post_id, is_video
                raise RuntimeError("upload already claimed by another worker") from None

        try:
            await approval_uc.mark_publishing(db, clip.id)
        except Exception:
            pass  # already publishing/published

        uploader = pub_factory.create(post.platform)
        thumb_path = ""
        try:
            local_thumb = self._storage.local_path(clip.thumb or "")
            if local_thumb is not None and local_thumb.is_file():
                thumb_path = str(local_thumb)
        except Exception:
            thumb_path = ""
        payload = ClipPayload(
            clip_id=clip.id, title=clip.title, description=clip.description or "",
            hashtags=[t for t in (clip.hashtags or "").split(",") if t],
            video_url=clip.s3_url,
            duration_seconds=max(0.0, float(
                (clip.end or 0.0) - (clip.start or 0.0))),
            thumbnail_url=(clip.thumb or ""),
            thumbnail_path=thumb_path)
        try:
            file_path = await self._resolve_file(clip.s3_url)
            ext_id = await uploader.publish(payload, file_path)
            if post.platform == "facebook":
                is_video = bool(getattr(uploader, "last_was_video", is_video))
        except Exception as exc:
            timed_out = isinstance(
                exc, (httpx.TimeoutException, httpx.ReadTimeout, httpx.ConnectTimeout))
            rec.status = "unknown" if timed_out else "failed"
            rec.error = str(exc)[:2000]
            await db.commit()
            raise
        rec.status = "done"
        rec.external_post_id = str(ext_id)
        rec.error = ""
        await db.commit()
        return str(ext_id), is_video

    async def _resolve_file(self, s3_url: str) -> str:
        from pathlib import Path

        if (s3_url or "").startswith("/media/"):
            cand = str(Path(str(self._storage.local_dir))
                       / s3_url.split("/media/", 1)[1])
            if Path(cand).is_file():
                return cand
            raise RuntimeError("clip file missing from local storage")
        if (s3_url or "").startswith("http"):
            from app.infrastructure.clippers import ffmpeg_clipper

            return await ffmpeg_clipper.resolve_source_to_file(
                s3_url, str(self._storage.local_dir))
        raise RuntimeError("unsupported clip url")

    async def list_posts(self, db, clip_id: str = "", status: str = "") -> list[ScheduledPost]:
        q = select(ScheduledPost).order_by(ScheduledPost.created_at.desc())
        if clip_id:
            q = q.where(ScheduledPost.clip_id == clip_id)
        if status:
            q = q.where(ScheduledPost.status == status)
        return list((await db.execute(q)).scalars().all())

    async def get(self, db, post_id: str) -> ScheduledPost | None:
        return (await db.execute(
            select(ScheduledPost).where(ScheduledPost.id == post_id))).scalars().first()

    async def cancel(self, db, post_id: str) -> ScheduledPost:
        post = await self.get(db, post_id)
        if post is None:
            raise ValueError("post not found")
        if post.status != "queued":
            raise ValueError(f"cannot cancel post with status {post.status}")
        post.status = "cancelled"
        post.updated_at = datetime.utcnow()
        await db.commit()
        await db.refresh(post)
        return post
