"""Analytics endpoints (myidea.md §7 Module 7).

POST /analytics/refresh {post_id} -> live fetch + snapshot row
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


@router.post("/analytics/refresh")
async def refresh(body: RefreshIn, db: AsyncSession = Depends(get_db),
                  uc=Depends(get_analytics_uc)):
    try:
        row = await uc.refresh_post(db, body.post_id)
        return ok(row_out(row))
    except Exception as exc:
        return fail("refresh_failed", str(exc)[:500])


@router.get("/analytics")
async def summary(clip_id: str = Query(default="", max_length=64),
                  db: AsyncSession = Depends(get_db),
                  uc=Depends(get_analytics_uc)):
    try:
        return ok(await uc.summary(db, clip_id))
    except Exception as exc:
        return fail("analytics_failed", str(exc)[:500])
