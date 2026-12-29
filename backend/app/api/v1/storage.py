"""Storage management endpoints: inventory, guarded deletes, cleanup."""

from fastapi import APIRouter, Depends, Query
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_db, ok
from app.application.usecases.storage_manager import StorageUseCase
from app.core.storage import build_storage

router = APIRouter(tags=["storage"])


def get_storage_uc() -> StorageUseCase:
    return StorageUseCase(build_storage())


class DeleteIn(BaseModel):
    url: str = Field(min_length=1, max_length=2048)
    force: bool = False


class BulkDeleteIn(BaseModel):
    urls: list[str] = Field(default_factory=list, max_length=200)
    force: bool = False


class CleanupIn(BaseModel):
    older_than_hours: int | None = Field(default=None, ge=1, le=24 * 365)
    dry_run: bool = True


class RetentionIn(BaseModel):
    dry_run: bool = True


@router.get("/storage")
async def storage_overview(
        kind: str = Query(default=""),
        q: str = Query(default="", max_length=200),
        sort: str = Query(default="size"),
        limit: int = Query(default=200, ge=1, le=500),
        offset: int = Query(default=0, ge=0),
        db: AsyncSession = Depends(get_db),
        uc: StorageUseCase = Depends(get_storage_uc)):
    try:
        return ok(await uc.overview(
            db, kind=kind.strip(), q=q, sort=sort,
            limit=limit, offset=offset))
    except Exception as exc:
        return fail("storage_failed", str(exc)[:500])


@router.post("/storage/delete")
async def storage_delete(body: DeleteIn,
                         db: AsyncSession = Depends(get_db),
                         uc: StorageUseCase = Depends(get_storage_uc)):
    try:
        out = await uc.delete_file(db, body.url, force=body.force)
        return ok(out)
    except ValueError as exc:
        return fail("delete_rejected", str(exc)[:500])
    except Exception as exc:
        await db.rollback()
        return fail("delete_failed", str(exc)[:500])


@router.post("/storage/bulk-delete")
async def storage_bulk_delete(body: BulkDeleteIn,
                              db: AsyncSession = Depends(get_db),
                              uc: StorageUseCase = Depends(get_storage_uc)):
    if not body.urls:
        return fail("invalid_request", "select at least one file")
    try:
        return ok(await uc.delete_files(
            db, body.urls, force=body.force))
    except Exception as exc:
        await db.rollback()
        return fail("delete_failed", str(exc)[:500])


@router.post("/storage/cleanup")
async def storage_cleanup(body: CleanupIn,
                          db: AsyncSession = Depends(get_db),
                          uc: StorageUseCase = Depends(get_storage_uc)):
    try:
        out = await uc.cleanup_orphans(
            db, older_than_hours=body.older_than_hours,
            dry_run=body.dry_run)
        out["summary"] = (await uc.overview(db, limit=1))["summary"]
        return ok(out)
    except Exception as exc:
        await db.rollback()
        return fail("cleanup_failed", str(exc)[:500])


@router.post("/storage/retention")
async def storage_retention(body: RetentionIn,
                            db: AsyncSession = Depends(get_db),
                            uc: StorageUseCase = Depends(get_storage_uc)):
    try:
        return ok(await uc.retention_sweep(db, dry_run=body.dry_run))
    except Exception as exc:
        await db.rollback()
        return fail("retention_failed", str(exc)[:500])
