"""Publisher endpoints (myidea.md §8).

POST   /publish {clip_ids[], platforms[], schedule_type, run_at?, dry_run?}
GET    /posts?clip_id=&status=
GET    /posts/{post_id}
DELETE /posts/{post_id} (cancel queued; doubles as DMCA stop for pending)
"""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_db, get_publish_uc, ok
from app.application.usecases.publish import post_out
from app.core.config import get_settings

router = APIRouter(tags=["publish"])


class PublishIn(BaseModel):
    clip_ids: list[str] = Field(min_length=1, max_length=20)
    platforms: list[str] = Field(min_length=1, max_length=5)
    schedule_type: str = "now"
    run_at: str = ""
    dry_run: bool = False


@router.post("/publish")
async def publish(body: PublishIn, db: AsyncSession = Depends(get_db),
                  uc=Depends(get_publish_uc)):
    try:
        job, posts = await uc.schedule(
            db, clip_ids=body.clip_ids, platforms=body.platforms,
            schedule_type=body.schedule_type, run_at=body.run_at,
            dry_run=body.dry_run, user_id=get_settings().DEFAULT_USER_ID)
        return ok({"job_id": job.id, "count": len(posts),
                   "posts": [post_out(p) for p in posts]})
    except Exception as exc:
        return fail("publish_failed", str(exc)[:500])


@router.get("/posts")
async def list_posts(clip_id: str = Query(default=""),
                     status: str = Query(default=""),
                     db: AsyncSession = Depends(get_db),
                     uc=Depends(get_publish_uc)):
    try:
        rows = await uc.list_posts(db, clip_id, status)
        return ok({"count": len(rows), "items": [post_out(r) for r in rows]})
    except Exception as exc:
        return fail("posts_failed", str(exc)[:500])


@router.get("/posts/{post_id}")
async def get_post(post_id: str, db: AsyncSession = Depends(get_db),
                   uc=Depends(get_publish_uc)):
    try:
        row = await uc.get(db, post_id)
        if row is None:
            return fail("not_found", "post not found")
        return ok(post_out(row))
    except Exception as exc:
        return fail("post_failed", str(exc)[:500])


@router.delete("/posts/{post_id}")
async def cancel_post(post_id: str, db: AsyncSession = Depends(get_db),
                      uc=Depends(get_publish_uc)):
    try:
        row = await uc.cancel(db, post_id)
        return ok(post_out(row))
    except Exception as exc:
        return fail("cancel_failed", str(exc)[:500])
