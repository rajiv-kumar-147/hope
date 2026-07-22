"""Publish use-case: schedule -> due poll -> upload with 3x retry (myidea.md §5).

Idempotent: external_post_id set once on real success; a post already done
is never re-uploaded. dry_run validates + completes without platform APIs.
"""

from datetime import datetime, timedelta

from sqlalchemy import select

from app.core.storage import Storage
from app.infrastructure.db_models import Clip, Job, ScheduledPost
from app.infrastructure.publishers import factory as pub_factory
from app.infrastructure.publishers.base import ClipPayload

MAX_ATTEMPTS = 3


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
            for plat in platforms:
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
