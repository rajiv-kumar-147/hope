"""Retention: delete big movie sources and published clip assets.

Rules (deliberately conservative):

* A source is deleted only after at least one clip exists for it and no
  active workflow, retryable failed workflow, running clip job, or
  in-progress ``MovieSequence`` still references it. This keeps
  ``/ai continue`` working across every part of a movie.
* A clip is deleted only when every ``ScheduledPost`` for it is terminal
  (``done``/``cancelled``), at least one real (non-dry-run) post succeeded,
  and no publish record is still ``uploading``/``unknown``. A queued platform
  therefore blocks deletion automatically.
* Orphan files are removed only when older than a long grace period and not
  referenced by any source, master video, clip, or thumbnail URL.

Rows are never deleted. URLs are cleared so history, series numbering and
analytics keep working while the bytes are freed.
"""

from __future__ import annotations

from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import or_, select

from app.core.storage import Storage
from app.infrastructure.db_models import (Clip, Job, MasterVideo, MoviePart,
                                          MovieSequence, PublishRecord,
                                          ScheduledPost, Source, WorkflowJob)

# FAILED is intentionally not terminal: /retry can still need the source.
_TERMINAL_WORKFLOW = ("COMPLETED", "CANCELLED")
_SAFE_POST = ("done", "cancelled")
_ACTIVE_PUBLISH = ("uploading", "unknown")
_ACTIVE_SEQUENCE = "in_progress"


def _naive_utcnow() -> datetime:
    return datetime.utcnow()


class RetentionUseCase:
    def __init__(self, storage: Storage) -> None:
        self._storage = storage

    async def sweep(self, db, *, dry_run: bool = False,
                    source_limit: int = 50, clip_limit: int = 100,
                    orphan_hours: int | None = None,
                    ignore_clip_grace: bool = False) -> dict:
        sources = await self.sweep_sources(
            db, dry_run=dry_run, limit=source_limit)
        clips = await self.sweep_clips(
            db, dry_run=dry_run, limit=clip_limit,
            ignore_grace=ignore_clip_grace)
        orphans = await self.sweep_orphans(
            db, dry_run=dry_run, older_than_hours=orphan_hours)
        return {
            "dry_run": bool(dry_run),
            "sources": sources,
            "clips": clips,
            "orphans": orphans,
            "bytes_freed": (sources["bytes"] + clips["bytes"]
                            + orphans["bytes"]),
            "usage": self._storage.usage(),
        }

    async def _source_is_safe(self, db, source: Source,
                              active_clip_jobs: set[str]) -> tuple[bool, str]:
        if source.id in active_clip_jobs:
            return False, "clip_job_running"
        sequence = (await db.execute(
            select(MovieSequence.id).where(
                MovieSequence.source_id == source.id,
                MovieSequence.status != "completed").limit(1))).first()
        if sequence is not None:
            return False, "sequence_active"
        workflow = (await db.execute(
            select(WorkflowJob.id).where(
                or_(WorkflowJob.source_id == source.id,
                    WorkflowJob.master_video_id == source.id),
                WorkflowJob.state.notin_(_TERMINAL_WORKFLOW)).limit(1))).first()
        if workflow is not None:
            return False, "workflow_active"
        has_clip = (await db.execute(
            select(Clip.id).where(Clip.master_video_id == source.id)
            .limit(1))).first()
        if has_clip is None:
            return False, "not_clipped_yet"
        if not (source.video_url or "").strip():
            return False, "already_purged"
        if not self._storage.owns_url(source.video_url):
            return False, "remote_url"
        return True, "ready"

    async def sweep_sources(self, db, *, dry_run: bool = False,
                            limit: int = 50,
                            source_ids: list[str] | None = None) -> dict:
        prefixes = self._storage.owned_prefixes()
        q = select(Source).where(or_(
            *[Source.video_url.like(p + "%") for p in prefixes]
        )).order_by(Source.created_at.asc()).limit(max(1, int(limit)))
        if source_ids:
            q = q.where(Source.id.in_(source_ids))
        rows = list((await db.execute(q)).scalars().all())
        active_jobs = list((await db.execute(
            select(Job).where(Job.status.in_(("queued", "running"))))).scalars())
        active_clip_jobs = {
            str((j.payload or {}).get("master_video_id") or "")
            for j in active_jobs if j.type == "clip_generate"}
        purged = skipped = 0
        freed = 0
        reasons: dict[str, int] = {}
        for source in rows:
            safe, reason = await self._source_is_safe(
                db, source, active_clip_jobs)
            if not safe:
                skipped += 1
                reasons[reason] = reasons.get(reason, 0) + 1
                continue
            path = self._storage.local_path(source.video_url or "")
            size = 0
            try:
                size = path.stat().st_size if path and path.is_file() else 0
            except OSError:
                size = 0
            if not dry_run:
                await self._storage.delete_url(source.video_url or "")
                metadata = dict(source.metadata_json or {})
                metadata["retention"] = {
                    "purged_at": _naive_utcnow().isoformat(timespec="seconds"),
                    "previous_url": source.video_url,
                    "bytes": size,
                }
                source.metadata_json = metadata
                source.video_url = ""
            purged += 1
            freed += size
        if not dry_run and purged:
            await db.commit()
        return {"scanned": len(rows), "purged": purged, "skipped": skipped,
                "bytes": freed, "reasons": reasons}

    async def _clip_is_safe(self, db, clip: Clip,
                            grace_cutoff: datetime) -> tuple[bool, str]:
        if not (clip.s3_url or "").strip() and not (clip.thumb or "").strip():
            return False, "already_purged"
        for url in (clip.s3_url, clip.thumb):
            if url and not self._storage.owns_url(url):
                return False, "remote_url"
        if clip.created_at and clip.created_at > grace_cutoff:
            return False, "grace_period"
        # A long movie part must stay while its reel is being cut or is
        # still under review: the user may tap Regenerate, which cuts a new
        # reel from this file. Once the reel is published/rejected it can go.
        part = (await db.execute(
            select(MoviePart.id).where(
                MoviePart.long_clip_id == clip.id,
                MoviePart.reel_status.in_(
                    ("pending", "generating", "awaiting_approval",
                     "approved", "rejected")),
                # Keep regeneration possible for a day, then free the bytes.
                MoviePart.updated_at >= datetime.utcnow() - timedelta(hours=24)
            ).limit(1))).first()
        if part is not None:
            return False, "reel_pending"
        posts = list((await db.execute(
            select(ScheduledPost).where(
                ScheduledPost.clip_id == clip.id))).scalars().all())
        if not posts:
            return False, "no_scheduled_posts"
        unsafe = [p for p in posts if p.status not in _SAFE_POST]
        if unsafe:
            return False, "posts_pending"
        if not any(p.status == "done" and not p.dry_run for p in posts):
            return False, "no_real_success"
        active = (await db.execute(
            select(PublishRecord.id).where(
                PublishRecord.clip_id == clip.id,
                PublishRecord.status.in_(_ACTIVE_PUBLISH)).limit(1))).first()
        if active is not None:
            return False, "publish_in_flight"
        return True, "ready"

    async def sweep_clips(self, db, *, dry_run: bool = False, limit: int = 100,
                          grace_hours: int = 6,
                          ignore_grace: bool = False,
                          clip_ids: list[str] | None = None) -> dict:
        q = select(Clip).order_by(Clip.created_at.asc()).limit(
            max(1, int(limit)))
        if clip_ids:
            q = q.where(Clip.id.in_(clip_ids))
        else:
            q = q.where(or_(Clip.s3_url != "", Clip.thumb != ""))
        rows = list((await db.execute(q)).scalars().all())
        cutoff = (_naive_utcnow()
                  - timedelta(hours=0 if ignore_grace else max(0, grace_hours)))
        purged = skipped = 0
        freed = 0
        reasons: dict[str, int] = {}
        for clip in rows:
            safe, reason = await self._clip_is_safe(db, clip, cutoff)
            if not safe:
                skipped += 1
                reasons[reason] = reasons.get(reason, 0) + 1
                continue
            size = 0
            for url in (clip.s3_url, clip.thumb):
                if not url:
                    continue
                path = self._storage.local_path(url)
                try:
                    size += path.stat().st_size if path and path.is_file() else 0
                except OSError:
                    pass
            if not dry_run:
                await self._storage.delete_url(clip.s3_url or "")
                await self._storage.delete_url(clip.thumb or "")
                clip.s3_url = ""
                clip.thumb = ""
            purged += 1
            freed += size
        if not dry_run and purged:
            await db.commit()
        return {"scanned": len(rows), "purged": purged, "skipped": skipped,
                "bytes": freed, "reasons": reasons}

    async def _referenced_urls(self, db) -> set[str]:
        refs: set[str] = set()
        for col in (Source.video_url, Source.thumbnail,
                    MasterVideo.s3_url, Clip.s3_url, Clip.thumb,
                    MoviePart.long_url, MoviePart.reel_url):
            values = (await db.execute(
                select(col).where(col.is_not(None), col != ""))).scalars()
            refs.update(str(v) for v in values if v)
        return refs

    async def sweep_orphans(self, db, *, dry_run: bool = False,
                            older_than_hours: int | None = 48) -> dict:
        if older_than_hours is None:
            older_than_hours = 48
        root = Path(self._storage.local_dir)
        if not root.is_dir():
            return {"scanned": 0, "purged": 0, "bytes": 0,
                    "reasons": {"missing_dir": 1}}
        refs = await self._referenced_urls(db)
        cutoff = (_naive_utcnow()
                  - timedelta(hours=max(1, int(older_than_hours)))).timestamp()
        purged = freed = scanned = 0
        for path in root.rglob("*"):
            try:
                if not path.is_file():
                    continue
                relative = path.relative_to(root)
                if relative.parts and relative.parts[0] == ".state":
                    continue
                if ".." in relative.parts:
                    continue
                scanned += 1
                url = "/media/" + relative.as_posix()
                if url in refs:
                    continue
                if path.stat().st_mtime > cutoff:
                    continue
                size = path.stat().st_size
                if not dry_run:
                    await self._storage.delete_url(url)
                purged += 1
                freed += size
            except OSError:
                continue
        return {"scanned": scanned, "purged": purged, "bytes": freed,
                "reasons": {"older_than_hours": older_than_hours}}
