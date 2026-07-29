"""Analytics use-case: refresh snapshots + dashboard summary (myidea.md §5 Module 7).

Summary answers: best clip, best platform, best post time — computed from
the latest snapshot per scheduled_post (no extra tables needed).
"""

from collections import defaultdict
from datetime import datetime, timedelta

from sqlalchemy import select

from app.infrastructure.analytics import fetchers
from app.infrastructure.db_models import Analytics, ScheduledPost

RECENT_DAYS = 7
REFRESH_CAP = 20


def row_out(a: Analytics) -> dict:
    return {"id": a.id, "scheduled_post_id": a.scheduled_post_id,
            "clip_id": a.clip_id, "platform": a.platform,
            "views": a.views, "likes": a.likes,
            "comments": a.comments, "shares": a.shares,
            "note": a.note,
            "fetched_at": a.fetched_at.isoformat() if a.fetched_at else ""}


class AnalyticsUseCase:
    async def refresh_post(self, db, post_id: str) -> Analytics:
        from app.core.config import get_settings

        post = (await db.execute(
            select(ScheduledPost).where(ScheduledPost.id == post_id))).scalars().first()
        if post is None:
            raise ValueError("post not found")
        if post.status != "done" or not post.external_post_id:
            raise ValueError(f"post not published yet (status={post.status})")
        stats = await fetchers.fetch_for_post(
            post.platform, post.external_post_id, get_settings())
        row = Analytics(scheduled_post_id=post.id, clip_id=post.clip_id,
                        platform=post.platform, views=stats["views"],
                        likes=stats["likes"], comments=stats["comments"],
                        shares=stats["shares"], note=stats["note"])
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return row

    async def refresh_recent(self, db, now: datetime | None = None) -> dict:
        """Scheduler entry: refresh done posts from the last 7 days (cap 20)."""
        now = now or datetime.utcnow()
        cutoff = now - timedelta(days=RECENT_DAYS)
        rows = (await db.execute(
            select(ScheduledPost).where(
                ScheduledPost.status == "done",
                ScheduledPost.updated_at >= cutoff)
            .order_by(ScheduledPost.updated_at.desc())
            .limit(REFRESH_CAP))).scalars().all()
        ok = failed = 0
        for post in rows:
            try:
                from app.core.config import get_settings

                stats = await fetchers.fetch_for_post(
                    post.platform, post.external_post_id, get_settings())
                db.add(Analytics(
                    scheduled_post_id=post.id, clip_id=post.clip_id,
                    platform=post.platform, views=stats["views"],
                    likes=stats["likes"], comments=stats["comments"],
                    shares=stats["shares"], note=stats["note"]))
                ok += 1
            except Exception:
                failed += 1
        await db.commit()
        return {"refreshed": len(rows), "ok": ok, "failed": failed}
