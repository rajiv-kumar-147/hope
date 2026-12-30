"""Clips use-case: master video -> viral clips (myidea.md §5 Module 4).

V1 synchronous, 1 clip at a time, max 5 per request (free-tier safe).
Job checkpoints per clip (clip_i_of_n) so a restart resumes, never restarts.
"""

import asyncio
import shutil
import tempfile
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.core.config import get_settings
from app.core.db import get_session_factory, run_with_db_keepalive
from app.core.storage import Storage
from app.infrastructure.clippers import ffmpeg_clipper
from app.infrastructure.clippers.factory import ClipperFactory
from app.infrastructure.db_models import Clip, Job, MasterVideo, Source
from app.infrastructure.thumbnails import ai_selector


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
                       subtitles: bool = False,
                       subtitle_lang: str = "hinglish",
                       outro_text: str = "",
                       feedback: str = "",
                       context: str = "",
                       start_at: float = 0.0,
                       end_card_lines: list[str] | None = None,
                       end_card_seconds: float = 3.0,
                       hook_text: str = "",
                       thumbnail_style: str = "",
                       ensure_approval: bool = True,
                       require_audible: bool = False,
                       user_id: str = "local") -> Job:
        count = max(1, min(10, int(count or 3)))  # up to 10 clips per request
        min_l = max(3, min(900, int(min_len or 5)))
        max_l = max(min_l, min(900, int(max_len or 15)))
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
                    source_id=src_row.id,
                    prompt_id="",
                    s3_url=src_row.video_url,
                    duration=0,
                    status="done",
                )
                db.add(mv)
                await db.commit()
                await db.refresh(mv)
            else:
                # Reels are cut from an already-cut long movie part. Reuse
                # the clip's id as the synthetic master id so the reel can be
                # listed with GET /clips?master_video_id=<long clip id>.
                clip_row = (await db.execute(
                    select(Clip).where(Clip.id == master_video_id))).scalars().first()
                if clip_row is None:
                    raise ValueError("master video or source not found")
                duration = max(1.0, float(
                    (clip_row.end or 0.0) - (clip_row.start or 0.0)))
                mv = MasterVideo(
                    id=clip_row.id, user_id=clip_row.user_id, source_id="",
                    trend_id="", prompt_id="", s3_url=clip_row.s3_url,
                    duration=int(round(duration)), status="done")
                db.add(mv)
                await db.commit()
                await db.refresh(mv)

        job = Job(user_id=user_id, type="clip_generate", status="running", progress=5,
                  payload={"master_video_id": master_video_id, "count": count,
                           "clip_len": clip_len, "ratio": ratio, "strategy": strategy,
                           "subtitles": subtitles, "subtitle_lang": subtitle_lang},
                  checkpoint="loading")
        db.add(job)
        await db.commit()
        await db.refresh(job)
        src_file = ""
        source_title = ""
        if mv.source_id:
            src_row = (await db.execute(
                select(Source).where(Source.id == mv.source_id))).scalars().first()
            if src_row is not None:
                source_title = src_row.title or ""
        try:
            src_file = await run_with_db_keepalive(
                db, ffmpeg_clipper.resolve_source_to_file(
                    mv.s3_url, self._storage.local_dir.as_posix()
                    if hasattr(self._storage.local_dir, "as_posix")
                    else str(self._storage.local_dir)))
            job.checkpoint = "windows"
            duration = ffmpeg_clipper.probe_duration(src_file, mv.duration or 10)
            wins, used = await self._factory.pick_windows(
                duration=duration, clip_len=float(clip_len), count=count,
                strategy=strategy,
                context=(f"Rejection feedback: {feedback}" if feedback
                         else context or mv.id),
                start_at=start_at, source_path=src_file)
            job.checkpoint = "cutting"
            clip_ids: list[str] = []
            subs_used = 0
            for i, w in enumerate(wins):
                job.progress = 10 + int((i / max(1, len(wins))) * 80)
                job.checkpoint = f"clip_{i + 1}_of_{len(wins)}"
                tmp_dir = tempfile.mkdtemp(prefix="hope_clip_")
                tmp_out = str(Path(tmp_dir) / f"clip_{i}.mp4")
                cut = await run_with_db_keepalive(
                    db, asyncio.to_thread(
                        ffmpeg_clipper.cut_clip, src_file, w.start,
                        w.end - w.start, tmp_out, ratio))
                # Scroll-stopper: burn the hook over the opening ~2.4s before
                # subtitles/end card, so the reel's auto-cover frame carries
                # the headline instead of a random mid-scene frame.
                hook_applied = False
                if hook_text and cut.get("real"):
                    hooked = str(Path(tmp_dir) / f"clip_{i}_hook.mp4")
                    if await run_with_db_keepalive(
                            db, asyncio.to_thread(
                                ffmpeg_clipper.add_hook_overlay,
                                tmp_out, hooked, hook_text, 2.4, ratio)):
                        tmp_out = hooked
                        hook_applied = True
                if subtitles and cut.get("real"):
                    try:
                        from app.core.config import get_settings as _cfg
                        from app.infrastructure.credentials.runtime import (
                            api_key as pool_key)
                        from app.infrastructure.subtitles import groq_whisper

                        key = pool_key("groq", _cfg().GROQ_API_KEY)
                        audio = str(Path(tmp_dir) / f"clip_{i}.mp3")
                        if key and await asyncio.to_thread(
                                ffmpeg_clipper.extract_audio, tmp_out, audio):
                            if subtitle_lang == "hinglish":
                                segs = await groq_whisper.transcribe_hinglish(audio, key)
                            else:
                                segs = await groq_whisper.transcribe(
                                    audio, key, translate=(subtitle_lang == "en"),
                                    language=subtitle_lang)
                            if segs:
                                ass = Path(tmp_dir) / f"clip_{i}.ass"
                                font = "Noto Sans Devanagari" if subtitle_lang == "hi" else "Arial"
                                ass.write_text(
                                    groq_whisper.build_ass(segs, font=font),
                                    encoding="utf-8")
                                burned = str(Path(tmp_dir) / f"clip_{i}_sub.mp4")
                                if await run_with_db_keepalive(
                                        db, asyncio.to_thread(
                                            ffmpeg_clipper.burn_ass,
                                            tmp_out, str(ass), burned,
                                            outro_text=outro_text)):
                                    tmp_out = burned
                                    subs_used += 1
                    except Exception:
                        pass  # subtitles are best-effort; never fail the clip
                end_card_applied = False
                if end_card_lines and cut.get("real"):
                    if ratio == "16:9":
                        card_w, card_h = 1280, 720
                    elif ratio == "1:1":
                        card_w, card_h = 720, 720
                    else:
                        card_w, card_h = 720, 1280
                    card_out = str(Path(tmp_dir) / f"clip_{i}_card.mp4")
                    if not await run_with_db_keepalive(
                            db, asyncio.to_thread(
                                ffmpeg_clipper.append_end_card,
                                tmp_out, card_out, end_card_lines,
                                end_card_seconds, card_w, card_h)):
                        # The whole point of this reel is the full-video CTA;
                        # never publish a version that silently lost it.
                        raise RuntimeError(
                            "could not append the WATCH FULL end card")
                    tmp_out = card_out
                    end_card_applied = True
                if require_audible and cut.get("real"):
                    # Never upload a mute clip/reel for social publishing.
                    # This checks the encoded file (including any end card)
                    # before it reaches storage.
                    from app.infrastructure.reels.ffmpeg_reel import (
                        _assert_audible)

                    await run_with_db_keepalive(
                        db, asyncio.to_thread(_assert_audible, tmp_out))
                url = await self._storage.put_file(f"{job.id}_{i}.mp4", tmp_out,
                                                   content_type="video/mp4")
                thumb_url = ""
                if cut.get("real") or ffmpeg_clipper.ffmpeg_available():
                    tmp_th_dir = tempfile.mkdtemp(prefix="hope_th_")
                    tmp_thumb = str(Path(tmp_th_dir) / f"th_{i}.jpg")
                    default_text = (thumbnail_text
                                    or f"PART {i + 1} | WATCH TILL END")
                    style = thumbnail_style or "yellow_outline"
                    got = None
                    # AI thumbnail helper: movie -> clip/reel only. One cheap
                    # vision call picks the best frame from a small contact
                    # sheet; the published file is still one clean FFmpeg frame.
                    if (cut.get("real") and ffmpeg_clipper.ffmpeg_available()
                            and get_settings().CLIP_AI_THUMBNAILS):
                        try:
                            clip_duration = await asyncio.to_thread(
                                ffmpeg_clipper.probe_duration, tmp_out,
                                max(1.0, float(w.end - w.start)))
                            thumb_context = " | ".join(x for x in (
                                source_title or context or "",
                                hook_text or "", thumbnail_text or "") if x)
                            plan = await run_with_db_keepalive(
                                db, ai_selector.choose_thumbnail(
                                    tmp_out, clip_duration,
                                    context=thumb_context or mv.id,
                                    ratio=ratio,
                                    skip_start=2.7 if hook_applied else 0.35,
                                    skip_end=(float(end_card_seconds)
                                              if end_card_applied else 0.0)))
                            if plan:
                                th_text = (thumbnail_text
                                           or plan.get("text") or default_text)
                                got = await run_with_db_keepalive(
                                    db, asyncio.to_thread(
                                        ffmpeg_clipper.grab_thumbnail,
                                        tmp_out,
                                        max(0.0, float(plan.get("time") or 0)),
                                        tmp_thumb, th_text, ratio, style))
                        except Exception:
                            got = None  # AI best-effort; local fallback below
                    if not got:
                        got = await run_with_db_keepalive(
                            db, asyncio.to_thread(
                                ffmpeg_clipper.grab_thumbnail,
                                src_file, (w.start + w.end) / 2, tmp_thumb,
                                default_text, ratio, style))
                    if got and Path(got).is_file():
                        thumb_url = await self._storage.put_file(
                            f"{job.id}_{i}.jpg", got, content_type="image/jpeg")
                    shutil.rmtree(tmp_th_dir, ignore_errors=True)
                actual_len = float(w.end - w.start)
                if cut.get("real"):
                    actual_len = await asyncio.to_thread(
                        ffmpeg_clipper.probe_duration, tmp_out, actual_len)
                shutil.rmtree(tmp_dir, ignore_errors=True)
                row = Clip(user_id=user_id, master_video_id=mv.id,
                           start=w.start, end=w.start + actual_len,
                           s3_url=url, thumb=thumb_url,
                           title=f"Clip {i + 1} — {w.label}", description="",
                           hashtags="", score=float(w.score), status="draft")
                db.add(row)
                await db.commit()
                await db.refresh(row)
                clip_ids.append(row.id)
                if ensure_approval:
                    try:
                        from app.application.usecases.workflow import ApprovalUseCase

                        await ApprovalUseCase().ensure(
                            db, row.id, position=i, state="AWAITING_APPROVAL")
                    except Exception:
                        pass  # best-effort; web/telegram can recreate it
            job.status = "done"
            job.progress = 100
            job.checkpoint = "done"
            job.result = {"clip_ids": clip_ids, "strategy": used,
                          "count": len(clip_ids), "subtitles": subs_used,
                          "duration": round(float(duration), 2),
                          "start_at": round(float(start_at or 0), 2),
                          "windows": [{"start": w.start, "end": w.end,
                                       "label": w.label, "score": w.score}
                                      for w in wins],
                          "playable": True}
            job.updated_at = datetime.utcnow()
            await db.commit()
            await db.refresh(job)
            # Free the original movie after clipping. Retention skips any
            # source still referenced by an active sequence/workflow, so
            # `/ai continue` keeps working across parts.
            try:
                from app.application.usecases.retention import RetentionUseCase

                source_id = mv.source_id or mv.id
                if source_id:
                    await RetentionUseCase(self._storage).sweep_sources(
                        db, source_ids=[source_id], limit=1)
            except Exception:
                pass
            return job
        except Exception as exc:
            job.status = "failed"
            job.checkpoint = "clip_failed"
            job.error = str(exc)[:2000]
            job.updated_at = datetime.utcnow()
            try:
                await db.commit()
                await db.refresh(job)
            except Exception:
                # The write that just failed may have taken the connection
                # with it. Persist the failure through a fresh session so
                # /status and /retry see it instead of a stuck "running" job.
                try:
                    async with get_session_factory()() as fdb:
                        row = await fdb.get(Job, job.id)
                        if row is not None:
                            row.status = "failed"
                            row.checkpoint = "clip_failed"
                            row.error = str(exc)[:2000]
                            row.updated_at = datetime.utcnow()
                            await fdb.commit()
                except Exception:
                    pass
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

    async def regenerate_thumbnail(self, db, clip: Clip) -> str:
        """Re-run the AI frame pick for an existing movie clip/reel cover."""
        tmp_dir = tempfile.mkdtemp(prefix="hope_rethumb_")
        src_file = ""
        try:
            local_dir = (self._storage.local_dir.as_posix()
                         if hasattr(self._storage.local_dir, "as_posix")
                         else str(self._storage.local_dir))
            src_file = await run_with_db_keepalive(
                db, ffmpeg_clipper.resolve_source_to_file(
                    clip.s3_url, local_dir))
            duration = await asyncio.to_thread(
                ffmpeg_clipper.probe_duration, src_file,
                max(1.0, float((clip.end or 0.0) - (clip.start or 0.0))))
            width, height = await asyncio.to_thread(
                ffmpeg_clipper.probe_size, src_file)
            ratio = ("16:9" if width > height else
                     "1:1" if width and width == height else "9:16")
            plan = await run_with_db_keepalive(
                db, ai_selector.choose_thumbnail(
                    src_file, duration, context=clip.title or "",
                    ratio=ratio,
                    skip_start=2.7 if duration > 6 else 0.35))
            at = float((plan or {}).get("time") or duration / 2)
            text = (plan or {}).get("text") or "WATCH TILL END"
            dest = str(Path(tmp_dir) / "thumb.jpg")
            got = await run_with_db_keepalive(
                db, asyncio.to_thread(
                    ffmpeg_clipper.grab_thumbnail, src_file, at, dest,
                    text, ratio, "yellow_outline"))
            if not got or not Path(got).is_file():
                raise RuntimeError("thumbnail render failed (ffmpeg missing)")
            new_thumb = await self._storage.put_file(
                f"{clip.id}_thumb.jpg", got, content_type="image/jpeg")
            old_thumb = clip.thumb or ""
            clip.thumb = new_thumb
            await db.commit()
            await db.refresh(clip)
            if (old_thumb and old_thumb != new_thumb
                    and self._storage.owns_url(old_thumb)):
                try:
                    await self._storage.delete_url(old_thumb)
                except Exception:
                    pass
            return new_thumb
        finally:
            shutil.rmtree(tmp_dir, ignore_errors=True)
            if src_file and "hope_clip_src_" in src_file:
                shutil.rmtree(str(Path(src_file).parent), ignore_errors=True)
