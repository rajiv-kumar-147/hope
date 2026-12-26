"""Auto-incrementing part numbers per series/movie.

Control surface:
- ``part=0``  -> auto (next free number, transaction-safe).
- ``part=N``  -> manual override (never reuses an existing number).
- ``next_part`` previews without consuming.
- ``reset`` sets the next number (or a new series key for a true restart).
- ``locked`` freezes auto-assignment; manual numbers still work.
"""

import re
from datetime import datetime

from sqlalchemy import func, select
from sqlalchemy.exc import IntegrityError

from app.infrastructure.db_models import ClipSeries, MovieSequence, SeriesState


def clean_key(key: str) -> str:
    key = (key or "").strip().lower()
    key = re.sub(r"[^a-z0-9._ -]+", "", key)
    key = re.sub(r"\s+", "-", key).strip("-")
    return key[:128]


async def _state(db, key: str, create: bool = False) -> SeriesState | None:
    row = (await db.execute(
        select(SeriesState).where(SeriesState.series_key == key))).scalars().first()
    if row is None and create:
        row = SeriesState(series_key=key, next_override=0, locked=False)
        db.add(row)
        await db.commit()
        await db.refresh(row)
    return row


async def _max_part(db, key: str) -> int:
    return int((await db.execute(
        select(func.max(ClipSeries.part)).where(
            ClipSeries.series_key == key))).scalar() or 0)


async def next_part(db, key: str) -> int:
    key = clean_key(key)
    if not key:
        raise ValueError("series key is required")
    state = await _state(db, key)
    floor = state.next_override if state else 0
    return max(await _max_part(db, key), floor) + 1


async def reserve(db, key: str, clip_id: str = "", full_url: str = "",
                  part: int = 0) -> int:
    """Reserve a part number. Idempotent for the same clip_id."""
    key = clean_key(key)
    if not key:
        raise ValueError("series key is required")
    if clip_id:
        existing = (await db.execute(
            select(ClipSeries).where(ClipSeries.clip_id == clip_id))).scalars().first()
        if existing is not None:
            return existing.part

    manual = int(part or 0)
    for _ in range(8):
        if manual:
            number = manual
        else:
            state = await _state(db, key)
            if state is not None and state.locked:
                raise ValueError(f"series '{key}' is locked; pass an explicit part")
            number = await next_part(db, key)
        row = ClipSeries(series_key=key, part=number, clip_id=clip_id,
                         full_url=full_url or "")
        db.add(row)
        try:
            await db.commit()
            return number
        except IntegrityError:
            await db.rollback()
            if manual:
                raise ValueError(f"series '{key}' part {manual} already exists") from None
            # A concurrent reservation won the slot; recompute and retry.
    raise RuntimeError("could not reserve a series part; retry")


async def set_locked(db, key: str, locked: bool) -> SeriesState:
    key = clean_key(key)
    state = await _state(db, key, create=True)
    state.locked = bool(locked)
    await db.commit()
    await db.refresh(state)
    return state


async def reset(db, key: str, next_number: int) -> SeriesState:
    """Set the next number. Non-destructive: used numbers are skipped."""
    key = clean_key(key)
    if next_number < 1:
        raise ValueError("next must be >= 1")
    state = await _state(db, key, create=True)
    state.next_override = int(next_number) - 1
    await db.commit()
    await db.refresh(state)
    return state


async def get_state(db, key: str) -> dict:
    key = clean_key(key)
    state = await _state(db, key)
    return {
        "series_key": key,
        "next_part": await next_part(db, key) if key else 0,
        "max_part": await _max_part(db, key) if key else 0,
        "locked": bool(state.locked) if state else False,
        "next_override": int(state.next_override) if state else 0,
    }


async def list_parts(db, key: str) -> list[dict]:
    key = clean_key(key)
    rows = (await db.execute(
        select(ClipSeries).where(ClipSeries.series_key == key)
        .order_by(ClipSeries.part))).scalars().all()
    return [{"part": r.part, "clip_id": r.clip_id, "full_url": r.full_url,
             "created_at": r.created_at.isoformat() if r.created_at else ""}
            for r in rows]

async def part_for(db, clip_id: str) -> int:
    row = (await db.execute(
        select(ClipSeries).where(ClipSeries.clip_id == clip_id))).scalars().first()
    return int(row.part) if row else 0


async def set_full_url(db, clip_id: str, url: str) -> None:
    """Attach the uploaded full-video URL to a part's series row."""
    row = (await db.execute(
        select(ClipSeries).where(ClipSeries.clip_id == clip_id))).scalars().first()
    if row is not None:
        row.full_url = (url or "")[:4000]
        await db.commit()


async def release(db, clip_id: str) -> None:
    """Release a clip's part number (used when a clip is regenerated)."""
    row = (await db.execute(
        select(ClipSeries).where(ClipSeries.clip_id == clip_id))).scalars().first()
    if row is not None:
        await db.delete(row)
        await db.commit()


async def get_or_create_sequence(db, *, user_id: str, series_key: str,
                                 movie_title: str = "", source_id: str = "",
                                 full_url: str = "", duration: float = 0.0,
                                 clip_len: float = 0.0) -> MovieSequence:
    key = clean_key(series_key)
    if not key:
        raise ValueError("series_key is required for a movie sequence")
    row = (await db.execute(
        select(MovieSequence).where(
            MovieSequence.user_id == str(user_id),
            MovieSequence.series_key == key))).scalars().first()
    if row is None:
        row = MovieSequence(user_id=str(user_id), series_key=key,
                            movie_title=(movie_title or "")[:512],
                            source_id=source_id or "",
                            full_url=full_url or "",
                            duration=max(0.0, float(duration or 0)),
                            clip_len=max(0.0, float(clip_len or 0)))
        db.add(row)
    else:
        if movie_title and not row.movie_title:
            row.movie_title = movie_title[:512]
        if source_id and not row.source_id:
            row.source_id = source_id
        if full_url:
            row.full_url = full_url
        if duration:
            row.duration = max(0.0, float(duration))
        if clip_len:
            row.clip_len = max(0.0, float(clip_len))
        row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)
    return row


async def update_sequence(db, row: MovieSequence, *, next_start: float | None = None,
                          duration: float | None = None,
                          clips_done: int | None = None,
                          status: str | None = None) -> MovieSequence:
    if next_start is not None:
        row.next_start = max(0.0, float(next_start))
    if duration is not None:
        row.duration = max(0.0, float(duration))
    if clips_done is not None:
        row.clips_done = max(0, int(clips_done))
    if status is not None:
        row.status = status
    row.updated_at = datetime.utcnow()
    await db.commit()
    await db.refresh(row)
    return row


async def get_sequence(db, sequence_id: str) -> MovieSequence | None:
    return (await db.execute(
        select(MovieSequence).where(
            MovieSequence.id == sequence_id))).scalars().first()


async def latest_sequence(db, user_id: str,
                          series_key: str = "") -> MovieSequence | None:
    q = select(MovieSequence).where(MovieSequence.user_id == str(user_id))
    key = clean_key(series_key)
    if key:
        q = q.where(MovieSequence.series_key == key)
    return (await db.execute(
        q.order_by(MovieSequence.updated_at.desc()))).scalars().first()


def sequence_info(row: MovieSequence | None) -> dict:
    if row is None:
        return {}
    pct = 0.0
    if row.duration:
        pct = max(0.0, min(100.0, row.next_start * 100.0 / row.duration))
    return {
        "series_key": row.series_key,
        "movie_title": row.movie_title,
        "source_id": row.source_id,
        "full_url": row.full_url,
        "duration": round(float(row.duration or 0), 1),
        "clip_len": round(float(row.clip_len or 0), 1),
        "next_start": round(float(row.next_start or 0), 1),
        "clips_done": int(row.clips_done or 0),
        "percent": round(pct, 1),
        "status": row.status,
    }
