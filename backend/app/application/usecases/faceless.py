"""Faceless AI reel pipeline.

trend/seed -> script -> images -> voice -> original music -> ffmpeg reel
-> MasterVideo + Clip -> ClipApproval (AWAITING_APPROVAL)

The job runs in the background so the HTTP request returns immediately. The
final clip enters the same approval + publish flow as movie clips.
"""

import asyncio
import re
import shutil
import tempfile
import uuid
from datetime import datetime
from pathlib import Path

from sqlalchemy import select

from app.application.usecases import series as series_uc
from app.application.usecases.analytics import AnalyticsUseCase
from app.application.usecases.publish import PublishUseCase
from app.application.usecases.reel_angles import pick_angle, resolve_pillar
from app.application.usecases.reel_ideas import ReelIdeaUseCase
from app.application.usecases.workflow import ApprovalUseCase, WorkflowUseCase
from app.core.config import get_settings
from app.core.db import get_session_factory, run_with_db_keepalive
from app.core.storage import build_storage
from app.core.urls import watch_full_lines
from app.infrastructure.ai.image_gen import generate_images
from app.infrastructure.ai.music_gen import generate_music
from app.infrastructure.ai.script_writer import write_script
from app.infrastructure.ai.tts import synthesize
from app.infrastructure.credentials.runtime import (
    refresh_credentials_for_generation)
from app.infrastructure.db_models import Clip, MasterVideo, WorkflowJob
from app.infrastructure.reels.ffmpeg_reel import assemble_reel
from app.infrastructure.telegram.control_bot import ControlBot
from app.infrastructure.trends.google_trends import daily_trends

_LANG = {"en": "English", "english": "English",
         "hi": "Hindi", "hindi": "Hindi",
         "hinglish": "Hinglish"}

_SPEED_KEYWORD = re.compile(
    r"(?:increase|decrease|set|make|keep|change|use)?\s*"
    r"(?:the\s+)?(?:playback\s+)?speed\s*"
    r"(?:to|at|of|x|=|:)?\s*([0-9]+(?:\.[0-9]+)?)", re.I)
_SPEED_X = re.compile(r"\b([0-9]+(?:\.[0-9]+)?)\s*x\b", re.I)


def parse_speed(feedback: str, default: float = 1.0) -> float:
    text = feedback or ""
    match = _SPEED_KEYWORD.search(text) or _SPEED_X.search(text)
    value = default
    if match:
        try:
            value = float(match.group(1))
        except (TypeError, ValueError):
            value = default
    return max(0.75, min(1.5, float(value or default or 1.0)))


def strip_speed(text: str) -> str:
    text = _SPEED_KEYWORD.sub("", text or "")
    text = _SPEED_X.sub("", text)
    return re.sub(r"\s{2,}", " ", text).strip(" ,.;")


def _trend_seeds(seeds: list[str], pillar: str, topic: str,
                 limit: int = 5) -> list[str]:
    """Keep only trends related to this pillar/topic."""
    if not seeds:
        return []
    from app.application.usecases.reel_angles import PILLARS

    words = {w for w in re.findall(r"[a-zA-Z\u0900-\u097f]{3,}", topic or "")
             if w}
    aliases = set((PILLARS.get(pillar) or {}).get("aliases") or [])
    words.update(aliases)
    out = []
    for seed in seeds:
        low = str(seed or "").lower()
        if any(word.lower() in low for word in words):
            out.append(str(seed)[:180])
        if len(out) >= limit:
            break
    return out


class FacelessReelUseCase:
    def __init__(self, storage=None, settings=None, *, script_fn=None,
                 images_fn=None, tts_fn=None, music_fn=None, assemble_fn=None):
        self._storage = storage or build_storage()
        self._settings = settings or get_settings()
        self._script = script_fn or write_script
        self._images = images_fn or generate_images
        self._tts = tts_fn or synthesize
        self._music = music_fn or generate_music
        self._assemble = assemble_fn or assemble_reel
        self._workflow = WorkflowUseCase()
        self._approval = ApprovalUseCase()

    async def create(self, db, *, topic: str = "", niche: str = "",
                     language: str = "hi", scenes: int = 0, seconds: int = 0,
                     platform: str = "facebook", series: str = "",
                     full_url: str = "", user_id: str = "local",
                     seeds: list[str] | None = None, auto_trend: bool = True,
                     region: str = "IN", chat_id: str = "",
                     auto_publish: bool = False,
                     outro_text: str = "", feedback: str = "",
                     angle: dict | None = None,
                     use_trends: bool = False) -> WorkflowJob:
        s = self._settings
        if not s.FACELESS_ENABLED:
            raise ValueError("faceless reels are disabled")
        niche = (niche or s.FACELESS_DEFAULT_NICHE)[:120]
        topic = (topic or "").strip()[:300]
        scenes = max(3, min(10, int(scenes or s.FACELESS_SCENES)))
        seconds = max(15, min(90, int(seconds or s.FACELESS_TARGET_SECONDS)))
        language = (language or "hi").lower()
        if language not in _LANG:
            language = "hi"
        ideas = ReelIdeaUseCase()
        if not isinstance(angle, dict) or not angle.get("text"):
            used = await ideas.used_angle_ids(db, str(user_id))
            # When the caller names a topic, resolve its pillar from the topic
            # only. The default niche must not force every subject into
            # "motivation".
            angle = pick_angle(topic, language, used_ids=used,
                               niche="" if topic else niche)
        angle = dict(angle)
        angle_text = str(angle.get("text") or topic or niche)[:300]
        angle_pillar = str(angle.get("pillar")
                           or (resolve_pillar(topic) if topic
                               else resolve_pillar("", niche)) or "custom")
        series_key = (series or "").strip()
        day_start = datetime.utcnow().replace(hour=0, minute=0, second=0,
                                              microsecond=0)
        today = (await db.execute(
            select(WorkflowJob).where(
                WorkflowJob.user_id == user_id,
                WorkflowJob.created_at >= day_start))).scalars().all()
        used_today = sum(1 for j in today
                         if (j.payload or {}).get("kind") == "faceless")
        if used_today >= int(s.FACELESS_MAX_DAILY):
            raise ValueError(
                f"daily faceless limit reached ({s.FACELESS_MAX_DAILY})")
        feedback = (feedback or "").strip()[:1000]
        speed = parse_speed(feedback, float(s.FACELESS_SPEED or 1.0))
        job = await self._workflow.create_job(
            db, user_id=user_id, movie_title=(topic or angle_text or niche)[:512],
            platform=platform or "facebook", series_key=series_key[:128],
            full_url=full_url or "",
            payload={"kind": "faceless", "topic": topic, "niche": niche,
                     "language": language, "scenes": scenes, "seconds": seconds,
                     "seeds": [str(x)[:160] for x in (seeds or [])][:10],
                     "auto_trend": bool(auto_trend), "region": region or "IN",
                     "chat_id": chat_id, "auto_publish": bool(auto_publish),
                     "outro_text": (outro_text or "").strip()[:300],
                     "feedback": feedback,
                     "script_feedback": strip_speed(feedback),
                     "speed": speed,
                     "use_trends": bool(use_trends),
                     "angle": angle,
                     "angle_id": str(angle.get("id") or "")[:128],
                     "angle_text": angle_text,
                     "angle_pillar": angle_pillar[:32],
                     "angle_archetype": str(angle.get("archetype") or "")[:32],
                     "angle_emotion": str(angle.get("emotion") or "")[:32],
                     "angle_audience": str(angle.get("audience") or "")[:64]},
            state="QUEUED")
        return job

    @staticmethod
    def _progress(job: WorkflowJob, stage: str, pct: int) -> dict:
        out = dict(job.result or {})
        out.update({"stage": stage, "progress": pct,
                    "updated_at": datetime.utcnow().isoformat()})
        return out

    async def _heartbeat(self, job_id: str, stop: asyncio.Event) -> None:
        """Keep long image/voice stages from being reaped as stale workers."""
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=60)
                return
            except asyncio.TimeoutError:
                pass
            try:
                async with get_session_factory()() as hb:
                    job = await self._workflow.get(hb, job_id)
                    if job is not None and job.state == "PROCESSING":
                        job.updated_at = datetime.utcnow()
                        await hb.commit()
            except Exception:
                pass

    async def run(self, job_id: str) -> None:
        """Background entrypoint. Owns its own DB session."""
        async with get_session_factory()() as db:
            job = await self._workflow.get(db, job_id)
            if job is None or job.state != "QUEUED":
                return
            payload = job.payload or {}
            if payload.get("kind") != "faceless":
                return
            work = tempfile.mkdtemp(prefix="hope_reel_")
            hb_stop = None
            hb_task = None
            try:
                await self._workflow.set_state(db, job, "PROCESSING",
                                               reason="faceless reel started")
                job.result = self._progress(job, "script", 5)
                await db.commit()
                hb_stop = asyncio.Event()
                hb_task = asyncio.create_task(self._heartbeat(job.id, hb_stop))

                s = self._settings
                language = payload.get("language", "hi")
                niche = payload.get("niche") or s.FACELESS_DEFAULT_NICHE
                seeds = payload.get("seeds") or []
                # Check the read-only pool database once per reel before any
                # script, image or voice provider is selected. This does not
                # call a model or spend provider credits. A database outage
                # must not block direct environment keys or local fallbacks.
                credential_refresh = {
                    "enabled": False, "refreshed": False, "reason": ""}
                try:
                    credential_refresh = (
                        await refresh_credentials_for_generation())
                except Exception as exc:
                    credential_refresh = {
                        "enabled": True, "refreshed": False,
                        "reason": type(exc).__name__}
                job.result = {
                    **self._progress(job, "credentials", 6),
                    "credential_refresh": credential_refresh}
                await db.commit()
                angle = payload.get("angle")
                if not isinstance(angle, dict) or not angle.get("text"):
                    angle = {
                        "id": payload.get("angle_id", ""),
                        "text": payload.get("angle_text") or "",
                        "pillar": payload.get("angle_pillar", ""),
                        "archetype": payload.get("angle_archetype", ""),
                        "emotion": payload.get("angle_emotion", ""),
                        "audience": payload.get("angle_audience", ""),
                    }
                ideas = ReelIdeaUseCase()
                recent = await ideas.recent(
                    db, str(job.user_id),
                    int(getattr(s, "FACELESS_RECENT_MEMORY", 30)))
                avoid = ReelIdeaUseCase.avoid_texts(
                    [r for r in recent if r.job_id != job.id])
                if seeds and bool(getattr(s, "FACELESS_TREND_FUSION", True)):
                    seeds = _trend_seeds(
                        seeds, str(angle.get("pillar") or "custom"),
                        str(payload.get("topic") or angle.get("text") or ""))
                if not payload.get("topic") and not seeds and payload.get(
                        "auto_trend", True):
                    job.result = self._progress(job, "trends", 8)
                    await db.commit()
                    seeds = await daily_trends(payload.get("region") or "IN", 10)
                    if seeds:
                        job.payload = {**payload, "seeds": seeds}
                        payload = job.payload
                        await db.commit()
                script_feedback = (payload.get("script_feedback")
                                   or payload.get("feedback", ""))
                try:
                    learning = await AnalyticsUseCase().learning_brief(
                        db, str(job.user_id), str(job.platform or ""),
                        min_results=int(getattr(
                            s, "FACELESS_LEARNING_MIN_RESULTS", 8)))
                    if learning:
                        script_feedback = (
                            (str(script_feedback).strip() + "\n")
                            if str(script_feedback).strip() else "") + learning
                except Exception:
                    pass
                script = await run_with_db_keepalive(
                    db, self._script(
                        topic=payload.get("topic", ""), niche=niche,
                        language=_LANG.get(language, "Hindi"),
                        scenes=int(payload.get("scenes") or s.FACELESS_SCENES),
                        seconds=int(payload.get("seconds") or s.FACELESS_TARGET_SECONDS),
                        seeds=seeds,
                        feedback=script_feedback,
                        settings=s, angle=angle or None, avoid=avoid))
                job.result = {**self._progress(job, "images", 20), "script": script}
                job.movie_title = (script.get("title") or job.movie_title)[:512]
                await db.commit()
                try:
                    await ideas.record(db, job, script, angle=angle)
                    await ideas.record_evaluation(db, job, script)
                except Exception:
                    pass

                prompts = [x["image_prompt"] for x in script["scenes"]]
                images = await run_with_db_keepalive(
                    db, self._images(prompts, str(Path(work) / "images"),
                                     settings=s))
                job.result = self._progress(job, "voice", 45)
                await db.commit()

                narrations = [x["narration"] for x in script["scenes"]]
                captions = [x.get("on_screen") or x["narration"]
                            for x in script["scenes"]]
                voices = await run_with_db_keepalive(
                    db, self._tts(narrations, str(Path(work) / "voice"),
                                  language=language, settings=s))
                job.result = self._progress(job, "music", 60)
                await db.commit()

                music = await run_with_db_keepalive(
                    db, self._music(
                        f"uplifting cinematic background music for {niche}, "
                        "no vocals, clean loop", int(payload.get("seconds") or 35),
                        str(Path(work) / "music.mp3"), settings=s))

                job.result = self._progress(job, "render", 70)
                await db.commit()
                caption_font = getattr(s, "FACELESS_CAPTION_FONT",
                                       "DejaVu Sans")
                if language.lower() in ("hi", "hindi", "hinglish"):
                    caption_font = getattr(s, "FACELESS_HINDI_CAPTION_FONT",
                                           caption_font)
                local = str(Path(work) / "reel.mp4")
                outro = (payload.get("outro_text") or "").strip()
                if not outro and job.full_url:
                    outro = "WATCH FULL VIDEO: LINK IN CAPTION"
                # When a real full-video URL exists, append a dedicated end
                # card scene instead of only burning text over the last frame.
                if job.full_url:
                    outro = ""
                info = await run_with_db_keepalive(
                    db, asyncio.to_thread(
                        self._assemble,
                        [r["path"] for r in images], [r["path"] for r in voices],
                        captions, local, work, music=music or "",
                        music_volume=float(s.MUSIC_VOLUME),
                        width=int(s.FACELESS_WIDTH), height=int(s.FACELESS_HEIGHT),
                        fps=int(s.FACELESS_FPS), font=caption_font,
                        outro_text=outro,
                        speed=float(payload.get("speed") or s.FACELESS_SPEED or 1.0)))

                # Two-line title hook over the opening seconds: the first
                # frame is the auto-cover on Reels/Shorts, so it must sell
                # the reel before the algorithm even shows the caption.
                hook = (script.get("title") or job.movie_title or "").strip()
                hook_words = hook.split()
                hook_overlay = ""
                if hook_words:
                    hook_overlay = (
                        f"{' '.join(hook_words[:4])} | "
                        f"{' '.join(hook_words[4:])}").strip(" |")
                    from app.infrastructure.clippers.ffmpeg_clipper import (
                        add_hook_overlay)
                    hooked = str(Path(work) / "reel_hook.mp4")
                    if await run_with_db_keepalive(
                            db, asyncio.to_thread(
                                add_hook_overlay, local, hooked, hook_overlay,
                                2.4, "9:16", caption_font)):
                        local = hooked

                if job.full_url:
                    from app.infrastructure.clippers.ffmpeg_clipper import (
                        append_end_card)
                    from app.infrastructure.reels.ffmpeg_reel import _assert_audible

                    carded = str(Path(work) / "reel_card.mp4")
                    carded_ok = await run_with_db_keepalive(
                        db, asyncio.to_thread(
                            append_end_card, local, carded,
                            watch_full_lines(job.full_url),
                            float(s.MOVIE_REEL_END_CARD_SECONDS),
                            int(s.FACELESS_WIDTH), int(s.FACELESS_HEIGHT),
                            int(s.FACELESS_FPS)))
                    if not carded_ok:
                        raise RuntimeError(
                            "could not append the WATCH FULL end card")
                    local = carded
                    info["duration"] = round(
                        float(info.get("duration") or 0)
                        + float(s.MOVIE_REEL_END_CARD_SECONDS), 2)
                    _assert_audible(local)

                url = await self._storage.put_file(
                    f"faceless-{job.id}.mp4", local, "video/mp4")
                thumb_url = ""
                try:
                    from app.infrastructure.clippers.ffmpeg_clipper import grab_thumbnail

                    thumb_local = str(Path(work) / "thumb.jpg")
                    # Grab after the hook overlay ends so the title is not
                    # drawn twice, then stamp the same two-line headline.
                    grabbed = await run_with_db_keepalive(
                        db, asyncio.to_thread(
                            grab_thumbnail, local, 3.2, thumb_local,
                            hook_overlay, "9:16", "yellow_outline", caption_font))
                    if grabbed:
                        thumb_url = await self._storage.put_file(
                            f"faceless-{job.id}.jpg", grabbed, "image/jpeg")
                except Exception:
                    pass

                total = float(info.get("duration") or 0) or float(
                    payload.get("seconds") or s.FACELESS_TARGET_SECONDS)
                master = MasterVideo(
                    id=uuid.uuid4().hex, user_id=job.user_id, source_id="",
                    trend_id=str(payload.get("topic") or "")[:128],
                    prompt_id="", s3_url=url, duration=int(round(total)),
                    status="done")
                db.add(master)
                await db.commit()

                stop = float(round(total, 2))
                clip = Clip(
                    id=uuid.uuid4().hex, user_id=job.user_id,
                    master_video_id=master.id, start=0.0, end=stop,
                    s3_url=url, thumb=thumb_url or "",
                    title=(script.get("title") or job.movie_title)[:512],
                    description=(script.get("caption") or script.get("title")
                                 or job.movie_title)[:2000],
                    hashtags=",".join(script.get("hashtags") or []),
                    score=float(script.get("quality_score") or 0.0),
                    status="draft")
                db.add(clip)
                await db.commit()
                try:
                    await ideas.record_evaluation(
                        db, job, script, clip_id=clip.id)
                except Exception:
                    pass

                part = 0
                if job.series_key:
                    try:
                        part = await series_uc.reserve(
                            db, job.series_key, clip_id=clip.id,
                            full_url=job.full_url or "")
                    except Exception:
                        part = 0
                if part:
                    clip.description = (
                        f"{job.series_key} - Part {part:02d} (Reel)\n\n"
                        f"{clip.description}")[:2000]
                if job.full_url:
                    from app.core.urls import absolute_url

                    full = absolute_url(job.full_url)
                    clip.description = (
                        f"{clip.description}\n\nWATCH FULL VIDEO: {full}"[:2000])
                await db.commit()

                await self._approval.ensure(db, clip.id, job.id, 0,
                                            state="AWAITING_APPROVAL")
                try:
                    await ideas.mark(db, job.id, "awaiting_approval",
                                     clip_id=clip.id)
                except Exception:
                    pass
                await self._workflow.set_state(db, job, "CLIPS_GENERATED",
                                               reason="faceless reel rendered")
                job.result = {
                    **self._progress(job, "awaiting_approval", 100),
                    "script": script, "clip_id": clip.id, "master_video_id": master.id,
                    "video_url": url, "thumbnail": thumb_url,
                    "duration": stop, "part": part,
                    "speed": float(payload.get("speed") or s.FACELESS_SPEED or 1.0),
                    "providers": {
                        "script": script.get("provider", ""),
                        "images": sorted({r["provider"] for r in images}),
                        "voice": sorted({r["provider"] for r in voices}),
                        "music": bool(music)}}
                await db.commit()
                await self._workflow.set_state(db, job, "AWAITING_CLIP_APPROVAL",
                                               reason="waiting for review")

                if not payload.get("auto_publish"):
                    target = str(payload.get("chat_id") or job.user_id or "")
                    if target.lstrip("-").isdigit():
                        try:
                            bot = ControlBot(s.TELEGRAM_BOT_TOKEN)
                            if bot.configured:
                                caption = (
                                    f"{clip.title or 'New faceless reel'}\n\n"
                                    f"{(clip.description or '')[:600]}\n\n"
                                    "Tap Approve to publish.")[:1000]
                                kb = {"inline_keyboard": [
                                    [{"text": "Approve & publish",
                                      "callback_data": f"apv:{clip.id}"}],
                                    [{"text": "Reject",
                                      "callback_data": f"rej:{clip.id}"}]]}
                                try:
                                    await bot.send_video(target, local, caption,
                                                         reply_markup=kb)
                                except Exception:
                                    await bot.send_message(target, caption,
                                                           reply_markup=kb)
                        except Exception:
                            pass

                if payload.get("auto_publish"):
                    try:
                        await self._approval.approve(db, clip.id, "faceless-auto")
                        _, posts = await PublishUseCase(self._storage).schedule(
                            db, clip_ids=[clip.id], platforms=[job.platform],
                            dry_run=False, user_id=job.user_id)
                        posted = posts[0]
                        await db.refresh(posted)
                        job.result = {
                            **(job.result or {}),
                            "post_id": posted.id, "post_status": posted.status,
                            "published_url": posted.external_post_id or ""}
                        await db.commit()
                        if posted.status == "done":
                            await self._workflow.set_state(
                                db, job, "COMPLETED", reason="auto-published")
                    except Exception as exc:
                        job.result = {
                            **(job.result or {}),
                            "auto_publish_error": str(exc)[:400]}
                        await db.commit()
            except Exception as exc:
                msg = str(exc)[:1500]
                try:
                    job.result = self._progress(job, "failed", 100)
                    await self._workflow.set_state(db, job, "FAILED",
                                                   reason=msg, error=msg)
                except Exception:
                    pass
                try:
                    await ReelIdeaUseCase().mark(
                        db, job_id, "failed", reason=msg[:800])
                except Exception:
                    pass
            finally:
                if hb_stop is not None:
                    hb_stop.set()
                if hb_task is not None:
                    hb_task.cancel()
                shutil.rmtree(work, ignore_errors=True)

    async def get(self, db, job_id: str) -> dict:
        job = await self._workflow.get(db, job_id)
        if job is None:
            raise ValueError("faceless job not found")
        result = dict(job.result or {})
        clip_id = result.get("clip_id", "")
        approval = None
        if clip_id:
            row = await self._approval.get(db, clip_id)
            if row is not None:
                approval = {"state": row.state, "published_url": row.published_url}
        return {"job_id": job.id, "state": job.state,
                "movie_title": job.movie_title, "platform": job.platform,
                "series_key": job.series_key, "error": job.error or "",
                "progress": result.get("progress", 0),
                "stage": result.get("stage", ""), "result": result,
                "approval": approval}
