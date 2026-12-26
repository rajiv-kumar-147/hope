"""Series part-number control endpoints (auto / manual / reset / lock)."""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_db, ok
from app.application.usecases import series as series_uc

router = APIRouter(tags=["series"])


class ResetIn(BaseModel):
    next: int = Field(default=1, ge=1)


class LockIn(BaseModel):
    locked: bool = True


@router.get("/series/{key}")
async def get_series(key: str, db: AsyncSession = Depends(get_db)):
    try:
        return ok(await series_uc.get_state(db, key))
    except Exception as exc:
        return fail("series_failed", str(exc)[:500])


@router.get("/series/{key}/next")
async def get_next(key: str, db: AsyncSession = Depends(get_db)):
    try:
        return ok({"series_key": series_uc.clean_key(key),
                   "next_part": await series_uc.next_part(db, key)})
    except Exception as exc:
        return fail("series_failed", str(exc)[:500])


@router.get("/series/{key}/parts")
async def get_parts(key: str, limit: int = Query(default=100, ge=1, le=500),
                    db: AsyncSession = Depends(get_db)):
    try:
        rows = await series_uc.list_parts(db, key)
        return ok({"count": len(rows), "items": rows[-limit:]})
    except Exception as exc:
        return fail("series_failed", str(exc)[:500])


@router.post("/series/{key}/reset")
async def reset(key: str, body: ResetIn, db: AsyncSession = Depends(get_db)):
    try:
        state = await series_uc.reset(db, key, body.next)
        return ok({"series_key": state.series_key,
                   "next_override": state.next_override,
                   "next_part": await series_uc.next_part(db, key)})
    except Exception as exc:
        return fail("series_reset_failed", str(exc)[:500])


@router.post("/series/{key}/lock")
async def lock(key: str, body: LockIn, db: AsyncSession = Depends(get_db)):
    try:
        state = await series_uc.set_locked(db, key, body.locked)
        return ok({"series_key": state.series_key, "locked": state.locked})
    except Exception as exc:
        return fail("series_lock_failed", str(exc)[:500])
