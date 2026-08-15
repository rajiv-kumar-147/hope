"""GET /trending + GET /search (myidea.md §8)."""

from fastapi import APIRouter, Depends, Query

from app.api.v1.deps import fail, get_search_uc, get_trending_uc, ok

router = APIRouter(tags=["trending"])


@router.get("/trending")
async def trending(
    region: str = Query("IN", max_length=8),
    limit: int = Query(20, ge=1, le=50),
    uc=Depends(get_trending_uc),
):
    try:
        items, origin = await uc.execute(region, limit)
        return ok({"origin": origin, "count": len(items),
                   "items": [i.__dict__ for i in items]})
    except Exception as exc:
        return fail("trending_failed", str(exc)[:500])


@router.get("/search")
async def search(
    q: str = Query(..., min_length=1, max_length=200),
    region: str = Query("IN", max_length=8),
    limit: int = Query(10, ge=1, le=25),
    uc=Depends(get_search_uc),
):
    try:
        items = await uc.execute(q, region, limit)
        return ok({"count": len(items), "items": [i.__dict__ for i in items]})
    except Exception as exc:
        return fail("search_failed", str(exc)[:500])
