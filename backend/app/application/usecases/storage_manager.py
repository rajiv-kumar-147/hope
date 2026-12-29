"""Storage manager: inventory, guarded deletion and orphan cleanup.

The dashboard shows one row per physical file (not per DB pointer) so a
faceless reel referenced by both a MasterVideo and a Clip is counted once.
Deletion always checks active work first; ``force=True`` is an explicit
operator override. Database rows are kept and their URLs cleared, matching
the retention policy (history/series/analytics stay intact).
"""

from __future__ import annotations

from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import unquote

from sqlalchemy import or_, select, update

from app.application.usecases.retention import RetentionUseCase
from app.core.config import get_settings
from app.core.storage import Storage
from app.infrastructure.db_models import (Clip, Job, MasterVideo, MoviePart,
                                          MovieSequence, PublishRecord,
                                          ScheduledPost, Source, WorkflowJob)

_ACTIVE_JOB = ("queued", "running")
_ACTIVE_POST = ("queued", "processing", "uploading")
_ACTIVE_PUBLISH = ("uploading", "unknown")
_TERMINAL_WORKFLOW = ("COMPLETED", "CANCELLED")
_ACTIVE_LONG = ("pending", "generating", "uploading")

CATEGORIES = (
    ("movies", "Movies & source videos"),
    ("clips", "Clips & reels"),
    ("videos", "Generated videos"),
    ("thumbnails", "Thumbnails"),
    ("orphans", "Unused files"),
)
_CATEGORY_KEYS = {key for key, _ in CATEGORIES}


def _iso(value: datetime | None) -> str:
    return value.isoformat() if value else ""


def _filename(url: str) -> str:
    raw = str(url or "").split("?", 1)[0].rstrip("/")
    name = raw.rsplit("/", 1)[-1] if "/" in raw else raw
    return unquote(name) or "file"


def _dedupe_refs(refs: list[dict]) -> list[dict]:
    out: list[dict] = []
    seen: set[tuple] = set()
    for ref in refs:
        key = (ref.get("kind"), ref.get("id"), ref.get("role"))
        if key in seen:
            continue
        seen.add(key)
        out.append(ref)
    return out


class StorageUseCase:
    def __init__(self, storage: Storage) -> None:
        self._storage = storage

    def _local_files(self) -> dict[str, dict]:
        files: dict[str, dict] = {}
        root = Path(self._storage.local_dir)
        if not root.is_dir():
            return files
        try:
            paths = list(root.rglob("*"))
        except OSError:
            return files
        for path in paths:
            try:
                if not path.is_file():
                    continue
                relative = path.relative_to(root)
                if relative.parts and relative.parts[0] == ".state":
                    continue
                if ".." in relative.parts:
                    continue
                stat = path.stat()
                files["/media/" + relative.as_posix()] = {
                    "size": int(stat.st_size),
                    "modified": datetime.fromtimestamp(
                        stat.st_mtime, timezone.utc).replace(tzinfo=None),
                }
            except OSError:
                continue
        return files

    async def _refs(self, db) -> dict[str, list[dict]]:
        refs: dict[str, list[dict]] = {}

        def add(url: str, ref: dict) -> None:
            url = str(url or "").strip()
            if url and self._storage.owns_url(url):
                refs.setdefault(url, []).append(ref)

        sources = (await db.execute(select(Source))).scalars().all()
        for row in sources:
            base = {"kind": "source", "id": row.id, "title": row.title or "",
                    "type": row.type or "source", "status": row.type or "source",
                    "created_at": _iso(row.created_at)}
            add(row.video_url, {**base, "role": "video"})
            add(row.thumbnail, {**base, "role": "thumbnail"})

        masters = (await db.execute(select(MasterVideo))).scalars().all()
        for row in masters:
            add(row.s3_url, {
                "kind": "master", "id": row.id,
                "title": f"Generated video {row.id[:8]}",
                "type": "video", "status": row.status or "done",
                "created_at": _iso(row.created_at), "role": "video"})

        clips = (await db.execute(select(Clip))).scalars().all()
        for row in clips:
            base = {"kind": "clip", "id": row.id,
                    "title": row.title or f"Clip {row.id[:8]}",
                    "type": "clip", "status": row.status or "draft",
                    "created_at": _iso(row.created_at)}
            add(row.s3_url, {**base, "role": "video"})
            add(row.thumb, {**base, "role": "thumbnail"})

        parts = (await db.execute(select(MoviePart))).scalars().all()
        for row in parts:
            label = row.part or row.id[:8]
            base = {"kind": "movie_part", "id": row.id,
                    "title": f"Movie part {label}", "type": "movie",
                    "status": row.long_status or "pending",
                    "created_at": _iso(row.created_at)}
            add(row.long_url, {**base, "id": row.long_clip_id or row.id,
                               "title": f"Movie part {label} - full video",
                               "role": "video"})
            add(row.reel_url, {**base, "id": row.reel_clip_id or row.id,
                               "title": f"Movie part {label} - reel",
                               "status": row.reel_status or "pending",
                               "role": "video"})
        return refs

    async def _guard_maps(self, db) -> dict[str, set[str]]:
        active_jobs = (await db.execute(select(Job).where(
            Job.status.in_(_ACTIVE_JOB)))).scalars().all()
        clip_job_refs: set[str] = set()
        for job in active_jobs:
            if job.type != "clip_generate":
                continue
            payload = job.payload or {}
            for key in ("master_video_id", "source_id"):
                value = str(payload.get(key) or "")
                if value:
                    clip_job_refs.add(value)
        sequence_sources = set((await db.execute(
            select(MovieSequence.source_id).where(
                MovieSequence.status != "completed"))).scalars().all())
        workflow_rows = (await db.execute(select(WorkflowJob).where(
            WorkflowJob.state.notin_(_TERMINAL_WORKFLOW)))).scalars().all()
        workflow_sources = {r.source_id for r in workflow_rows if r.source_id}
        workflow_masters = {r.master_video_id for r in workflow_rows
                            if r.master_video_id}
        pending_posts = set((await db.execute(
            select(ScheduledPost.clip_id).where(
                ScheduledPost.status.in_(_ACTIVE_POST)))).scalars().all())
        active_publish = set((await db.execute(
            select(PublishRecord.clip_id).where(
                PublishRecord.status.in_(_ACTIVE_PUBLISH)))).scalars().all())
        parts = (await db.execute(select(MoviePart))).scalars().all()
        active_part_clips: set[str] = set()
        for part in parts:
            if part.long_clip_id and (
                    part.long_status in _ACTIVE_LONG
                    or part.reel_status in (
                        "pending", "generating", "uploading",
                        "awaiting_approval", "approved", "rejected")):
                active_part_clips.add(part.long_clip_id)
            if part.reel_clip_id and (
                    part.reel_status in _ACTIVE_LONG
                    or part.reel_status == "awaiting_approval"):
                active_part_clips.add(part.reel_clip_id)
        return {
            "clip_job_refs": clip_job_refs,
            "sequence_sources": sequence_sources,
            "workflow_sources": workflow_sources,
            "workflow_masters": workflow_masters,
            "pending_posts": pending_posts,
            "active_publish": active_publish,
            "active_part_clips": active_part_clips,
        }

    @staticmethod
    def _category(refs: list[dict]) -> str:
        for ref in refs:
            if ref["kind"] == "clip" and ref["role"] == "video":
                return "clips"
        for ref in refs:
            if ref["kind"] == "movie_part" and ref["role"] == "video":
                return "clips"
        for ref in refs:
            if ref["kind"] == "source" and ref["role"] == "video":
                return "movies"
        for ref in refs:
            if ref["kind"] == "master" and ref["role"] == "video":
                return "videos"
        for ref in refs:
            if ref["role"] == "thumbnail":
                return "thumbnails"
        return "movies" if refs else "orphans"

    @staticmethod
    def _guard(category: str, refs: list[dict], maps: dict[str, set[str]]) -> tuple[bool, str]:
        ids_by_kind: dict[tuple[str, str], set[str]] = {}
        for ref in refs:
            ids_by_kind.setdefault((ref["kind"], ref["role"]), set()).add(ref["id"])

        def ids(kind: str, role: str | None = None) -> set[str]:
            if role is not None:
                return ids_by_kind.get((kind, role), set())
            out: set[str] = set()
            for (k, _r), values in ids_by_kind.items():
                if k == kind:
                    out.update(values)
            return out

        if category in ("clips", "thumbnails"):
            clip_ids = ids("clip")
            part_ids = ids("movie_part")
            if clip_ids & maps["pending_posts"]:
                return False, "clip has a queued or uploading post; cancel it first"
            if clip_ids & maps["active_publish"]:
                return False, "publishing is in progress for this clip"
            if (clip_ids | part_ids) & maps["active_part_clips"]:
                return False, "movie part is still being generated"
        if category in ("movies", "thumbnails"):
            source_ids = ids("source")
            if source_ids & maps["clip_job_refs"]:
                return False, "a clip job is currently reading this source"
            if source_ids & maps["sequence_sources"]:
                return False, "an in-progress movie sequence uses this source"
            if source_ids & maps["workflow_sources"]:
                return False, "an active workflow uses this source"
        if category in ("videos", "thumbnails"):
            master_ids = ids("master")
            if master_ids & maps["clip_job_refs"]:
                return False, "a clip job is currently reading this video"
            if master_ids & maps["workflow_masters"]:
                return False, "an active workflow uses this video"
        return True, ""

    def _asset_out(self, url: str, category: str, refs: list[dict],
                   meta: dict | None, maps: dict[str, set[str]]) -> dict:
        refs = _dedupe_refs(refs)
        deletable, blocked = self._guard(category, refs, maps)
        primary = next((r for r in refs if r["role"] == "video"), None) or (
            refs[0] if refs else None)
        if primary and primary.get("title"):
            title = str(primary["title"])
        else:
            title = _filename(url)
        created = (meta or {}).get("modified")
        if created is None:
            dates = [r.get("created_at") for r in refs if r.get("created_at")]
            if dates:
                try:
                    created = datetime.fromisoformat(max(dates))
                except ValueError:
                    created = None
        category_label = dict(CATEGORIES).get(category, category)
        return {
            "url": url,
            "name": _filename(url),
            "title": title[:300],
            "category": category,
            "category_label": category_label,
            "kind": "unused" if category == "orphans" else (
                primary["kind"] if primary else category),
            "size_bytes": int((meta or {}).get("size") or 0),
            "modified_at": _iso(created),
            "deletable": bool(deletable),
            "blocked_reason": blocked,
            "refs": refs,
            "is_orphan": category == "orphans",
            "previewable": url.startswith("/media/")
            or url.startswith(("http://", "https://")),
        }

    async def _build(self, db) -> tuple[dict, dict]:
        refs_map = await self._refs(db)
        local_map = self._local_files()
        maps = await self._guard_maps(db)
        urls = set(local_map) | {
            u for u in refs_map if self._storage.owns_url(u)}
        assets: list[dict] = []
        for url in urls:
            refs = refs_map.get(url, [])
            category = self._category(refs)
            meta = local_map.get(url)
            if meta is None and self._storage.backend == "r2":
                meta = {"size": await self._storage.size_of(url)}
            assets.append(self._asset_out(url, category, refs, meta, maps))
        return {"assets": assets, "refs": refs_map, "local": local_map}, maps

    def _summary(self, assets: list[dict]) -> dict:
        usage = self._storage.usage()
        totals = {key: {"key": key, "label": label, "bytes": 0, "files": 0}
                  for key, label in CATEGORIES}
        for asset in assets:
            row = totals.setdefault(asset["category"], {
                "key": asset["category"], "label": asset["category"],
                "bytes": 0, "files": 0})
            row["bytes"] += asset["size_bytes"]
            row["files"] += 1
        referenced = sum(a["size_bytes"] for a in assets
                         if a["category"] != "orphans")
        orphan = sum(a["size_bytes"] for a in assets
                     if a["category"] == "orphans")
        categories = [totals[key] for key, _ in CATEGORIES] + [
            row for key, row in totals.items() if key not in _CATEGORY_KEYS]
        managed = sum(a["size_bytes"] for a in assets)
        total_bytes = int(usage.get("bytes") or 0)
        total_files = int(usage.get("files") or 0)
        if self._storage.backend == "r2":
            total_bytes = max(total_bytes, managed)
            total_files = max(total_files, len(assets))
        return {
            "total_bytes": total_bytes,
            "total_files": total_files,
            "managed_bytes": managed,
            "referenced_bytes": referenced,
            "orphan_bytes": orphan,
            "categories": categories,
            "backend": usage.get("backend", "local"),
            "local_dir": usage.get("local_dir", str(self._storage.local_dir)),
            "disk": usage.get("disk") or {},
        }

    async def overview(self, db, *, kind: str = "", q: str = "",
                       sort: str = "size", limit: int = 200,
                       offset: int = 0) -> dict:
        built, _ = await self._build(db)
        assets = built["assets"]
        summary = self._summary(assets)
        if kind and kind in _CATEGORY_KEYS:
            assets = [a for a in assets if a["category"] == kind]
        query = (q or "").strip().lower()
        if query:
            def matches(asset: dict) -> bool:
                haystack = " ".join([
                    asset["title"], asset["name"], asset["url"],
                    asset["category_label"], asset["kind"],
                    " ".join(str(r.get("title") or "")
                             for r in asset["refs"]),
                ]).lower()
                return query in haystack
            assets = [a for a in assets if matches(a)]
        if sort == "date":
            assets.sort(key=lambda a: (a["modified_at"] or "",
                                       a["size_bytes"]), reverse=True)
        elif sort == "name":
            assets.sort(key=lambda a: a["name"].lower())
        elif sort == "oldest":
            assets.sort(key=lambda a: (a["modified_at"] or "",
                                       a["size_bytes"]))
        else:
            assets.sort(key=lambda a: (a["size_bytes"], a["name"].lower()),
                        reverse=True)
        total_matching = len(assets)
        start = max(0, int(offset or 0))
        stop = start + max(1, min(500, int(limit or 200)))
        settings = get_settings()
        return {
            "summary": summary,
            "assets": assets[start:stop],
            "total_assets": len(built["assets"]),
            "total_matching": total_matching,
            "offset": start,
            "limit": stop - start,
            "retention": {
                "enabled": bool(settings.RETENTION_ENABLED),
                "clip_grace_hours": int(settings.RETENTION_CLIP_GRACE_HOURS),
                "orphan_hours": int(settings.RETENTION_ORPHAN_HOURS),
            },
        }

    async def _delete_single(self, db, url: str) -> tuple[bool, int, int]:
        """Delete one owned file and clear every DB pointer to it."""
        size = 0
        local = self._local_files().get(url)
        if local:
            size = int(local["size"])
        elif self._storage.backend == "r2":
            size = await self._storage.size_of(url)
        path = self._storage.local_path(url)
        local_exists = bool(path and path.is_file())
        remote_owned = path is None and self._storage.owns_url(url)
        storage_deleted = await self._storage.delete_url(url)
        if (local_exists or remote_owned) and not storage_deleted:
            # The object is still there; never clear pointers while bytes
            # remain, otherwise the file would be orphaned invisibly.
            return False, 0, 0
        cleared = 0
        for model, column in (
                (Source, Source.video_url), (Source, Source.thumbnail),
                (MasterVideo, MasterVideo.s3_url),
                (Clip, Clip.s3_url), (Clip, Clip.thumb),
                (MoviePart, MoviePart.long_url),
                (MoviePart, MoviePart.reel_url)):
            res = await db.execute(update(model).where(column == url).values(
                {column.key: ""}))
            cleared += int(res.rowcount or 0)
        return storage_deleted, size, cleared

    async def delete_file(self, db, url: str, *, force: bool = False) -> dict:
        url = str(url or "").strip()
        if not url:
            raise ValueError("file URL is required")
        if not self._storage.owns_url(url):
            raise ValueError("file is not stored by Hope storage")
        built, maps = await self._build(db)
        asset = next((a for a in built["assets"] if a["url"] == url), None)
        if asset is None:
            return {"deleted": False, "skipped": True, "bytes_freed": 0,
                    "urls": [], "cleared_refs": 0, "reason": "already removed"}
        if not asset["deletable"] and not force:
            raise ValueError(f"file is in use: {asset['blocked_reason']}")
        to_delete = [url]
        # Deleting a clip/source video also removes its owned thumbnail so
        # no stray thumbnail is left behind.
        if asset["category"] == "clips":
            clip_ids = {r["id"] for r in asset["refs"] if r["kind"] == "clip"}
            if clip_ids:
                clips = (await db.execute(select(Clip).where(
                    Clip.id.in_(clip_ids)))).scalars().all()
                for clip in clips:
                    if clip.thumb and self._storage.owns_url(clip.thumb):
                        to_delete.append(clip.thumb)
        elif asset["category"] == "movies":
            source_ids = {r["id"] for r in asset["refs"]
                          if r["kind"] == "source"}
            if source_ids:
                sources = (await db.execute(select(Source).where(
                    Source.id.in_(source_ids)))).scalars().all()
                for source in sources:
                    if source.thumbnail and self._storage.owns_url(
                            source.thumbnail):
                        to_delete.append(source.thumbnail)
        deleted_urls: list[str] = []
        freed = 0
        cleared = 0
        for index, item in enumerate(dict.fromkeys(to_delete)):
            did, size, count = await self._delete_single(db, item)
            if not did and not count:
                if index == 0:
                    await db.rollback()
                    return {"deleted": False, "skipped": False,
                            "bytes_freed": 0, "urls": [],
                            "cleared_refs": 0,
                            "reason": "could not remove file from storage"}
                continue
            deleted_urls.append(item)
            freed += size
            cleared += count
        await db.commit()
        return {"deleted": bool(deleted_urls), "skipped": False,
                "bytes_freed": freed, "urls": deleted_urls,
                "cleared_refs": cleared, "reason": ""}

    async def delete_files(self, db, urls: list[str], *,
                           force: bool = False) -> dict:
        results: list[dict] = []
        freed = 0
        deleted = 0
        errors: list[dict] = []
        for url in list(dict.fromkeys(str(u or "").strip() for u in urls))[:200]:
            if not url:
                continue
            try:
                out = await self.delete_file(db, url, force=force)
                results.append({"url": url, **out})
                if out.get("deleted"):
                    deleted += 1
                    freed += int(out.get("bytes_freed") or 0)
                elif out.get("reason") and not out.get("skipped"):
                    reason = str(out["reason"])[:220]
                    errors.append({"url": url, "error": reason})
                    results[-1]["error"] = reason
            except Exception as exc:
                await db.rollback()
                reason = str(exc)[:220]
                errors.append({"url": url, "error": reason})
                results.append({"url": url, "deleted": False,
                                "skipped": False, "error": reason})
        return {"deleted": deleted, "bytes_freed": freed,
                "errors": errors, "results": results,
                "summary": self._summary((await self._build(db))[0]["assets"])}

    async def cleanup_orphans(self, db, *, older_than_hours: int | None = None,
                              dry_run: bool = False) -> dict:
        settings = get_settings()
        hours = int(older_than_hours if older_than_hours is not None
                    else settings.RETENTION_ORPHAN_HOURS)
        out = await RetentionUseCase(self._storage).sweep_orphans(
            db, dry_run=dry_run, older_than_hours=hours)
        out["usage"] = self._storage.usage()
        return out

    async def retention_sweep(self, db, *, dry_run: bool = True) -> dict:
        settings = get_settings()
        out = await RetentionUseCase(self._storage).sweep(
            db, dry_run=dry_run,
            orphan_hours=int(settings.RETENTION_ORPHAN_HOURS),
            clip_limit=100, source_limit=50)
        out["summary"] = self._summary((await self._build(db))[0]["assets"])
        return out

    async def file_size(self, url: str) -> int:
        return await self._storage.size_of(url)
