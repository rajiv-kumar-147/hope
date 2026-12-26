"""Operational status: credentials, storage and retention."""

from fastapi import APIRouter, Depends
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import get_db, ok
from app.core.config import get_settings
from app.core.storage import build_storage
from app.infrastructure.credentials.runtime import (
    credentials_status, credentials_validation_status)

router = APIRouter(tags=["ops"])


@router.get("/ops/status")
async def ops_status(db: AsyncSession = Depends(get_db)):
    s = get_settings()
    storage = build_storage()
    return ok({
        "env": s.ENV,
        "storage": storage.usage(),
        "credentials": credentials_status(),
        "credential_validation": credentials_validation_status(),
        "retention": {
            "enabled": bool(s.RETENTION_ENABLED),
            "interval_minutes": int(s.RETENTION_INTERVAL_MINUTES),
            "clip_grace_hours": int(s.RETENTION_CLIP_GRACE_HOURS),
            "orphan_hours": int(s.RETENTION_ORPHAN_HOURS),
        },
    })


@router.get("/ops/retention/preview")
async def retention_preview(db: AsyncSession = Depends(get_db)):
    from app.application.usecases.retention import RetentionUseCase

    out = await RetentionUseCase(build_storage()).sweep(
        db, dry_run=True,
        orphan_hours=get_settings().RETENTION_ORPHAN_HOURS)
    return ok(out)
