"""Operational status and the read-only media activity feed."""

import re

from fastapi import APIRouter, Depends, Query
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import get_db, ok
from app.core.config import get_settings
from app.core.storage import build_storage
from app.infrastructure.credentials.runtime import (
    credentials_status, credentials_validation_status)
from app.infrastructure.db_models import (Job, ScheduledPost, StateTransition,
                                           WorkflowJob)

router = APIRouter(tags=["ops"])

_WORKFLOW_TERMINAL = {"COMPLETED", "FAILED", "CANCELLED"}
_JOB_TERMINAL = {"done", "failed", "cancelled"}
_POST_TERMINAL = {"done", "dead", "cancelled"}
_SECRET_MARKERS = ("password", "secret", "api_key", "token", "access_token",
                   "refresh_token", "authorization", "private_key")
_SECRET_TEXT = re.compile(
    r"(?i)\b(api[_-]?key|token|access[_-]?token|refresh[_-]?token|password|secret|"
    r"authorization|private[_-]?key)(\s*[:=]\s*)([^\s,;&]+)")
_BEARER_TEXT = re.compile(r"(?i)\bbearer\s+[a-z0-9._~+/-]+")


def _safe_text(value) -> str:
    text = str(value or "")
    text = _SECRET_TEXT.sub(lambda match: f"{match.group(1)}{match.group(2)}[redacted]", text)
    return _BEARER_TEXT.sub("Bearer [redacted]", text)


def _safe(value):
    """Return developer detail while removing credentials by key name."""
    if isinstance(value, dict):
        return {
            str(key): ("[redacted]" if any(marker in str(key).lower()
                                      for marker in _SECRET_MARKERS)
                       else _safe(item))
            for key, item in value.items()
        }
    if isinstance(value, list):
        return [_safe(item) for item in value]
    if isinstance(value, str):
        return _safe_text(value)
    return value


def _iso(value) -> str:
    return value.isoformat() if value else ""


def _status_group(status: str, terminal: bool) -> str:
    normalized = str(status or "").lower()
    if normalized in {"failed", "dead", "upload_failed"}:
        return "failed"
    if normalized in {"awaiting_clip_approval", "awaiting_approval",
                      "regenerating"}:
        return "attention"
    if terminal:
        return "completed"
    return "active"


def _workflow_out(row: WorkflowJob, *, detail: bool = False) -> dict:
    result = row.result or {}
    payload = row.payload or {}
    stage = str(result.get("stage") or row.state).lower()
    actions = []
    if row.state == "FAILED" and payload.get("kind") == "faceless":
        actions.append("retry")
    if row.state == "AWAITING_CLIP_APPROVAL":
        actions.append("review")
    terminal = row.state in _WORKFLOW_TERMINAL
    out = {
        "id": row.id, "kind": "workflow", "subkind": payload.get("kind", "workflow"),
        "status": row.state, "stage": stage,
        "progress": int(result.get("progress") or 0),
        "title": _safe_text(row.movie_title) or "Untitled workflow",
        "checkpoint": _safe_text(result.get("checkpoint") or stage).replace("_", " "),
        "provider": _safe(result.get("providers") or result.get("provider") or ""),
        "platform": row.platform or "", "error": _safe_text(row.error),
        "created_at": _iso(row.created_at), "updated_at": _iso(row.updated_at),
        "terminal": terminal, "status_group": _status_group(row.state, terminal),
        "allowed_actions": actions,
    }
    if detail:
        out.update({"payload": _safe(payload), "result": _safe(result)})
    return out


def _job_out(row: Job, *, detail: bool = False) -> dict:
    actions = []
    terminal = row.status in _JOB_TERMINAL
    out = {
        "id": row.id, "kind": "job", "subkind": row.type,
        "status": row.status, "stage": row.checkpoint or row.status,
        "progress": int(row.progress or 0),
        "title": _safe_text((row.payload or {}).get("title") or row.type).replace("_", " "),
        "checkpoint": _safe_text(row.checkpoint or row.status), "provider": "", "platform": "",
        "error": _safe_text(row.error), "created_at": _iso(row.created_at),
        "updated_at": _iso(row.updated_at), "terminal": terminal,
        "status_group": _status_group(row.status, terminal),
        "allowed_actions": actions,
    }
    if detail:
        out.update({"payload": _safe(row.payload or {}),
                    "result": _safe(row.result or {})})
    return out


def _post_out(row: ScheduledPost, *, detail: bool = False) -> dict:
    actions = ["cancel"] if row.status == "queued" else []
    terminal = row.status in _POST_TERMINAL
    out = {
        "id": row.id, "kind": "post", "subkind": row.platform,
        "status": row.status, "stage": "dry run" if row.dry_run else row.status,
        "progress": 100 if row.status == "done" else 0,
        "title": f"{row.platform.title()} post", "checkpoint": row.status,
        "provider": row.platform, "platform": row.platform, "error": _safe_text(row.error),
        "created_at": _iso(row.created_at), "updated_at": _iso(row.updated_at),
        "terminal": terminal, "status_group": _status_group(row.status, terminal),
        "allowed_actions": actions,
        "dry_run": bool(row.dry_run), "run_at": _iso(row.run_at),
    }
    if detail:
        out["result"] = {"clip_id": row.clip_id, "attempts": row.attempts,
                         "external_post_id": row.external_post_id}
    return out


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


@router.get("/operations")
async def operations(status: str = Query(default="active"),
                     limit: int = Query(default=50, ge=1, le=200),
                     db: AsyncSession = Depends(get_db)):
    """Normalize heterogeneous work into one newest-first activity feed."""
    workflows = (await db.execute(
        select(WorkflowJob).order_by(WorkflowJob.updated_at.desc()).limit(limit)
    )).scalars().all()
    jobs = (await db.execute(
        select(Job).order_by(Job.updated_at.desc()).limit(limit)
    )).scalars().all()
    posts = (await db.execute(
        select(ScheduledPost).order_by(ScheduledPost.updated_at.desc()).limit(limit)
    )).scalars().all()
    items = ([_workflow_out(row) for row in workflows]
             + [_job_out(row) for row in jobs]
             + [_post_out(row) for row in posts])
    if status == "active":
        items = [item for item in items if not item["terminal"]]
    elif status and status != "all":
        items = [item for item in items
                 if item["status_group"] == status.lower()
                 or str(item["status"]).lower() == status.lower()]
    items.sort(key=lambda item: item["updated_at"] or item["created_at"], reverse=True)
    return ok({"count": len(items[:limit]), "items": items[:limit]})


@router.get("/operations/{kind}/{operation_id}")
async def operation_detail(kind: str, operation_id: str,
                           db: AsyncSession = Depends(get_db)):
    item = None
    if kind == "workflow":
        row = (await db.execute(select(WorkflowJob).where(
            WorkflowJob.id == operation_id))).scalars().first()
        item = _workflow_out(row, detail=True) if row else None
    elif kind == "job":
        row = (await db.execute(select(Job).where(
            Job.id == operation_id))).scalars().first()
        item = _job_out(row, detail=True) if row else None
    elif kind == "post":
        row = (await db.execute(select(ScheduledPost).where(
            ScheduledPost.id == operation_id))).scalars().first()
        item = _post_out(row, detail=True) if row else None
    if item is None:
        return {"success": False, "data": None,
                "error": {"code": "not_found", "message": "operation not found"}}
    transitions = (await db.execute(select(StateTransition).where(
        StateTransition.entity_id == operation_id
    ).order_by(StateTransition.created_at))).scalars().all()
    item["transitions"] = [{"from": row.from_state, "to": row.to_state,
                            "reason": _safe_text(row.reason), "at": _iso(row.created_at)}
                           for row in transitions]
    return ok(item)
