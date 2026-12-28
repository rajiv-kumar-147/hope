"""Analytics endpoints (myidea.md §7 Module 7).

POST /analytics/refresh {post_id} -> live fetch + snapshot row
POST /analytics/facebook/sync -> fetch Facebook Page + video Insights
GET  /analytics/facebook -> Page metrics, video leaderboard, next-reel hint
GET  /analytics?clip_id= -> totals + best clip/platform/time + snapshots
"""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_analytics_uc, get_db, ok
from app.application.usecases.analytics import row_out

router = APIRouter(tags=["analytics"])


class RefreshIn(BaseModel):
    post_id: str = Field(min_length=1, max_length=64)


class FacebookSyncIn(BaseModel):
    period_days: int = Field(default=7, ge=1, le=90)
    video_limit: int = Field(default=500, ge=1, le=1000)
    enrich_top: int = Field(default=12, ge=0, le=50)


@router.post("/analytics/refresh")
async def refresh(body: RefreshIn, db: AsyncSession = Depends(get_db),
                  uc=Depends(get_analytics_uc)):
    try:
        row = await uc.refresh_post(db, body.post_id)
        return ok(row_out(row))
    except Exception as exc:
        return fail("refresh_failed", str(exc)[:500])


@router.post("/analytics/facebook/sync")
async def sync_facebook(body: FacebookSyncIn | None = None,
                        db: AsyncSession = Depends(get_db),
                        uc=Depends(get_analytics_uc)):
    body = body or FacebookSyncIn()
    try:
        await uc.sync_facebook_insights(
            db, period_days=body.period_days,
            video_limit=body.video_limit, enrich_top=body.enrich_top)
        return ok(await uc.facebook_overview(db))
    except Exception as exc:
        return fail("facebook_sync_failed", str(exc)[:500])


@router.get("/analytics/facebook")
async def facebook_insights(limit: int = Query(default=50, ge=1, le=200),
                            db: AsyncSession = Depends(get_db),
                            uc=Depends(get_analytics_uc)):
    try:
        return ok(await uc.facebook_overview(db, limit=limit))
    except Exception as exc:
        return fail("facebook_insights_failed", str(exc)[:500])


@router.get("/analytics")
async def summary(clip_id: str = Query(default="", max_length=64),
                  db: AsyncSession = Depends(get_db),
                  uc=Depends(get_analytics_uc)):
    try:
        return ok(await uc.summary(db, clip_id))
    except Exception as exc:
        return fail("analytics_failed", str(exc)[:500])
