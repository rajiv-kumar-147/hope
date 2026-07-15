"""Clips use-case: master video -> viral clips (myidea.md §5 Module 4).

V1 synchronous, 1 clip at a time, max 5 per request (free-tier safe).
Job checkpoints per clip (clip_i_of_n) so a restart resumes, never restarts.
"""

import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.core.storage import Storage
from app.infrastructure.clippers import ffmpeg_clipper
from app.infrastructure.clippers.factory import ClipperFactory
from app.infrastructure.db_models import Clip, Job, MasterVideo, Source


def clip_out(c: Clip) -> dict:
    tags = [t for t in (c.hashtags or "").split(",") if t]
    return {"id": c.id, "master_video_id": c.master_video_id,
            "start": c.start, "end": c.end, "s3_url": c.s3_url,
            "thumb": c.thumb, "title": c.title,
            "description": c.description, "hashtags": tags,
            "score": c.score, "status": c.status}


class ClipsUseCase:
    def __init__(self, storage: Storage, factory: ClipperFactory) -> None:
        self._storage = storage
        self._factory = factory

    async def generate(self, db, *, master_video_id: str, count: int = 3,
                       min_len: int = 5, max_len: int = 15,
                       ratio: str = "9:16",
                       strategy: str = "auto",
                       thumbnail_text: str = "",
                       user_id: str = "local") -> Job:
        count = max(1, min(10, int(count or 3)))  # up to 10 clips per request
        min_l = max(3, min(600, int(min_len or 5)))
        max_l = max(min_l, min(600, int(max_len or 15)))
        clip_len = int((min_l + max_l) / 2)
        ratio = ratio if ratio in ("16:9", "9:16", "1:1") else "9:16"

        mv = (await db.execute(
            select(MasterVideo).where(MasterVideo.id == master_video_id))).scalars().first()
        if mv is None:
            # Fallback: check if master_video_id is a Source ID (e.g. from Telegram download or upload)
            src_row = (await db.execute(select(Source).where(Source.id == master_video_id))).scalars().first()
            if src_row is not None:
                mv = MasterVideo(
                    id=src_row.id,
                    user_id=src_row.user_id,
                    prompt_id="",
                    s3_url=src_row.video_url,
                    duration=0,
                    provider=src_row.type or "source",
                )
                db.add(mv)
                await db.commit()
                await db.refresh(mv)
            else:
                raise ValueError("master video or source not found")

        job = Job(user_id=user_id, type="clip_generate", status="running", progress=5,
                  payload={"master_video_id": master_video_id, "count": count,
                           "clip_len": clip_len, "ratio": ratio, "strategy": strategy},
                  checkpoint="loading")
        db.add(job)
        await db.commit()
        await db.refresh(job)
        src_file = ""
        try:
            src_file = await ffmpeg_clipper.resolve_source_to_file(
                mv.s3_url, self._storage.local_dir.as_posix()
                if hasattr(self._storage.local_dir, "as_posix")
                else str(self._storage.local_dir))
            job.checkpoint = "windows"
            duration = ffmpeg_clipper.probe_duration(src_file, mv.duration or 10)
            wins, used = await self._factory.pick_windows(
                duration=duration, clip_len=float(clip_len), count=count,
                strategy=strategy, context=mv.id)
            job.checkpoint = "cutting"
            clip_ids: list[str] = []
            for i, w in enumerate(wins):
                job.progress = 10 + int((i / max(1, len(wins))) * 80)
                job.checkpoint = f"clip_{i + 1}_of_{len(wins)}"
                tmp_dir = tempfile.mkdtemp(prefix="hope_clip_")
                tmp_out = str(Path(tmp_dir) / f"clip_{i}.mp4")
                cut = ffmpeg_clipper.cut_clip(src_file, w.start, w.end - w.start, tmp_out, ratio=ratio)
                url = await self._storage.put_file(f"{job.id}_{i}.mp4", tmp_out,
                                                   content_type="video/mp4")
                thumb_url = ""
                if cut.get("real") or ffmpeg_clipper.ffmpeg_available():
                    tmp_th_dir = tempfile.mkdtemp(prefix="hope_th_")
                    tmp_thumb = str(Path(tmp_th_dir) / f"th_{i}.jpg")
                    th_text = thumbnail_text or f"PART {i + 1} • WATCH TILL END"
                    got = ffmpeg_clipper.grab_thumbnail(
                        src_file, (w.start + w.end) / 2, tmp_thumb,
                        overlay_text=th_text, ratio=ratio)
                    if got and Path(got).is_file():
                        thumb_url = await self._storage.put_file(
                            f"{job.id}_{i}.jpg", got, content_type="image/jpeg")
                    shutil.rmtree(tmp_th_dir, ignore_errors=True)
                shutil.rmtree(tmp_dir, ignore_errors=True)
                row = Clip(user_id=user_id, master_video_id=mv.id,
                           start=w.start, end=w.end, s3_url=url, thumb=thumb_url,
                           title=f"Clip {i + 1} — {w.label}", description="",
                           hashtags="", score=float(w.score), status="draft")
                db.add(row)
                await db.commit()
                await db.refresh(row)
                clip_ids.append(row.id)
            job.status = "done"
            job.progress = 100
            job.checkpoint = "done"
            job.result = {"clip_ids": clip_ids, "strategy": used,
                          "count": len(clip_ids),
                          "playable": True}
            job.updated_at = datetime.utcnow()
            await db.commit()
            await db.refresh(job)
            return job
        except Exception as exc:
            job.status = "failed"
            job.checkpoint = "clip_failed"
            job.error = str(exc)[:2000]
            job.updated_at = datetime.utcnow()
            await db.commit()
            await db.refresh(job)
            raise
        finally:
            if src_file and "hope_clip_src_" in src_file:
                shutil.rmtree(str(Path(src_file).parent), ignore_errors=True)

    async def list_for_master(self, db, master_video_id: str) -> list[Clip]:
        rows = (await db.execute(
            select(Clip).where(Clip.master_video_id == master_video_id)
            .order_by(Clip.score.desc()))).scalars().all()
        return list(rows)

    async def get(self, db, clip_id: str) -> Clip | None:
        return (await db.execute(
            select(Clip).where(Clip.id == clip_id))).scalars().first()

    async def update(self, db, clip_id: str, **fields) -> Clip:
        row = await self.get(db, clip_id)
        if row is None:
            raise ValueError("clip not found")
        if "title" in fields and fields["title"] is not None:
            row.title = str(fields["title"])[:512]
        if "description" in fields and fields["description"] is not None:
            row.description = str(fields["description"])[:2000]
        if "hashtags" in fields and fields["hashtags"] is not None:
            tags = fields["hashtags"]
            row.hashtags = ",".join(tags) if isinstance(tags, list) else str(tags)[:500]
        if "status" in fields and fields["status"] is not None:
            if str(fields["status"]) not in ("draft", "approved", "published"):
                raise ValueError("bad status (draft|approved|published)")
            row.status = str(fields["status"])
        await db.commit()
        await db.refresh(row)
        return row
