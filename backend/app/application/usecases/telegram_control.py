"""Telegram control bot: commands, movie selection, approval buttons.

Security model:
- Only user ids in TELEGRAM_ADMIN_IDS may run commands or tap buttons.
- Every callback is validated (prefix, ids, ownership).
- Telegram update_id is persisted so retried updates are ignored.
- Approvals use conditional DB updates, so double taps cannot publish twice.
- Publishing also has a PublishRecord unique key, so a restart cannot repost.
"""

import asyncio
import html
import re
import shutil
import sys
import tempfile
import time
import uuid
from datetime import datetime, timedelta
from pathlib import Path

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from app.application.usecases import series as series_uc
from app.application.usecases.ai_intents import parse_ai_intent
from app.application.usecases.clips import ClipsUseCase
from app.application.usecases.packaging import PackagingUseCase
from app.application.usecases.publish import PublishUseCase
from app.application.usecases.reel_angles import pick_angle
from app.application.usecases.reel_ideas import ReelIdeaUseCase
from app.application.usecases.telegram_fetch import FriendFetchUseCase
from app.application.usecases.workflow import (ApprovalUseCase, MoviePartUseCase,
                                               WorkflowUseCase,
                                               facebook_is_video, post_url)
from app.core.config import get_settings
from app.core.db import get_session_factory
from app.core.storage import build_storage
from app.infrastructure.db_models import (Clip, ClipApproval, Job,
                                          MovieSequence, Source,
                                          TelegramUpdate, TelegramUserState,
                                          WorkflowJob)

HELP = """<b>Hope — movie to reels</b>

/new — start a new movie job (or send a movie file/video directly)
/reel [topic] [english] — choose a fresh AI-reel angle
  examples: /reel · /reel discipline · /reel trending · /reel finance hinglish
  (/reel with no topic picks an unused motivation angle)
/reels — recent reel ideas (angle, title, status)
/ai — enter conversational AI mode
/ai help — show AI command examples
/jobs — recent jobs
/status — current job, full-part uploads and reel progress
/cancel — cancel current job
/settings — show defaults
/set &lt;key&gt; &lt;value&gt; — clips, min, max, lang, platform, series, fullurl,
  outro, subtitles, movie_reels, movie_auto_upload, reel_seconds
/retry — retry the latest failed job
/exit — leave AI mode
/help — this message

Movie flow: a movie is cut into 10-15 minute full parts. Each part is
uploaded first, then a short reel is made from it. The reel ends with a
WATCH FULL VIDEO card and the uploaded part URL in its caption.
/status shows how many full parts are uploaded and how many reels are done.

In /ai mode, say things like:
  generate a hindi motivation reel
  make a movie clip of Interstellar 10-15 min
  continue the movie
The bot shows a plan first and waits for your confirmation.
Each reel is sent here with Approve / Reject / Edit / Regenerate / Skip.
Only approved reels are uploaded."""

WELCOME = """<b>Hope — create a reel</b>

Choose what you want to make:

<b>Movie → Reel</b> — search and clip a movie
<b>AI Reel (Hindi)</b> — original Hindi motivation reel
<b>AI Assistant</b> — trending movies + start a clip
<b>Recent jobs</b> — check progress
<b>Settings</b> — change defaults

Use /help for all commands."""

AI_HELP = """<b>AI Assistant</b>

Use /ai to enter AI mode, then talk normally:
  generate a hindi motivation reel
  make a movie clip of Interstellar 10-15 min
  continue the movie
  status
  cancel
  exit

I extract the intent locally (no tokens), show a plan, and wait for your
confirmation before starting work. For movies I cut 10-15 minute full parts,
upload each part, then make one short reel per part with its full-video link.
Progress is saved so you can continue the movie later.

Direct shortcuts also work:
/ai continue — next full part (default 1)
/ai continue 3 — next 3 full parts (1-10, same as "continue 3 parts")
/ai trending — top movies from TMDB
/ai start Interstellar — search a movie clip
/ai reel discipline — plan a Hindi AI reel
/ai requests — advanced features I could not do yet

Unknown questions may use one small Groq call (max 160 tokens)."""

AI_MODE_HELP = """<b>AI Assistant — mode on</b>

Talk to me normally. Examples:
  generate a hindi motivation reel
  make a movie clip of Interstellar 10-15 min
  continue the movie
  status
  settings
  exit

I will show a plan and ask before starting. If a request is not available,
I will say so and record it as an advanced-version request.
Use /help for all commands."""

VALID_LANGS = {"en", "hi", "hinglish"}
PLATFORMS = {"facebook", "instagram", "youtube", "tiktok", "telegram"}
_REEL_LANG_TOKENS = {
    "hi": "hi", "hindi": "hi", "हिंदी": "hi", "हिन्दी": "hi",
    "en": "en", "english": "en", "अंग्रेजी": "en",
    "hinglish": "hinglish",
}
_REEL_LANG_LABELS = {"hi": "Hindi", "en": "English", "hinglish": "Hinglish"}


def parse_reel_args(args: str) -> tuple[str, str]:
    """Split `/reel` text into (topic, language), Hindi by default.

    Examples:
      /reel                       -> (default Hindi topic, hi)
      /reel discipline            -> ("discipline", hi)
      /reel motivation english    -> ("motivation", en)
      /reel english discipline    -> ("discipline", en)
    """
    words = (args or "").split()
    language = "hi"
    topic: list[str] = []
    for word in words:
        key = re.sub(r"[^a-z\u0900-\u097f]", "", word.lower())
        if key in _REEL_LANG_TOKENS:
            language = _REEL_LANG_TOKENS[key]
            continue
        topic.append(word)
    text = " ".join(topic).strip()
    text = re.sub(r"\s+(?:in|me|mein|for)$", "", text, flags=re.I).strip()
    return text, language


def _kb(rows: list[list[dict]]) -> dict:
    return {"inline_keyboard": rows}


def _btn(text: str, data: str) -> dict:
    return {"text": text[:60], "callback_data": data[:64]}


MENU_KB = _kb([
    [_btn("Movie → Reel", "menu:movie"), _btn("AI Reel (Hindi)", "menu:reel")],
    [_btn("AI Assistant", "menu:ai")],
    [_btn("Recent jobs", "menu:jobs"), _btn("Settings", "menu:settings")],
])


def _fmt_time(dt: datetime | None) -> str:
    return dt.strftime("%Y-%m-%d %H:%M") if dt else "?"


_MOVIE_EXTS = (".mp4", ".mkv", ".mov", ".avi", ".webm", ".m4v", ".flv",
               ".wmv", ".mpg", ".mpeg", ".ts", ".3gp", ".ogv")
TELEGRAM_MOVIE_MAX_BYTES = 4 * 1024 * 1024 * 1024  # MTProto user-session limit


def _fmt_size(size: int | float) -> str:
    n = float(size or 0)
    for unit in ("B", "KB", "MB", "GB"):
        if n < 1024 or unit == "GB":
            return f"{n:.0f} {unit}" if unit == "B" else f"{n:.1f} {unit}"
        n /= 1024
    return f"{n:.1f} GB"


def _telegram_movie_info(msg: dict) -> dict | None:
    """Extract a movie attachment from a Telegram message (video or file)."""
    for key in ("video", "document"):
        media = msg.get(key)
        if not isinstance(media, dict):
            continue
        name = str(media.get("file_name") or "").strip()
        mime = str(media.get("mime_type") or "").strip().lower()
        is_video = (
            key == "video"
            or mime.startswith("video/")
            or name.lower().endswith(_MOVIE_EXTS)
        )
        if not is_video:
            if key == "document":
                return {"unsupported": True, "file_name": name}
            continue
        try:
            size = int(media.get("file_size") or 0)
        except (TypeError, ValueError):
            size = 0
        return {
            "message_id": int(msg.get("message_id") or 0),
            "file_id": str(media.get("file_id") or ""),
            "file_name": name,
            "mime": mime,
            "size": size,
            "caption": str(msg.get("caption") or "").strip(),
            "kind": key,
        }
    return None


def _movie_title_from_media(info: dict) -> str:
    caption = (info.get("caption") or "").strip()
    if caption and len(caption) <= 120 and not caption.startswith("/"):
        return caption
    name = info.get("file_name") or "Telegram movie"
    stem = re.sub(r"\.[A-Za-z0-9]{2,4}$", "", Path(name).name) or "Telegram movie"
    stem = re.sub(r"[._]+", " ", stem)
    stem = re.sub(r"\s+", " ", stem).strip()
    return (stem or "Telegram movie")[:140]


class TelegramControlService:
    def __init__(self, bot, *, session_factory=None, settings=None,
                 storage=None, friend_uc=None, clips_uc=None,
                 packaging_uc=None, publish_uc=None) -> None:
        self._bot = bot
        self._settings = settings or get_settings()
        self._session_factory = session_factory or get_session_factory()
        self._storage = storage or build_storage()
        self._friend = friend_uc or FriendFetchUseCase(
            self._storage, self._settings.FRIEND_BOT_USERNAME)
        if clips_uc is None:
            from app.infrastructure.clippers.factory import build_clipper_factory

            clips_uc = ClipsUseCase(self._storage, build_clipper_factory())
        self._clips = clips_uc
        if packaging_uc is None:
            from app.infrastructure.packaging.packager import build_packager

            packaging_uc = PackagingUseCase(build_packager())
        self._pack = packaging_uc
        self._publish = publish_uc or PublishUseCase(self._storage)
        self._approval = ApprovalUseCase()
        self._workflow = WorkflowUseCase()
        self._movie_parts = MoviePartUseCase()
        self._background: set[asyncio.Task] = set()
        self._ingest_tasks: dict[str, asyncio.Task] = {}

    def _spawn(self, coro) -> asyncio.Task:
        """Run a background coroutine and keep a strong reference to it."""
        task = asyncio.create_task(coro)
        self._background.add(task)

        def _done(finished: asyncio.Task) -> None:
            self._background.discard(finished)
            if finished.cancelled():
                return
            exc = finished.exception()
            if exc is not None:
                # Never let a background failure vanish silently; otherwise
                # the queued workflow job stays QUEUED forever.
                print(f"telegram background task failed: "
                      f"{type(exc).__name__}: {str(exc)[:300]}",
                      file=sys.stderr, flush=True)

        task.add_done_callback(_done)
        return task

    async def _on_telegram_movie(self, db, st, uid: int, chat_id,
                                 info: dict) -> None:
        """Accept a movie video/file sent directly to the bot."""
        key = str(uid)
        running = self._ingest_tasks.get(key)
        if running is not None and not running.done():
            await self._bot.send_message(
                chat_id, "A movie is already downloading. Wait for it to "
                         "finish or use /cancel.")
            return
        size = int(info.get("size") or 0)
        if size > TELEGRAM_MOVIE_MAX_BYTES:
            await self._bot.send_message(
                chat_id, "This movie is larger than Telegram's 4 GB file limit.")
            return
        title = _movie_title_from_media(info)
        settings = self._movie_settings(st)
        ack = await self._bot.send_message(
            chat_id,
            f"📥 Movie received: <b>{html.escape(title)}</b>"
            + (f" ({_fmt_size(size)})" if size else "")
            + "\nDownloading from Telegram, then clipping will start…")
        status_id = ack.get("message_id") if isinstance(ack, dict) else None
        prev_state = st.state if st.state in ("idle", "ai_mode") else "idle"
        prev_data = {k: v for k, v in (st.data or {}).items()
                     if k not in ("workflow_job_id", "query")}
        prev_data["chat_id"] = chat_id
        await self._set_state(
            db, st, "downloading_movie",
            {**(st.data or {}), "chat_id": chat_id,
             "download": {"file_name": info.get("file_name", ""),
                          "message_id": info.get("message_id", 0),
                          "size": size}})
        task = self._spawn(self._ingest_telegram_movie(
            uid, chat_id, info, title, settings, prev_state, prev_data,
            status_id))
        self._ingest_tasks[key] = task

        def _clear(finished: asyncio.Task) -> None:
            if self._ingest_tasks.get(key) is finished:
                self._ingest_tasks.pop(key, None)

        task.add_done_callback(_clear)

    async def _ingest_telegram_movie(self, uid: int, chat_id, info: dict,
                                     title: str, settings: dict,
                                     prev_state: str, prev_data: dict,
                                     status_id: int | None = None) -> None:
        from app.infrastructure.movies import telethon_big

        tmpdir = tempfile.mkdtemp(prefix="hope_tg_movie_")
        url = ""
        src_id = ""
        wf_id = ""
        started = False
        last = {"at": 0.0, "pct": -1}

        async def _cleanup_unstarted() -> None:
            if src_id:
                try:
                    async with self._session_factory() as db:
                        if wf_id:
                            wf_row = (await db.execute(
                                select(WorkflowJob).where(
                                    WorkflowJob.id == wf_id)
                            )).scalars().first()
                            if wf_row is not None:
                                await db.delete(wf_row)
                        src_row = (await db.execute(
                            select(Source).where(Source.id == src_id)
                        )).scalars().first()
                        if src_row is not None:
                            await db.delete(src_row)
                        await db.commit()
                except Exception:
                    pass
            if url:
                try:
                    await self._storage.delete_url(url)
                except Exception:
                    pass

        async def _edit(text: str) -> None:
            if not status_id:
                return
            try:
                await self._bot.edit_message_text(chat_id, status_id, text)
            except Exception:
                pass

        def _progress(done: int, total: int) -> None:
            if not total:
                return
            now = time.monotonic()
            pct = int(done * 100 / max(1, total))
            if status_id and pct != last["pct"] and (
                    now - last["at"] >= 10 or pct >= 100):
                last["at"] = now
                last["pct"] = pct
                try:
                    self._spawn(_edit(
                        f"📥 Downloading <b>{html.escape(title)}</b>: "
                        f"{pct}% ({_fmt_size(done)} / {_fmt_size(total)})"))
                except Exception:
                    pass

        try:
            size = int(info.get("size") or 0)
            free = shutil.disk_usage(tmpdir).free
            needed = (size * 2 + 512 * 1024 * 1024
                      if getattr(self._storage, "backend", "local") == "local"
                      else size + 512 * 1024 * 1024)
            if size and free < needed:
                raise RuntimeError(
                    f"Not enough free disk space ({_fmt_size(free)} free).")
            bot_info = await self._bot.call("getMe")
            bot_username = (bot_info or {}).get("username") if isinstance(bot_info, dict) else ""
            if not bot_username:
                raise RuntimeError("Could not resolve the control bot username.")
            got = await telethon_big.download_bot_message_media(
                "@" + str(bot_username), int(info.get("message_id") or 0),
                tmpdir, progress_cb=_progress)
            local_file = Path(tmpdir) / got.file_name
            if not local_file.is_file():
                raise RuntimeError("Downloaded movie file not found.")
            await _edit(f"📥 Downloaded <b>{html.escape(title)}</b> "
                        f"({_fmt_size(local_file.stat().st_size)}). Saving…")
            url = await self._storage.put_file(
                got.file_name, str(local_file),
                content_type=got.mime or info.get("mime") or "video/mp4")
            shutil.rmtree(tmpdir, ignore_errors=True)
            tmpdir = ""
            async with self._session_factory() as db:
                src = Source(
                    user_id=str(uid), type="telegram", title=title,
                    metadata_json={"via": "telegram_bot_upload",
                                   "file_name": got.file_name,
                                   "message_id": int(info.get("message_id") or 0),
                                   "size": int(got.size or 0)},
                    video_url=url, telegram_file_id=info.get("file_id", ""),
                    thumbnail="", virality_score=0)
                db.add(src)
                await db.commit()
                await db.refresh(src)
                src_id = src.id
                base_key = series_uc.clean_key(title) or f"movie-{src.id[:8]}"
                existing = (await db.execute(select(MovieSequence).where(
                    MovieSequence.user_id == str(uid),
                    MovieSequence.series_key == base_key))).scalars().first()
                series_key = (base_key if existing is None
                              else f"{base_key[:100]}-{src.id[:8]}")
                full_url = settings.get("fullurl", "")
                wf = await self._workflow.create_job(
                    db, user_id=str(uid), movie_title=title,
                    source_id=src.id, master_video_id=src.id,
                    platform=settings.get("platform", "facebook"),
                    series_key=series_key, full_url=full_url,
                    payload={"settings": settings, "chat_id": chat_id,
                             "query": title, "sequence_mode": True,
                             "uploaded_via": "telegram"},
                    state="QUEUED")
                wf_id = wf.id
                st = await self._state(db, uid)
                await self._set_state(
                    db, st, "processing",
                    {**(st.data or {}), "workflow_job_id": wf.id,
                     "chat_id": chat_id})
            # Start the pipeline as its own task; the ingest slot must free up
            # so /cancel targets the queued workflow, not this download task.
            self._spawn(self._run_pipeline(wf_id))
            started = True
            await _edit(
                f"✅ <b>{html.escape(title)}</b> ready. Queued "
                f"<code>{wf_id}</code> — clipping now.")
        except asyncio.CancelledError:
            if not started:
                await _cleanup_unstarted()
                try:
                    async with self._session_factory() as db:
                        st = await self._state(db, uid)
                        await self._set_state(
                            db, st, "idle",
                            {**prev_data, "chat_id": chat_id})
                except Exception:
                    pass
            raise
        except Exception as exc:
            if started:
                return
            msg = str(exc)[:500]
            await _cleanup_unstarted()
            try:
                async with self._session_factory() as db:
                    st = await self._state(db, uid)
                    await self._set_state(db, st, prev_state,
                                          {**prev_data, "chat_id": chat_id})
            except Exception:
                pass
            try:
                await self._bot.send_message(
                    chat_id, f"❌ Movie failed: {html.escape(msg)}\n"
                             "Send the movie again or use /new to search by name.")
            except Exception:
                pass
        finally:
            if tmpdir:
                shutil.rmtree(tmpdir, ignore_errors=True)

    # ------------------------------------------------------------------ auth
    @property
    def admin_ids(self) -> set[int]:
        out: set[int] = set()
        for part in (self._settings.TELEGRAM_ADMIN_IDS or "").split(","):
            part = part.strip()
            if part.isdigit():
                out.add(int(part))
        return out

    def authorized(self, user_id: int) -> bool:
        ids = self.admin_ids
        return bool(ids) and int(user_id) in ids

    # -------------------------------------------------------------- dispatch
    async def handle_update(self, db, update: dict) -> None:
        update_id = update.get("update_id")
        if update_id is None:
            return
        if not await self._dedup(db, int(update_id)):
            return
        if "callback_query" in update:
            await self._on_callback(db, update["callback_query"])
            return
        msg = update.get("message") or {}
        user = msg.get("from") or {}
        uid = int(user.get("id") or 0)
        chat_id = (msg.get("chat") or {}).get("id") or uid
        if not uid:
            return
        if not self.authorized(uid):
            await self._bot.send_message(
                chat_id, f"⛔ Unauthorized.\nYour Telegram id: <code>{uid}</code>\n"
                         "Ask the owner to add it to TELEGRAM_ADMIN_IDS.")
            return
        media = _telegram_movie_info(msg)
        if media is not None:
            if media.get("unsupported"):
                await self._bot.send_message(
                    chat_id, "Please send the movie as a video or movie file "
                             "(mp4, mkv, mov, etc.).")
                return
            st = await self._state(db, uid)
            await self._on_telegram_movie(db, st, uid, chat_id, media)
            return
        text = (msg.get("text") or "").strip()
        if not text:
            return
        await self._on_text(db, uid, chat_id, text)

    async def _dedup(self, db, update_id: int) -> bool:
        db.add(TelegramUpdate(update_id=update_id))
        try:
            await db.commit()
            return True
        except IntegrityError:
            await db.rollback()
            return False

    async def _state(self, db, uid: int) -> TelegramUserState:
        row = (await db.execute(
            select(TelegramUserState).where(
                TelegramUserState.user_id == str(uid)))).scalars().first()
        if row is None:
            row = TelegramUserState(user_id=str(uid), state="idle", data={})
            db.add(row)
            await db.commit()
            await db.refresh(row)
        return row

    async def _set_state(self, db, st: TelegramUserState, state: str,
                         data: dict | None = None) -> None:
        st.state = state
        if data is not None:
            st.data = dict(data)
        st.updated_at = datetime.utcnow()
        await db.commit()

    def _user_settings(self, st: TelegramUserState) -> dict:
        d = st.data or {}
        s = self._settings
        return {
            "clips": max(1, min(10, int(d.get("clips", s.DEFAULT_CLIP_COUNT)))),
            "min": max(3, min(900, int(d.get("min", s.DEFAULT_CLIP_MIN)))),
            "max": max(3, min(900, int(d.get("max", s.DEFAULT_CLIP_MAX)))),
            "lang": d.get("lang", s.DEFAULT_SUBTITLE_LANG),
            "platform": d.get("platform", s.DEFAULT_PLATFORM),
            "series": d.get("series", s.DEFAULT_SERIES),
            "fullurl": d.get("fullurl", s.FULL_CLIP_URL),
            "subtitles": bool(d.get("subtitles", True)),
            "fulltext_outro": d.get("fulltext_outro",
                                    "WATCH FULL VIDEO: LINK IN CAPTION"),
        }

    def _movie_settings(self, st: TelegramUserState) -> dict:
        """Movie defaults: 10-15 minute parts unless /set overrides them."""
        s = self._user_settings(st)
        raw = st.data or {}
        if "clips" not in raw:
            s["clips"] = max(1, min(10, int(self._settings.MOVIE_CLIP_COUNT)))
        if "min" not in raw:
            s["min"] = max(3, min(900, int(self._settings.MOVIE_CLIP_MIN)))
        if "max" not in raw:
            s["max"] = max(s["min"], min(900, int(self._settings.MOVIE_CLIP_MAX)))
        # Every movie request continues from the saved position instead of
        # re-cutting the opening scene. /ai movie plans already say this;
        # manual /new selections must default to it too.
        s["strategy"] = "sequential"
        s["sequence_mode"] = True
        s["movie_reels"] = bool(
            raw.get("movie_reels", self._settings.MOVIE_REELS_ENABLED))
        s["movie_auto_upload"] = bool(
            raw.get("movie_auto_upload", self._settings.MOVIE_AUTO_UPLOAD))
        s["reel_seconds"] = max(15, min(90, int(
            raw.get("reel_seconds", self._settings.MOVIE_REEL_SECONDS))))
        return s

    # -------------------------------------------------------------- messages
    async def _on_text(self, db, uid: int, chat_id, text: str) -> None:
        st = await self._state(db, uid)
        if st.state == "awaiting_reject_reason":
            if text.strip().lower() in ("/skip", "/cancel") or not text.startswith("/"):
                await self._apply_reject_reason(db, st, uid, chat_id, text)
                return
        if st.state == "awaiting_edit" and text.strip() == "/cancel":
            await self._apply_edit(db, st, uid, chat_id, text)
            return
        if text.startswith("/"):
            cmd, _, args = text.partition(" ")
            cmd = cmd.split("@")[0].lower()
            await self._on_command(db, st, uid, chat_id, cmd, args.strip())
            return
        if st.state == "ai_mode":
            await self._ai_request(db, st, uid, chat_id, text)
            return
        if st.state == "awaiting_edit":
            await self._apply_edit(db, st, uid, chat_id, text)
            return
        await self._search(db, st, uid, chat_id, text)

    async def _on_command(self, db, st, uid, chat_id, cmd: str, args: str) -> None:
        if cmd == "/start":
            await self._bot.send_message(chat_id, WELCOME,
                                         reply_markup=MENU_KB)
            return
        if cmd == "/help":
            await self._bot.send_message(chat_id, HELP)
            return
        if cmd == "/reel":
            topic, language = parse_reel_args(args)
            trending = topic.strip().lower() in (
                "trending", "trend", "viral", "trending reels")
            await self._send_reel_plan(
                db, st, uid, chat_id, "" if trending else topic,
                language=language, trending=trending)
            return
        if cmd == "/reels":
            await self._show_reel_ideas(db, uid, chat_id)
            return
        if cmd == "/ai":
            await self._ai(db, st, uid, chat_id, args)
            return
        if cmd == "/exit":
            await self._set_state(db, st, "idle", dict(st.data or {}))
            await self._bot.send_message(chat_id, "AI mode off. Use /ai to turn it on again.")
            return
        if cmd == "/new":
            await self._set_state(db, st, "awaiting_movie", {"chat_id": chat_id})
            await self._bot.send_message(
                chat_id, "Send the movie name. I will show the configured "
                         "source results, then ask you to confirm.")
            return
        if cmd == "/jobs":
            rows = await self._workflow.list_jobs(db, str(uid), 10)
            if not rows:
                await self._bot.send_message(chat_id, "No jobs yet. Use /new.")
                return
            lines = ["<b>Recent jobs</b>"]
            for j in rows:
                lines.append(f"<code>{j.id[:8]}</code> {j.state} — "
                             f"{(j.movie_title or '?')[:60]} ({_fmt_time(j.created_at)})")
            await self._bot.send_message(chat_id, "\n".join(lines))
            return
        if cmd == "/status":
            job = await self._workflow.active_job(db, str(uid))
            latest = False
            if job is None:
                rows = await self._workflow.list_jobs(db, str(uid), 1)
                job = rows[0] if rows else None
                latest = job is not None
            if job is None:
                await self._bot.send_message(chat_id, "No active job.")
                return
            counts = await self._approval.counts(db, job.id)
            parts = await self._movie_parts.counts(db, job.id)
            seq = await series_uc.latest_sequence(db, str(uid), job.series_key)
            seq_line = ""
            if seq is not None:
                info = series_uc.sequence_info(seq)
                seq_line = (f"\nSequence: <b>{info['percent']}%</b> "
                            f"({info['next_start']:.0f}s / {info['duration']:.0f}s, "
                            f"{info['clips_done']} clips) — {info['status']}")
            if parts["total"]:
                progress = (
                    f"Full parts: <b>{parts['long_uploaded']}/{parts['total']}</b> "
                    f"uploaded"
                    + (f", {parts['long_failed']} failed"
                       if parts["long_failed"] else "")
                    + f"\nReels: <b>{parts['reels_awaiting']}</b> awaiting, "
                      f"<b>{parts['reels_approved']}</b> approved, "
                      f"<b>{parts['reels_published']}</b> published, "
                      f"{parts['reels_pending']} pending"
                    + (f", {parts['reels_rejected']} rejected"
                       if parts["reels_rejected"] else "")
                    + (f", {parts['reels_failed']} failed"
                       if parts["reels_failed"] else "")
                    + f"\nDone: {parts['reels_published']}/{parts['total']} reels")
            else:
                progress = f"Approvals: {counts}"
            await self._bot.send_message(
                chat_id,
                ("<b>Latest job</b>\n" if latest else "")
                + f"<b>{job.movie_title or 'Job'}</b>\n"
                  f"<code>{job.id}</code>\nState: <b>{job.state}</b>\n"
                  f"{progress}{seq_line}\nError: {job.error or '-'}")
            return
        if cmd == "/cancel":
            dl = self._ingest_tasks.get(str(uid))
            if dl is not None and not dl.done():
                dl.cancel()
                await self._set_state(db, st, "idle", {"chat_id": chat_id})
                await self._bot.send_message(chat_id, "Cancelled movie download.")
                return
            job = await self._workflow.active_job(db, str(uid))
            if job is None:
                await self._bot.send_message(chat_id, "No active job.")
                return
            try:
                await self._workflow.cancel(db, job.id, str(uid))
                await self._bot.send_message(chat_id, f"Cancelled job <code>{job.id}</code>.")
            except Exception as exc:
                await self._bot.send_message(chat_id, f"Could not cancel: {exc}")
            return
        if cmd == "/retry":
            rows = await self._workflow.list_jobs(db, str(uid), 5)
            job = next((j for j in rows if j.state == "FAILED"), None)
            if job is None:
                await self._bot.send_message(chat_id, "No failed job to retry.")
                return
            if (job.payload or {}).get("kind") == "faceless":
                await self._workflow.set_state(
                    db, job, "QUEUED", reason="manual retry", error="")
                from app.application.usecases.faceless import FacelessReelUseCase

                uc = FacelessReelUseCase(storage=self._storage,
                                         settings=self._settings)
                self._spawn(uc.run(job.id))
                await self._bot.send_message(
                    chat_id, f"Retrying <code>{job.id}</code>…")
                return
            settings = (job.payload or {}).get("settings") or {}
            movie_parts = await self._movie_parts.for_job(db, job.id)
            is_movie = (bool(settings.get("movie_reels"))
                        and int(settings.get("min") or 0) >= 60)
            if is_movie and movie_parts:
                # The parts were already cut; re-cutting from the sequence
                # position would skip the failed parts entirely. Resume the
                # upload/reel stage on the existing clips instead.
                await self._workflow.set_state(
                    db, job, "QUEUED", reason="resume movie uploads", error="")
                await self._bot.send_message(
                    chat_id, f"Resuming full-part uploads and reels for "
                             f"<code>{job.id}</code>…")
                self._spawn(self._resume_movie_job(job.id))
                return
            await self._workflow.set_state(db, job, "QUEUED", reason="manual retry",
                                           error="")
            self._spawn(self._run_pipeline(job.id))
            await self._bot.send_message(chat_id, f"Retrying <code>{job.id}</code>…")
            return
        if cmd == "/settings":
            s = self._user_settings(st)
            await self._bot.send_message(
                chat_id, "<b>Settings</b>\n" + "\n".join(
                    f"{k}: <code>{v}</code>" for k, v in s.items()) +
                "\n\nChange with <code>/set key value</code>.")
            return
        if cmd == "/set":
            await self._set_setting(db, st, chat_id, args)
            return
        await self._bot.send_message(chat_id, "Unknown command. Use /help.")

    async def _on_menu(self, db, uid: int, chat_id, item: str) -> None:
        if item == "movie":
            st = await self._state(db, uid)
            await self._set_state(db, st, "awaiting_movie", {"chat_id": chat_id})
            await self._bot.send_message(
                chat_id, "Send the movie name. I will show the configured "
                         "source results, then ask you to confirm.")
            return
        if item == "reel":
            st = await self._state(db, uid)
            await self._send_reel_plan(db, st, uid, chat_id, "")
            return
        if item == "ai":
            st = await self._state(db, uid)
            await self._ai(db, st, uid, chat_id, "")
            return
        if item == "jobs":
            rows = await self._workflow.list_jobs(db, str(uid), 10)
            if not rows:
                await self._bot.send_message(chat_id, "No jobs yet.")
                return
            lines = ["<b>Recent jobs</b>"]
            for j in rows:
                lines.append(f"<code>{j.id[:8]}</code> {j.state} — "
                             f"{(j.movie_title or '?')[:60]} ({_fmt_time(j.created_at)})")
            await self._bot.send_message(chat_id, "\n".join(lines))
            return
        if item == "settings":
            st = await self._state(db, uid)
            s = self._user_settings(st)
            await self._bot.send_message(
                chat_id, "<b>Settings</b>\n" + "\n".join(
                    f"{k}: <code>{v}</code>" for k, v in s.items()) +
                "\n\nChange with <code>/set key value</code>.")
            return
        await self._bot.send_message(chat_id, "Unknown menu item.")

    async def _new_reel_angle(self, db, uid, topic: str, language: str, *,
                              exclude: set[str] | None = None,
                              trending: bool = False,
                              niche: str = "") -> dict:
        ideas = ReelIdeaUseCase()
        used = await ideas.used_angle_ids(db, str(uid))
        return pick_angle(topic, language, used_ids=used,
                          exclude_ids=exclude or set(),
                          niche=niche if not topic else "",
                          trending=trending)

    async def _send_reel_plan(self, db, st, uid: int, chat_id,
                              topic: str, language: str = "hi", *,
                              angle: dict | None = None,
                              exclude: set[str] | None = None,
                              trending: bool = False,
                              feedback: str = "") -> None:
        """Show a fresh angle card with Generate / Another angle."""
        if language not in _REEL_LANG_LABELS:
            language = "hi"
        s = self._user_settings(st)
        topic = (topic or "").strip()
        niche = topic or ("Hindi motivation" if language in ("hi", "hinglish")
                          else "motivation")
        if not isinstance(angle, dict) or not angle.get("text"):
            angle = await self._new_reel_angle(
                db, uid, topic, language, exclude=exclude,
                trending=trending, niche=niche)
        plan_id = uuid.uuid4().hex[:10]
        plan = {
            "id": plan_id, "kind": "reel", "topic": topic,
            "language": language, "niche": niche, "scenes": 4,
            "seconds": 24, "full_url": s["fullurl"],
            "outro": s["fulltext_outro"], "angle": angle,
            "trending": bool(trending), "feedback": feedback[:1000],
        }
        data = {**(st.data or {}), "chat_id": chat_id,
                "reel_pending": plan}
        data.pop("ai_pending", None)
        state = "ai_mode" if st.state == "ai_mode" else "idle"
        await self._set_state(db, st, state, data)
        angle_text = str(angle.get("text") or topic or "a fresh angle")
        pillar = str(angle.get("pillar") or "custom")
        archetype = str(angle.get("archetype") or "story")
        lang_label = _REEL_LANG_LABELS.get(language, language)
        lines = [
            "<b>New AI reel angle</b>",
            f"<i>{html.escape(angle_text[:300])}</i>",
            f"Pillar: {html.escape(pillar)} · Hook type: "
            f"{html.escape(archetype)}",
            f"Language: {lang_label} · about {plan['seconds']}s "
            f"({plan['scenes']} scenes)",
            f"Full-video end card: "
            f"{'yes' if s['fullurl'] else 'auto from upload'}",
        ]
        if trending:
            lines.insert(1, "<i>Picked from the viral angle bank</i>")
        lines += ["", "Generate this reel?"]
        kb = _kb([
            [_btn("✅ Generate", f"rplan:{plan_id}"),
             _btn("🎲 Another angle", f"rang:{plan_id}")],
        ])
        await self._bot.send_message(chat_id, "\n".join(lines), reply_markup=kb)

    async def _show_reel_ideas(self, db, uid: int, chat_id) -> None:
        rows = await ReelIdeaUseCase().list_recent(db, str(uid), 8)
        if not rows:
            await self._bot.send_message(
                chat_id, "No reel ideas yet. Use /reel to pick an angle.")
            return
        lines = ["<b>Recent reel ideas</b>"]
        for i, row in enumerate(rows, 1):
            angle = (row.angle or row.title or "?").replace("\n", " ")[:120]
            lines.append(
                f"{i}. <b>{html.escape((row.status or '?').replace('_', ' '))}</b>"
                f" · {html.escape(row.pillar or 'custom')}"
                f"\n   {html.escape(angle)}")
            if row.title and row.title != row.angle:
                lines.append(f"   <i>{html.escape(row.title[:100])}</i>")
            meta = " · ".join(x for x in (row.provider, row.language) if x)
            if meta:
                lines.append(f"   <code>{html.escape(meta[:80])}</code>")
        await self._bot.send_message(chat_id, "\n".join(lines)[:4000])

    async def _start_faceless(self, db, uid: int, chat_id, topic: str,
                              full_url: str = "", outro_text: str = "",
                              *, language: str = "hi",
                              niche: str = "", scenes: int = 4,
                              seconds: int = 24, series: str = "",
                              feedback: str = "",
                              angle: dict | None = None) -> None:
        from app.application.usecases.faceless import FacelessReelUseCase

        if not self._settings.FACELESS_ENABLED:
            await self._bot.send_message(chat_id, "AI reels are disabled.")
            return
        language = language if language in _REEL_LANG_LABELS else "hi"
        topic = (topic or "").strip()
        if not niche:
            niche = (topic or ("Hindi motivation"
                               if language in ("hi", "hinglish")
                               else "motivation"))
        outro = (outro_text or "").strip() if full_url else ""
        uc = FacelessReelUseCase(storage=self._storage,
                                 settings=self._settings)
        try:
            job = await uc.create(
                db, user_id=str(uid), topic=topic, niche=niche,
                language=language, scenes=scenes, seconds=seconds,
                platform="facebook", series=series, full_url=full_url,
                outro_text=outro, feedback=feedback, chat_id=str(chat_id),
                auto_trend=False, auto_publish=False, angle=angle)
        except Exception as exc:
            await self._bot.send_message(
                chat_id, f"Reel start failed: {str(exc)[:400]}")
            return
        self._spawn(uc.run(job.id))
        try:
            extra = " Feedback applied." if feedback else ""
            line = (f"\nAngle: <i>{html.escape(str(angle['text'])[:180])}</i>"
                    if isinstance(angle, dict) and angle.get("text") else "")
            await self._bot.send_message(
                chat_id, f"AI reel started ({language}).{extra}{line}\n"
                         "Approve / Reject buttons will be sent when it is ready.")
        except Exception:
            pass

    async def _set_setting(self, db, st, chat_id, args: str) -> None:
        key, _, value = args.partition(" ")
        key = key.strip().lower()
        value = value.strip()
        if not key or not value:
            await self._bot.send_message(
                chat_id, "Usage: <code>/set key value</code>\n"
                         "keys: clips, min, max, lang, platform, series, "
                         "fullurl, outro, subtitles, movie_reels, "
                         "movie_auto_upload, reel_seconds")
            return
        data = dict(st.data or {})
        if key in ("clips", "min", "max"):
            if not value.isdigit():
                await self._bot.send_message(chat_id, f"{key} must be a number.")
                return
            data[key] = int(value)
        elif key == "lang":
            value = value.lower()
            if value not in VALID_LANGS:
                await self._bot.send_message(chat_id, "lang: en | hi | hinglish")
                return
            data[key] = value
        elif key in ("subtitles", "movie_reels", "movie_auto_upload"):
            data[key] = value.lower() in ("1", "true", "on", "yes")
        elif key == "reel_seconds":
            if not value.isdigit() or not 15 <= int(value) <= 90:
                await self._bot.send_message(
                    chat_id, "reel_seconds must be a number between 15 and 90.")
                return
            data[key] = int(value)
        elif key == "platform":
            value = value.lower()
            if value not in PLATFORMS:
                await self._bot.send_message(chat_id, "platform: " + ", ".join(PLATFORMS))
                return
            data[key] = value
        elif key == "series":
            data[key] = series_uc.clean_key(value)
        elif key == "fullurl":
            data[key] = value
        elif key == "outro":
            data[key] = value
        else:
            await self._bot.send_message(chat_id, f"Unknown setting: {key}")
            return
        await self._set_state(db, st, st.state, data)
        await self._bot.send_message(chat_id, f"Saved {key} = <code>{data.get(key)}</code>.")

    # ------------------------------------------------------------------- /ai
    async def _ai(self, db, st, uid: int, chat_id, args: str) -> None:
        query = (args or "").strip()
        low = query.lower().strip()
        if not query:
            data = dict(st.data or {})
            data["chat_id"] = chat_id
            data.pop("ai_pending", None)
            await self._set_state(db, st, "ai_mode", data)
            await self._bot.send_message(chat_id, AI_MODE_HELP)
            return
        if low in ("help", "?", "commands"):
            await self._bot.send_message(chat_id, AI_HELP)
            return
        await self._ai_request(db, st, uid, chat_id, query)

    async def _ai_request(self, db, st, uid: int, chat_id, text: str) -> None:
        intent = parse_ai_intent(text)
        # Deterministic intents always win. Only unknown text goes to the
        # planner, and the planner may only choose an existing confirmed
        # action (never approve/publish/delete directly).
        if intent.get("kind") == "unsupported":
            try:
                from app.application.usecases.ai_planner import plan_ai_request

                planned = await plan_ai_request(text)
            except Exception:
                planned = None
            if planned and planned.get("kind") not in (None, "unsupported"):
                intent = planned
        kind = intent.get("kind", "unsupported")
        data = {**(st.data or {}), "chat_id": chat_id}

        if kind == "empty":
            return
        if kind == "confirm":
            await self._ai_text_confirm(db, st, uid, chat_id)
            return
        if kind == "deny":
            await self._ai_cancel_pending(db, st, chat_id)
            return
        if kind == "exit":
            await self._set_state(db, st, "idle", data)
            await self._bot.send_message(chat_id, "AI mode off. Use /ai to turn it on again.")
            return
        if kind == "help":
            await self._set_state(db, st, "ai_mode", data)
            await self._bot.send_message(chat_id, AI_HELP)
            return
        if kind == "requests":
            await self._set_state(db, st, "ai_mode", data)
            await self._ai_show_requests(st, chat_id)
            return

        await self._set_state(db, st, "ai_mode", data)
        if kind == "status":
            await self._on_command(db, st, uid, chat_id, "/status", "")
            return
        if kind == "jobs":
            await self._on_command(db, st, uid, chat_id, "/jobs", "")
            return
        if kind == "settings":
            await self._on_command(db, st, uid, chat_id, "/settings", "")
            return
        if kind == "trending":
            await self._ai_trending(db, st, uid, chat_id)
            return
        if kind == "cancel":
            if (st.data or {}).get("ai_pending"):
                await self._ai_cancel_pending(db, st, chat_id)
            else:
                await self._on_command(db, st, uid, chat_id, "/cancel", "")
            return
        if kind == "reel":
            await self._ai_plan_reel(db, st, uid, chat_id, intent)
            return
        if kind == "movie":
            await self._ai_plan_movie(db, st, uid, chat_id, intent)
            return
        if kind == "continue":
            await self._ai_plan_continue(db, st, uid, chat_id, intent)
            return
        if kind == "question":
            await self._ai_chat(db, st, uid, chat_id, text)
            return
        if kind == "chat":
            await self._set_state(db, st, "ai_mode", data)
            await self._bot.send_message(
                chat_id, (intent.get("reply") or AI_HELP)[:3500])
            return
        await self._ai_unsupported(db, st, uid, chat_id, text)

    async def _ai_plan_reel(self, db, st, uid: int, chat_id, intent: dict) -> None:
        s = self._user_settings(st)
        language = intent.get("language") or "hi"
        if language not in _REEL_LANG_LABELS:
            language = "hi"
        topic = (intent.get("topic") or "").strip()
        seconds = int(intent.get("seconds") or 24)
        seconds = max(15, min(90, seconds))
        niche = topic or ("Hindi motivation"
                          if language in ("hi", "hinglish") else "motivation")
        angle = await self._new_reel_angle(
            db, uid, topic, language, niche=niche)
        plan = {
            "kind": "faceless",
            "topic": topic,
            "language": language,
            "niche": niche,
            "scenes": int(intent.get("scenes") or 4),
            "seconds": seconds,
            "full_url": s["fullurl"],
            "outro": s["fulltext_outro"],
            "angle": angle,
        }
        lang_label = _REEL_LANG_LABELS.get(language, language)
        angle_text = str(angle.get("text") or topic or "motivation")
        lines = [
            "<b>Confirm AI plan</b>",
            "Type: AI reel",
            f"Topic: {html.escape(topic or 'motivation')}",
            f"Fresh angle: <i>{html.escape(angle_text[:260])}</i>",
            f"Pillar: {html.escape(str(angle.get('pillar') or 'custom'))} · "
            f"{html.escape(str(angle.get('archetype') or 'story'))}",
            f"Language: {lang_label}",
            f"Length: about {seconds}s ({plan['scenes']} scenes)",
            f"Full-video end card: {'yes' if s['fullurl'] else 'no URL set'}",
            "",
            "Run this reel now?",
        ]
        if intent.get("via") == "planner":
            lines.insert(2, "<i>Interpreted from your request</i>")
        await self._ai_send_plan(db, st, chat_id, plan, "\n".join(lines))

    async def _ai_plan_movie(self, db, st, uid: int, chat_id, intent: dict) -> None:
        s = self._movie_settings(st)
        query = (intent.get("query") or "").strip()
        if not query:
            data = {**(st.data or {}), "chat_id": chat_id}
            data.pop("ai_pending", None)
            await self._set_state(db, st, "ai_mode", data)
            await self._bot.send_message(
                chat_id, "Which movie? Send the title, for example:\n"
                         "<code>make a movie clip of Interstellar 10-15 min</code>")
            return
        lo = int(intent.get("min_len") or s["min"])
        hi = int(intent.get("max_len") or s["max"])
        lo = max(3, min(900, lo))
        hi = max(lo, min(900, hi))
        clips = int(intent.get("count") or s["clips"])
        clips = max(1, min(10, clips))
        overrides = {"clips": clips, "min": lo, "max": hi,
                     "strategy": "sequential", "sequence_mode": True,
                     "movie_reels": s["movie_reels"],
                     "movie_auto_upload": s["movie_auto_upload"],
                     "reel_seconds": s["reel_seconds"]}
        plan = {"kind": "movie_search", "query": query,
                "overrides": overrides}
        length = (f"{lo // 60}-{hi // 60} min" if lo >= 60
                  else f"{lo}-{hi}s")
        lines = [
            "<b>Confirm movie plan</b>",
            f"Movie: <b>{html.escape(query)}</b>",
            f"Full parts now: {clips}",
            f"Length: {length} each",
            "Mode: sequential (saves the movie position)",
            "Each part: upload first, then one reel with the full-video link",
            f"Full-video end card: {'yes' if s['fullurl'] else 'auto from upload'}",
            "",
            "Search this movie and start?",
        ]
        if intent.get("via") == "planner":
            lines.insert(1, "<i>Interpreted from your request</i>")
        await self._ai_send_plan(db, st, chat_id, plan, "\n".join(lines))

    async def _ai_plan_continue(self, db, st, uid: int, chat_id, intent: dict) -> None:
        seq = await series_uc.latest_sequence(db, str(uid), intent.get("query", ""))
        if seq is None:
            data = {**(st.data or {}), "chat_id": chat_id}
            data.pop("ai_pending", None)
            await self._set_state(db, st, "ai_mode", data)
            await self._bot.send_message(
                chat_id, "No saved movie sequence yet. Start one with "
                         "<code>make a movie clip of &lt;movie&gt;</code>.")
            return
        if seq.status == "completed" or (
                seq.duration and seq.next_start >= seq.duration - 1):
            data = {**(st.data or {}), "chat_id": chat_id}
            data.pop("ai_pending", None)
            await self._set_state(db, st, "ai_mode", data)
            await self._bot.send_message(
                chat_id, f"<b>{html.escape(seq.movie_title or seq.series_key)}</b> "
                         "is already finished. Start a new series key or movie.")
            return
        info = series_uc.sequence_info(seq)
        count = max(1, min(10, int(intent.get("count") or 1)))
        plan = {"kind": "movie_continue", "sequence_id": seq.id,
                "series_key": seq.series_key, "count": count}
        next_line = (
            "Next: 1 full part (10-15 min), uploaded, then 1 reel"
            if count == 1 else
            f"Next: {count} full parts (10-15 min each), uploaded, then {count} reels"
        )
        lines = [
            "<b>Confirm continue plan</b>",
            f"Movie: <b>{html.escape(seq.movie_title or seq.series_key)}</b>",
            f"Saved position: {info['next_start']:.0f}s / {info['duration']:.0f}s "
            f"({info['percent']}%)",
            f"Parts done: {info['clips_done']}",
            next_line,
            "",
            "Continue from the saved position?",
        ]
        if intent.get("via") == "planner":
            lines.insert(1, "<i>Interpreted from your request</i>")
        await self._ai_send_plan(db, st, chat_id, plan, "\n".join(lines))

    async def _ai_send_plan(self, db, st, chat_id, plan: dict, text: str) -> None:
        plan["id"] = uuid.uuid4().hex[:10]
        data = {**(st.data or {}), "chat_id": chat_id, "ai_pending": plan}
        await self._set_state(db, st, "ai_mode", data)
        kb = _kb([
            [_btn("✅ Yes, do it", f"aiconfirm:{plan['id']}")],
            *([[_btn("🎲 Another angle", f"rang:{plan['id']}")]]
              if plan.get("kind") == "faceless" and plan.get("angle") else []),
            [_btn("✖ Cancel", f"aicancel:{plan['id']}")],
        ])
        await self._bot.send_message(chat_id, text, reply_markup=kb)

    async def _ai_text_confirm(self, db, st, uid: int, chat_id) -> None:
        data = st.data or {}
        reel = data.get("reel_pending")
        if reel:
            await self._handle_reel_plan(db, uid, chat_id, "", reel["id"])
            return
        plan = data.get("ai_pending")
        if not plan:
            await self._bot.send_message(chat_id, "There is no pending plan.")
            return
        await self._execute_ai_plan(db, st, uid, chat_id, plan)

    async def _ai_cancel_pending(self, db, st, chat_id) -> None:
        data = dict(st.data or {})
        removed = data.pop("ai_pending", None)
        if data.pop("reel_pending", None) is not None:
            removed = True
        if removed is None:
            await self._bot.send_message(chat_id, "No pending plan to cancel.")
            return
        await self._set_state(db, st, "ai_mode", data)
        await self._bot.send_message(chat_id, "AI plan cancelled.")

    async def _execute_ai_plan(self, db, st, uid: int, chat_id, plan: dict) -> None:
        data = dict(st.data or {})
        data.pop("ai_pending", None)
        await self._set_state(db, st, "ai_mode", data)
        kind = plan.get("kind")
        if kind == "faceless":
            await self._start_faceless(
                db, uid, chat_id, plan.get("topic", ""),
                plan.get("full_url", ""), plan.get("outro", ""),
                language=plan.get("language", "hi"),
                niche=plan.get("niche", ""),
                scenes=int(plan.get("scenes") or 4),
                seconds=int(plan.get("seconds") or 24),
                feedback=plan.get("feedback", ""),
                angle=plan.get("angle"))
            return
        if kind == "movie_search":
            await self._search(db, st, uid, chat_id, plan.get("query", ""),
                               overrides=plan.get("overrides"))
            return
        if kind == "movie_continue":
            await self._continue_sequence(
                db, st, uid, chat_id, plan.get("sequence_id", ""),
                count=int(plan.get("count") or 1))
            return
        await self._bot.send_message(chat_id, "That plan expired. Ask again.")

    async def _continue_sequence(self, db, st, uid: int, chat_id,
                                 sequence_id: str, count: int = 1) -> None:
        seq = await series_uc.get_sequence(db, sequence_id)
        if seq is None or seq.user_id != str(uid):
            await self._bot.send_message(chat_id, "That saved sequence expired.")
            return
        if not seq.source_id:
            await self._bot.send_message(chat_id, "The saved movie file is missing.")
            return
        if seq.status == "completed" or (
                seq.duration and seq.next_start >= seq.duration - 1):
            await self._bot.send_message(chat_id, "This movie is already finished.")
            return
        count = max(1, min(10, int(count or 1)))
        s = self._movie_settings(st)
        clip_len = max(3, min(900, int(seq.clip_len or 750)))
        full_url = seq.full_url or s["fullurl"]
        settings = {**s, "clips": count, "min": clip_len, "max": clip_len,
                    "strategy": "sequential", "sequence_mode": True,
                    "fullurl": full_url}
        wf = await self._workflow.create_job(
            db, user_id=str(uid), movie_title=seq.movie_title or seq.series_key,
            source_id=seq.source_id, master_video_id=seq.source_id,
            platform=s["platform"], series_key=seq.series_key,
            full_url=full_url,
            payload={"settings": settings, "chat_id": chat_id,
                     "query": seq.movie_title or seq.series_key,
                     "sequence_mode": True},
            state="QUEUED")
        await self._set_state(db, st, "processing",
                              {**(st.data or {}), "workflow_job_id": wf.id,
                               "chat_id": chat_id})
        # Start the worker before messaging: a Telegram send failure must not
        # strand the job in QUEUED.
        self._spawn(self._run_pipeline(wf.id))
        await self._bot.send_message(
            chat_id, f"Continuing <b>{html.escape(seq.movie_title or seq.series_key)}</b> "
                     f"from {seq.next_start:.0f}s ({count} full part(s)).\n"
                     f"Queued <code>{wf.id}</code>.")

    async def _ai_unsupported(self, db, st, uid: int, chat_id, text: str) -> None:
        data = dict(st.data or {})
        rows = list(data.get("ai_requests") or [])
        rows.append({"text": (text or "")[:300],
                     "at": datetime.utcnow().isoformat(timespec="seconds")})
        data["ai_requests"] = rows[-20:]
        await self._set_state(db, st, "ai_mode", data)
        await self._bot.send_message(
            chat_id, "I do not have that action yet. I recorded it as an "
                     "advanced-version request.\n\nTry: <code>generate a hindi "
                     "motivation reel</code>, <code>make a movie clip of "
                     "Interstellar 10-15 min</code>, or <code>continue the "
                     "movie</code>.\nUse /ai requests to see saved requests.")

    async def _ai_show_requests(self, st, chat_id) -> None:
        rows = list((st.data or {}).get("ai_requests") or [])
        if not rows:
            await self._bot.send_message(chat_id, "No advanced requests recorded yet.")
            return
        lines = ["<b>Advanced requests</b>"]
        for i, row in enumerate(rows[-8:], 1):
            lines.append(f"{i}. {html.escape(str(row.get('text') or ''))[:180]}")
        await self._bot.send_message(chat_id, "\n".join(lines))

    async def _ai_trending(self, db, st, uid: int, chat_id) -> None:
        await self._bot.send_chat_action(chat_id, "typing")
        try:
            from app.application.usecases.trending import SearchTrendingUseCase
            from app.core.cache import build_cache
            from app.infrastructure.movies.tmdb import build_tmdb
            from app.infrastructure.movies.youtube_trend import build_youtube

            items, origin = await SearchTrendingUseCase(
                build_tmdb(), build_youtube(), build_cache()
            ).execute(region="IN", limit=14)
        except Exception as exc:
            await self._bot.send_message(
                chat_id, f"Trending lookup failed: {str(exc)[:300]}")
            return
        items = [it for it in items if it.kind in ("movie", "tv")][:8]
        if not items:
            await self._bot.send_message(
                chat_id, "No trending movies found. Check TMDB_API_KEY.")
            return
        rows, cands, lines = [], [], ["<b>Trending movies (TMDB)</b>"]
        for i, it in enumerate(items):
            year = f" ({it.year})" if it.year else ""
            kind = "TV" if it.kind == "tv" else "Movie"
            lines.append(f"{i + 1}. {it.title}{year} — {kind}")
            rows.append([_btn(f"{i + 1}. {it.title}", f"aip:{i}")])
            cands.append({"title": it.title, "year": it.year, "kind": it.kind})
        data = {**(st.data or {}), "chat_id": chat_id,
                "ai_candidates": cands}
        await self._set_state(db, st, "ai_suggestions", data)
        source = "cache" if origin == "cache" else "live"
        lines.append(f"\n<i>{source}</i> · Tap a title to search the source.")
        await self._bot.send_message(chat_id, "\n".join(lines),
                                     reply_markup=_kb(rows))

    async def _ai_pick(self, db, st, uid: int, chat_id, idx: int) -> None:
        cands = (st.data or {}).get("ai_candidates") or []
        if idx < 0 or idx >= len(cands):
            await self._bot.send_message(chat_id, "That suggestion expired.")
            return
        c = cands[idx]
        query = f"{c.get('title', '')} {c.get('year', '')}".strip()
        await self._search(db, st, uid, chat_id, query)

    async def _ai_chat(self, db, st, uid: int, chat_id, prompt: str) -> None:
        """Optional tiny LLM fallback; known intents never reach this path."""
        from app.infrastructure.ai.script_writer import agent_chat

        system = ("You are Hope, a concise movie/reel assistant. Reply in "
                  "under 70 words. For actions tell the user to say: "
                  "'generate a Hindi motivation reel', 'make a movie clip of "
                  "<movie> 10-15 min', 'continue the movie', 'status', or "
                  "'trending' in AI mode.")
        try:
            answer, _provider, _err = await agent_chat(
                prompt, self._settings, system=system, max_tokens=160)
            if not answer:
                raise RuntimeError(_err or "no agent LLM")
            await self._bot.send_message(chat_id, answer[:3500])
        except Exception:
            await self._bot.send_message(chat_id, AI_HELP)

    # ---------------------------------------------------------------- search
    async def _search(self, db, st, uid: int, chat_id, query: str,
                      overrides: dict | None = None) -> None:
        await self._bot.send_chat_action(chat_id, "typing")
        try:
            job = await self._friend.search(
                db, query, self._settings.FRIEND_BOT_USERNAME, str(uid))
        except Exception as exc:
            await self._bot.send_message(chat_id, f"Search failed: {exc}")
            return
        options = (job.result or {}).get("options", [])
        if not options:
            await self._bot.send_message(
                chat_id, (job.result or {}).get("note") or "No results. Try another name.")
            return
        rows = []
        for i, opt in enumerate(options[:8]):
            label = (opt.get("label") or f"Result {i + 1}").replace("\n", " ")
            rows.append([_btn(f"{i + 1}. {label}", f"pick:{job.id}:{i}")])
        data = {**(st.data or {}), "chat_id": chat_id,
                "search_job_id": job.id, "query": query}
        data.pop("search_overrides", None)
        if overrides:
            data["search_overrides"] = dict(overrides)
        await self._set_state(db, st, "awaiting_pick", data)
        await self._bot.send_message(
            chat_id, f"<b>Results for</b> {query}\nTap one to confirm:",
            reply_markup=_kb(rows))

    async def _handle_ai_confirm(self, db, uid: int, chat_id, cb_id,
                                 plan_id: str) -> None:
        st = await self._state(db, uid)
        plan = (st.data or {}).get("ai_pending") or {}
        if not plan or plan.get("id") != plan_id:
            await self._bot.answer_callback_query(cb_id, "Plan expired")
            return
        await self._bot.answer_callback_query(cb_id, "Starting…")
        await self._execute_ai_plan(db, st, uid, chat_id, plan)

    async def _handle_ai_cancel(self, db, uid: int, chat_id, cb_id,
                                plan_id: str) -> None:
        st = await self._state(db, uid)
        plan = (st.data or {}).get("ai_pending") or {}
        if not plan or plan.get("id") != plan_id:
            await self._bot.answer_callback_query(cb_id, "Plan expired")
            return
        await self._bot.answer_callback_query(cb_id, "Cancelled")
        await self._ai_cancel_pending(db, st, chat_id)

    async def _handle_reel_plan(self, db, uid: int, chat_id, cb_id,
                                plan_id: str) -> None:
        st = await self._state(db, uid)
        plan = (st.data or {}).get("reel_pending") or {}
        if not plan or plan.get("id") != plan_id:
            if cb_id:
                await self._bot.answer_callback_query(cb_id, "Plan expired")
            return
        data = dict(st.data or {})
        data.pop("reel_pending", None)
        await self._set_state(db, st, "idle", data)
        if cb_id:
            await self._bot.answer_callback_query(cb_id, "Starting…")
        await self._start_faceless(
            db, uid, chat_id, plan.get("topic", ""),
            plan.get("full_url", ""), plan.get("outro", ""),
            language=plan.get("language", "hi"),
            niche=plan.get("niche", ""),
            scenes=int(plan.get("scenes") or 4),
            seconds=int(plan.get("seconds") or 24),
            feedback=plan.get("feedback", ""),
            angle=plan.get("angle"))

    async def _handle_reel_reroll(self, db, uid: int, chat_id, cb_id,
                                  plan_id: str) -> None:
        st = await self._state(db, uid)
        data = st.data or {}
        plan = data.get("reel_pending") or data.get("ai_pending") or {}
        if not plan or plan.get("id") != plan_id:
            await self._bot.answer_callback_query(cb_id, "Plan expired")
            return
        if plan.get("kind") not in ("reel", "faceless"):
            await self._bot.answer_callback_query(cb_id, "Not a reel plan")
            return
        old = (plan.get("angle") or {}).get("id")
        await self._bot.answer_callback_query(cb_id, "New angle")
        await self._send_reel_plan(
            db, st, uid, chat_id, plan.get("topic", ""),
            language=plan.get("language", "hi"),
            exclude={old} if old else set(),
            trending=bool(plan.get("trending")),
            feedback=plan.get("feedback", ""))

    # -------------------------------------------------------------- callbacks
    async def _on_callback(self, db, cb: dict) -> None:
        user = cb.get("from") or {}
        uid = int(user.get("id") or 0)
        data = (cb.get("data") or "").strip()
        cb_id = cb.get("id")
        chat_id = ((cb.get("message") or {}).get("chat") or {}).get("id") or uid
        if not uid or not self.authorized(uid):
            await self._bot.answer_callback_query(cb_id, "Unauthorized")
            return
        parts = data.split(":")
        action = parts[0] if parts else ""
        try:
            if action == "menu" and len(parts) == 2:
                await self._bot.answer_callback_query(cb_id)
                await self._on_menu(db, uid, chat_id, parts[1])
            elif action == "pick" and len(parts) >= 3:
                await self._bot.answer_callback_query(cb_id)
                await self._confirm(db, uid, chat_id, parts[1], int(parts[2]))
            elif action == "confirm" and len(parts) >= 3:
                await self._bot.answer_callback_query(cb_id, "Starting…")
                await self._start_job(db, uid, chat_id, parts[1], int(parts[2]))
            elif action == "cancelpick":
                await self._bot.answer_callback_query(cb_id, "Cancelled")
                await self._bot.send_message(chat_id, "Cancelled.")
            elif action == "apv" and len(parts) == 2:
                await self._handle_approve(db, uid, chat_id, cb_id, parts[1])
            elif action == "rej" and len(parts) == 2:
                await self._handle_reject(db, uid, chat_id, cb_id, parts[1])
            elif action == "aip" and len(parts) == 2:
                await self._bot.answer_callback_query(cb_id)
                st = await self._state(db, uid)
                await self._ai_pick(db, st, uid, chat_id, int(parts[1]))
            elif action == "aiconfirm" and len(parts) == 2:
                await self._handle_ai_confirm(db, uid, chat_id, cb_id, parts[1])
            elif action == "aicancel" and len(parts) == 2:
                await self._handle_ai_cancel(db, uid, chat_id, cb_id, parts[1])
            elif action == "rplan" and len(parts) == 2:
                await self._handle_reel_plan(db, uid, chat_id, cb_id, parts[1])
            elif action == "rang" and len(parts) == 2:
                await self._handle_reel_reroll(db, uid, chat_id, cb_id, parts[1])
            elif action == "skp" and len(parts) == 2:
                await self._handle_skip(db, uid, chat_id, cb_id, parts[1])
            elif action == "edt" and len(parts) == 2:
                await self._handle_edit_prompt(db, uid, chat_id, cb_id, parts[1])
            elif action == "reg" and len(parts) == 2:
                await self._handle_regenerate(db, uid, chat_id, cb_id, parts[1])
            elif action == "reb" and len(parts) == 2:
                await self._handle_rebuild(db, uid, chat_id, cb_id, parts[1])
            else:
                await self._bot.answer_callback_query(cb_id, "Unknown action")
        except Exception as exc:
            await self._bot.answer_callback_query(cb_id, str(exc)[:180])
            await self._bot.send_message(chat_id, f"Action failed: {str(exc)[:500]}")

    async def _confirm(self, db, uid: int, chat_id, job_id: str, idx: int) -> None:
        job = (await db.execute(select(Job).where(Job.id == job_id))).scalars().first()
        if job is None or job.user_id != str(uid):
            await self._bot.send_message(chat_id, "That selection expired.")
            return
        opts = (job.result or {}).get("options", [])
        if idx < 0 or idx >= len(opts):
            await self._bot.send_message(chat_id, "Invalid selection.")
            return
        opt = opts[idx]
        label = (opt.get("label") or "Unknown").replace("\n", " ")[:200]
        await self._bot.send_message(
            chat_id, f"<b>Selected</b>\n{label}\n\nStart processing?",
            reply_markup=_kb([
                [_btn("✅ Start processing", f"confirm:{job_id}:{idx}")],
                [_btn("✖ Cancel", f"cancelpick:{job_id}")],
            ]))

    async def _start_job(self, db, uid: int, chat_id, job_id: str, idx: int) -> None:
        job = (await db.execute(select(Job).where(Job.id == job_id))).scalars().first()
        if job is None or job.user_id != str(uid):
            await self._bot.send_message(chat_id, "That selection expired.")
            return
        opts = (job.result or {}).get("options", [])
        if idx < 0 or idx >= len(opts):
            await self._bot.send_message(chat_id, "Invalid selection.")
            return
        opt = opts[idx]
        st = await self._state(db, uid)
        last = (st.data or {}).get("last_started") or {}
        if (last.get("friend_job_id") == job_id
                and last.get("option_key") == opt.get("key")):
            prior = await self._workflow.get(db, last.get("workflow_job_id", ""))
            if prior is not None and prior.state not in (
                    "COMPLETED", "FAILED", "CANCELLED"):
                await self._bot.send_message(
                    chat_id, f"Already queued: <code>{prior.id}</code> "
                             f"({prior.state}). Use /status.")
                return
        s = self._movie_settings(st)
        overrides = (st.data or {}).get("search_overrides") or {}
        for key in ("clips", "min", "max", "strategy", "sequence_mode",
                    "fullurl", "movie_reels", "movie_auto_upload",
                    "reel_seconds"):
            if key in overrides:
                s[key] = overrides[key]
        movie_title = (opt.get("label") or "")[:512]
        series_key = (s["series"] or series_uc.clean_key(movie_title)
                      or f"job-{job_id[:8]}")
        wf = await self._workflow.create_job(
            db, user_id=str(uid), movie_title=movie_title,
            platform=s["platform"], series_key=series_key, full_url=s["fullurl"],
            payload={"friend_job_id": job_id, "option_key": opt.get("key", ""),
                     "settings": s, "chat_id": chat_id, "query": job.payload.get("query", "")},
            state="QUEUED")
        next_data = {**(st.data or {}), "workflow_job_id": wf.id,
                     "chat_id": chat_id,
                     "last_started": {"friend_job_id": job_id,
                                      "option_key": opt.get("key", ""),
                                      "workflow_job_id": wf.id}}
        next_data.pop("search_overrides", None)
        await self._set_state(db, st, "processing", next_data)
        self._spawn(self._run_pipeline(wf.id))
        await self._bot.send_message(
            chat_id, f"Queued <code>{wf.id}</code>.\nDownloading and clipping now…")

    # --------------------------------------------------------------- pipeline
    async def _wf_heartbeat(self, job_id: str, stop: asyncio.Event) -> None:
        """Keep long cuts/uploads from being reaped as stale workers."""
        while not stop.is_set():
            try:
                await asyncio.wait_for(stop.wait(), timeout=60)
                return
            except asyncio.TimeoutError:
                pass
            try:
                async with self._session_factory() as hb:
                    row = await self._workflow.get(hb, job_id)
                    if row is not None and row.state in (
                            "DOWNLOADING", "PROCESSING", "PUBLISHING"):
                        row.updated_at = datetime.utcnow()
                        await hb.commit()
            except Exception:
                pass

    async def _run_pipeline(self, job_id: str) -> None:
        async with self._session_factory() as db:
            job = await self._workflow.get(db, job_id)
            if job is None or job.state not in ("QUEUED", "FAILED"):
                return
            chat_id = (job.payload or {}).get("chat_id") or job.user_id
            stop = asyncio.Event()
            heartbeat = asyncio.create_task(self._wf_heartbeat(job.id, stop))
            try:
                await self._workflow.set_state(db, job, "DOWNLOADING",
                                               reason="pipeline started")
                await self._bot.send_message(chat_id, "⬇️ Preparing the movie…")
                source_id = job.source_id
                if not source_id:
                    fetch_job_id = (job.payload or {}).get("friend_job_id", "")
                    option_key = (job.payload or {}).get("option_key", "")
                    fetch_job = await self._friend.select(db, fetch_job_id, option_key)
                    source_id = (fetch_job.result or {}).get("source_id", "")
                    if not source_id:
                        raise RuntimeError("download finished without a source")
                    job.source_id = source_id
                    job.master_video_id = source_id
                    job.updated_at = datetime.utcnow()
                    await db.commit()
                await self._workflow.set_state(db, job, "PROCESSING",
                                               reason="clipping")
                s = (job.payload or {}).get("settings") or {}
                count = int(s.get("clips") or self._settings.MOVIE_CLIP_COUNT)
                min_len = int(s.get("min") or self._settings.MOVIE_CLIP_MIN)
                max_len = int(s.get("max") or self._settings.MOVIE_CLIP_MAX)
                lang = s.get("lang", self._settings.DEFAULT_SUBTITLE_LANG)
                subtitles = bool(s.get("subtitles", True))
                outro = s.get("fulltext_outro",
                              "WATCH FULL VIDEO: LINK IN CAPTION")
                sequence_mode = bool(s.get("sequence_mode"))
                # Movie parts are 10-15 minutes. Never auto-upload a short
                # clip just because the movie-reel toggle is on.
                movie_reels = bool(s.get(
                    "movie_reels", self._settings.MOVIE_REELS_ENABLED)
                ) and min_len >= 60
                await self._bot.send_message(
                    chat_id,
                    (f"✂️ Cutting {count} full part(s) of "
                     f"{min_len // 60}-{max_len // 60} min…"
                     if movie_reels and min_len >= 60
                     else "✂️ Detecting scenes and cutting clips…"))
                seq = None
                start_at = 0.0
                if sequence_mode:
                    series_key = job.series_key or series_uc.clean_key(
                        job.movie_title or "")
                    if not series_key:
                        raise RuntimeError("movie sequence has no series key")
                    seq = await series_uc.get_or_create_sequence(
                        db, user_id=job.user_id, series_key=series_key,
                        movie_title=job.movie_title, source_id=source_id,
                        full_url=job.full_url,
                        clip_len=(min_len + max_len) / 2)
                    start_at = float(seq.next_start or 0)
                    if seq.duration and start_at >= seq.duration - 1:
                        raise RuntimeError("this movie sequence is already complete")
                    if start_at:
                        await self._bot.send_message(
                            chat_id, f"▶️ Resuming at {start_at:.0f}s.")
                clip_job = await self._clips.generate(
                    db, master_video_id=source_id, count=count,
                    min_len=min_len, max_len=max_len, ratio="9:16",
                    strategy=s.get("strategy", "viral_hook"), thumbnail_text="",
                    # Long full parts stay clean; reels get captions later.
                    subtitles=bool(subtitles and not movie_reels),
                    subtitle_lang=lang,
                    outro_text="" if movie_reels else outro,
                    feedback=s.get("feedback", ""),
                    start_at=start_at,
                    # Long full parts are auto-approved only at upload time;
                    # they must not appear in the one-by-one reel review.
                    ensure_approval=not movie_reels,
                    require_audible=True,
                    user_id=job.user_id)
                clip_ids = (clip_job.result or {}).get("clip_ids", [])
                if not clip_ids:
                    raise RuntimeError(clip_job.error or "no clips generated")
                if seq is not None:
                    info = clip_job.result or {}
                    wins = info.get("windows") or []
                    advanced = max([start_at] + [float(w.get("end") or 0)
                                                 for w in wins])
                    total = float(info.get("duration") or seq.duration or 0)
                    done = bool(total and advanced >= total - 1)
                    seq = await series_uc.update_sequence(
                        db, seq, next_start=advanced, duration=total,
                        clips_done=int(seq.clips_done or 0) + len(clip_ids),
                        status="completed" if done else "in_progress")
                    job.result = {**(job.result or {}),
                                  "sequence": series_uc.sequence_info(seq)}
                    await db.commit()
                    pct = series_uc.sequence_info(seq)["percent"]
                    await self._bot.send_message(
                        chat_id, f"📍 Sequence saved: {advanced:.0f}s / "
                                 f"{total:.0f}s ({pct}%). "
                                 + ("Movie complete." if done else
                                    "Use /ai continue for the next part."))
                if movie_reels:
                    reel_ids = await self._run_movie_reels(
                        db, job, clip_ids, s, chat_id)
                    if not reel_ids:
                        raise RuntimeError(
                            "no reels were created; check the full-part uploads")
                    job.result = {
                        **(job.result or {}), "mode": "movie_reels",
                        "parts": await self._movie_parts.counts(db, job.id)}
                    await db.commit()
                else:
                    for i, cid in enumerate(clip_ids):
                        try:
                            await self._pack.package_clip(
                                db, cid, job.platform, full_url=job.full_url,
                                series=job.series_key, part=0)
                        except Exception:
                            pass  # packaging failure must not lose the clip
                        await self._approval.ensure(db, cid, job.id, i,
                                                    state="AWAITING_APPROVAL")
                await self._workflow.set_state(db, job, "CLIPS_GENERATED",
                                               reason=f"{len(clip_ids)} clips")
                await self._workflow.set_state(db, job, "AWAITING_CLIP_APPROVAL",
                                               reason="waiting for review")
                counts = await self._movie_parts.counts(db, job.id)
                await self._bot.send_message(
                    chat_id,
                    (f"🎬 {counts['long_uploaded']}/{counts['total']} full "
                     f"part(s) uploaded, {counts['reels_ready']} reel(s) ready. "
                     "Review one by one."
                     if movie_reels else
                     f"🎬 {len(clip_ids)} clip(s) ready. Review one by one."))
                await self._send_next(db, job)
            except Exception as exc:
                msg = str(exc)[:800]
                # The failure may be the DB connection itself (long ffmpeg
                # cuts can outlive an idle TCP link). Persist FAILED through
                # a fresh session instead of the possibly-broken one so the
                # job never sits in PROCESSING until the stale sweep.
                try:
                    async with self._session_factory() as fdb:
                        fresh = await self._workflow.get(fdb, job.id)
                        if fresh is not None:
                            await self._workflow.set_state(
                                fdb, fresh, "FAILED", reason=msg, error=msg)
                except Exception:
                    pass
                try:
                    await self._bot.send_message(
                        chat_id, f"❌ Job failed: {msg}\n\nUse /retry to try again.")
                except Exception:
                    pass
            finally:
                stop.set()
                heartbeat.cancel()

    async def _run_movie_reels(self, db, job: WorkflowJob,
                               clip_ids: list[str], s: dict,
                               chat_id) -> list[str]:
        """Upload each 10-15 min part, then cut one reel with its URL."""
        from app.core.urls import absolute_url, watch_full_lines

        parts_uc = self._movie_parts
        total = len(clip_ids)
        reel_seconds = max(15, min(90, int(
            s.get("reel_seconds", self._settings.MOVIE_REEL_SECONDS))))
        auto_upload = bool(s.get(
            "movie_auto_upload", self._settings.MOVIE_AUTO_UPLOAD))
        subtitles = bool(s.get("subtitles", True))
        lang = s.get("lang", self._settings.DEFAULT_SUBTITLE_LANG)
        reel_ids: list[str] = []
        # Reserve every part number and create all progress rows first, so
        # /status can show "0/3 uploaded" instead of a growing denominator.
        prepared: list[tuple[int, str, int, object]] = []
        for i, cid in enumerate(clip_ids):
            clip = (await db.execute(
                select(Clip).where(Clip.id == cid))).scalars().first()
            if clip is None:
                continue
            # Keep the long clip reachable while retention runs between
            # upload and reel creation.
            try:
                await self._pack.package_clip(
                    db, cid, job.platform, full_url="",
                    series=job.series_key, series_label="Full Clip")
            except Exception:
                pass
            part = await series_uc.part_for(db, cid) or (i + 1)
            row = await parts_uc.create(
                db, workflow_job_id=job.id, user_id=job.user_id,
                series_key=job.series_key, part=part, long_clip_id=cid)
            # Do not reset a reel that already exists: this method doubles as
            # the resume path after an interrupted upload.
            if not row.reel_clip_id:
                await parts_uc.update(db, row, reel_status="pending")
            prepared.append((i, cid, part, row))
        total = len(prepared) or total

        for i, cid, part, row in prepared:
            long_url = absolute_url(row.long_url) if row.long_url else ""
            if not long_url:
                long_url = absolute_url(job.full_url)

            # Skip work already completed in an earlier attempt.
            if row.reel_clip_id and row.reel_status in (
                    "awaiting_approval", "approved", "published"):
                reel_ids.append(row.reel_clip_id)
                continue

            if auto_upload and not (row.long_status == "uploaded"
                                    and row.long_url):
                await parts_uc.update(db, row, long_status="uploading",
                                      long_error="")
                await self._bot.send_message(
                    chat_id, f"⬆️ Uploading full part {i + 1}/{total} "
                             f"(Part {part:02d})…")
                try:
                    long_url = await self._upload_full_part(
                        db, job, cid, i, chat_id)
                except Exception as exc:
                    err = str(exc)[:500]
                    await parts_uc.update(
                        db, row, long_status="failed", long_error=err,
                        reel_status="failed", reel_error=err)
                    # Keep the long clip retryable: its queued upload may still
                    # succeed later and /retry must be able to pick it up.
                    try:
                        await self._approval.mark_upload_failed(db, cid, err)
                    except Exception:
                        pass
                    await self._bot.send_message(
                        chat_id, f"❌ Full part {part:02d} upload failed: "
                                 f"{err[:300]}\nSkipping its reel.")
                    continue
                await series_uc.set_full_url(db, cid, long_url)
                await parts_uc.update(
                    db, row, long_status="uploaded", long_url=long_url)
                await self._bot.send_message(
                    chat_id, f"✅ Full part {part:02d} uploaded:\n{long_url}")
            elif not auto_upload and row.long_status != "uploaded":
                await parts_uc.update(db, row, long_status="skipped")

            await self._bot.send_message(
                chat_id, f"🎞️ Cutting reel {i + 1}/{total} from "
                         f"Part {part:02d}…")
            try:
                lines = watch_full_lines(long_url) if long_url else None
                movie_label = job.movie_title or job.series_key or "Movie"
                # Pick the loudest 35s of the part (action/shouting/music)
                # instead of the opening frames, then stamp a 2-second
                # scroll-stopper so the reel cover earns the tap.
                reel_job = await self._clips.generate(
                    db, master_video_id=cid, count=1,
                    min_len=reel_seconds, max_len=reel_seconds,
                    ratio="9:16", strategy="energy",
                    thumbnail_text=f"PART {part:02d} | FULL VIDEO IN CAPTION",
                    thumbnail_style="yellow_outline",
                    hook_text=f"PART {part:02d} | WAIT FOR THE END",
                    subtitles=subtitles, subtitle_lang=lang,
                    outro_text="", feedback=s.get("feedback", ""),
                    end_card_lines=lines,
                    end_card_seconds=float(
                        self._settings.MOVIE_REEL_END_CARD_SECONDS),
                    context=job.movie_title or job.series_key or "",
                    require_audible=True,
                    user_id=job.user_id)
                new_ids = (reel_job.result or {}).get("clip_ids", [])
                if not new_ids:
                    raise RuntimeError(reel_job.error or "no reel generated")
                rid = new_ids[0]
                reel = (await db.execute(
                    select(Clip).where(Clip.id == rid))).scalars().first()
                if reel is not None:
                    # Give the packager real content context; otherwise it
                    # only sees "Clip 1 — energy-hook" and writes generic copy.
                    reel.title = (f"{movie_label} — Part {part:02d} "
                                  "(Movie Reel)")
                    await db.commit()
                try:
                    await self._pack.package_clip(
                        db, rid, job.platform, full_url=long_url,
                        series="", part=0)
                except Exception:
                    pass
                reel = (await db.execute(
                    select(Clip).where(Clip.id == rid))).scalars().first()
                if reel is not None:
                    reel.description = (
                        f"{movie_label} - Part {part:02d} (Reel)\n\n"
                        f"{reel.description}"
                    )[:2000]
                    await db.commit()
                await self._approval.ensure(db, rid, job.id, i,
                                            state="AWAITING_APPROVAL")
                await parts_uc.update(
                    db, row, reel_clip_id=rid,
                    reel_status="awaiting_approval", reel_error="")
                reel_ids.append(rid)
                job.result = {
                    **(job.result or {}), "mode": "movie_reels",
                    "parts": await parts_uc.counts(db, job.id)}
                await db.commit()
            except Exception as exc:
                err = str(exc)[:500]
                await parts_uc.update(
                    db, row, reel_status="failed", reel_error=err)
                await self._bot.send_message(
                    chat_id, f"❌ Reel for Part {part:02d} failed: "
                             f"{err[:300]}")
        return reel_ids

    async def _resume_movie_job(self, job_id: str) -> None:
        """Retry uploads/reels for an already-cut movie, without re-cutting."""
        try:
            async with self._session_factory() as db:
                job = await self._workflow.get(db, job_id)
                if job is None:
                    return
                chat_id = (job.payload or {}).get("chat_id") or job.user_id
                parts = await self._movie_parts.for_job(db, job.id)
                clip_ids = [p.long_clip_id for p in parts if p.long_clip_id]
                if not clip_ids:
                    raise RuntimeError("no movie parts to resume")
                await self._workflow.set_state(
                    db, job, "QUEUED", reason="resume movie uploads", error="")
                await self._workflow.set_state(
                    db, job, "PROCESSING", reason="resume movie parts")
                s = dict((job.payload or {}).get("settings") or {})
                await self._bot.send_message(
                    chat_id, f"↩️ Resuming {len(clip_ids)} part(s): retrying "
                             "failed uploads and missing reels.")
                reel_ids = await self._run_movie_reels(
                    db, job, clip_ids, s, chat_id)
                job.result = {
                    **(job.result or {}), "mode": "movie_reels",
                    "parts": await self._movie_parts.counts(db, job.id)}
                await db.commit()
                counts = await self._movie_parts.counts(db, job.id)
                if counts["reels_published"] + counts["reels_ready"] <= 0:
                    raise RuntimeError(
                        "no reels were created; check the full-part uploads")
                await self._workflow.set_state(
                    db, job, "CLIPS_GENERATED",
                    reason=f"{len(reel_ids)} reels resumed")
                await self._workflow.set_state(
                    db, job, "AWAITING_CLIP_APPROVAL",
                    reason="waiting for review")
                await self._bot.send_message(
                    chat_id,
                    f"🎬 {counts['long_uploaded']}/{counts['total']} full "
                    f"part(s) uploaded, {counts['reels_ready']} reel(s) ready. "
                    "Review one by one.")
                await self._send_next(db, job)
        except Exception as exc:
            msg = str(exc)[:800]
            try:
                async with self._session_factory() as fdb:
                    fresh = await self._workflow.get(fdb, job_id)
                    if fresh is not None:
                        await self._workflow.set_state(
                            fdb, fresh, "FAILED", reason=msg, error=msg)
            except Exception:
                pass
            try:
                async with self._session_factory() as fdb:
                    fresh = await self._workflow.get(fdb, job_id)
                    chat_id = ((fresh.payload or {}).get("chat_id")
                               if fresh is not None else "")
                if chat_id:
                    await self._bot.send_message(
                        chat_id, f"❌ Movie resume failed: {msg[:300]}\n\n"
                                 "Use /retry to try again.")
            except Exception:
                pass

    async def _unblock_stale_upload(self, db, clip_id: str,
                                    platform: str) -> None:
        """Clear leftovers from a failed/interrupted upload before a retry.

        The normal publish path refuses to retry an ``uploading``/``unknown``
        claim to avoid a duplicate post. This runs only for an explicit
        /retry of a movie part, where the previous attempt is known to have
        failed (413/400 or worker death) and the user asked for another try.
        """
        from app.application.usecases.publish import ACCOUNT, MAX_ATTEMPTS
        from app.infrastructure.db_models import PublishRecord, ScheduledPost

        stale = (await db.execute(select(ScheduledPost).where(
            ScheduledPost.clip_id == clip_id,
            ScheduledPost.platform == platform,
            ScheduledPost.status == "queued"))).scalars().all()
        for sp in stale:
            # A queued post that exhausted its attempts or carries a hard
            # error blocks schedule() forever without ever uploading.
            if sp.attempts >= MAX_ATTEMPTS or sp.error:
                sp.status = "dead"
                sp.updated_at = datetime.utcnow()
        rec = (await db.execute(select(PublishRecord).where(
            PublishRecord.clip_id == clip_id,
            PublishRecord.platform == platform,
            PublishRecord.account == ACCOUNT))).scalars().first()
        if rec is not None and rec.status in ("uploading", "unknown"):
            rec.status = "failed"
            rec.updated_at = datetime.utcnow()
        await db.commit()

    async def _upload_full_part(self, db, job: WorkflowJob, clip_id: str,
                                position: int, chat_id) -> str:
        """Auto-approve and upload one long part; return its public URL."""
        from app.application.usecases.workflow import (
            facebook_is_video, post_url)
        from app.core.urls import absolute_url

        approval = await self._approval.ensure(
            db, clip_id, job.id, position, state="APPROVED")
        if approval.state in ("AWAITING_APPROVAL", "GENERATED"):
            approval = await self._approval.approve(
                db, clip_id, "auto-full-part")
        elif approval.state in ("UPLOAD_FAILED", "PUBLISHING"):
            # A previous upload attempt failed (e.g. Facebook 413 on a large
            # part). Re-arm it so /retry can upload the same clip again.
            approval = await self._approval.retry_upload(db, clip_id)
        if approval.state not in ("APPROVED", "PUBLISHED"):
            raise RuntimeError(f"full clip is {approval.state}")
        if approval.published_url:
            return absolute_url(approval.published_url)
        await self._unblock_stale_upload(db, clip_id, job.platform)
        try:
            _, posts = await self._publish.schedule(
                db, clip_ids=[clip_id], platforms=[job.platform],
                dry_run=False, user_id=job.user_id)
        except Exception:
            # A prior attempt may have published it but crashed before the
            # URL was persisted; reuse that URL instead of failing the part.
            prior = await self._approval.get(db, clip_id)
            if prior is not None and prior.published_url:
                return absolute_url(prior.published_url)
            raise
        post = posts[0] if posts else None
        if post is None:
            raise RuntimeError("upload was not scheduled")
        for _ in range(3):
            await db.refresh(post)
            if post.status in ("done", "dead"):
                break
            await asyncio.sleep(4)
            await self._publish.process_due(
                db, now=datetime.utcnow() + timedelta(minutes=10),
                clip_ids=[clip_id])
        await db.refresh(post)
        if post.status != "done":
            raise RuntimeError(post.error or f"upload status {post.status}")
        clip = (await db.execute(
            select(Clip).where(Clip.id == clip_id))).scalars().first()
        duration = max(0.0, float(
            (clip.end or 0.0) - (clip.start or 0.0))) if clip else 0.0
        is_video = bool(job.platform == "facebook"
                        and facebook_is_video(duration))
        url = post_url(job.platform, post.external_post_id,
                       is_video=is_video)
        approval = await self._approval.get(db, clip_id)
        if approval is not None and approval.published_url:
            url = approval.published_url
        if not url:
            raise RuntimeError("upload succeeded without a public URL")
        return absolute_url(url)

    async def _send_next(self, db, job: WorkflowJob) -> None:
        pending = await self._approval.next_pending(db, job.id)
        if pending is None:
            counts = await self._approval.counts(db, job.id)
            if counts.get("APPROVED") or counts.get("PUBLISHING"):
                return  # a publish task is still running
            if job.state != "COMPLETED":
                parts = await self._movie_parts.counts(db, job.id)
                try:
                    await self._workflow.set_state(
                        db, job, "COMPLETED", reason="all clips handled",
                        result={"counts": counts, "movie_parts": parts})
                except Exception:
                    pass
                chat_id = (job.payload or {}).get("chat_id") or job.user_id
                summary = (f"Full parts uploaded: {parts['long_uploaded']}/"
                           f"{parts['total']}\nReels published: "
                           f"{parts['reels_published']}/{parts['total']}"
                           if parts["total"] else str(counts))
                await self._bot.send_message(
                    chat_id, f"✅ Job complete.\n{summary}")
            return
        try:
            await self._workflow.set_state(db, job, "AWAITING_CLIP_APPROVAL",
                                           reason="next clip")
        except Exception:
            pass
        await self._send_review(db, pending.clip_id)

    async def _send_review(self, db, clip_id: str) -> None:
        a = await self._approval.get(db, clip_id)
        if a is None or a.state != "AWAITING_APPROVAL":
            return
        clip = (await db.execute(
            select(Clip).where(Clip.id == clip_id))).scalars().first()
        if clip is None:
            return
        job = await self._workflow.get(db, a.workflow_job_id)
        if job is None:
            return
        chat_id = (job.payload or {}).get("chat_id") or job.user_id
        mp = await self._movie_parts.for_reel_clip(db, clip_id)
        if mp is not None:
            parts = await self._movie_parts.counts(db, job.id)
            total = parts["total"]
            part = mp.part
            label = f"Reel {mp.part}/{total} (Part {mp.part:02d})"
            if mp.long_url:
                label += f"\nFull: {mp.long_url}"
        else:
            total = await self._approval.total(db, job.id)
            part = await series_uc.part_for(db, clip_id)
            label = f"Clip {a.position + 1}/{total}"
        dur = max(0.0, (clip.end or 0) - (clip.start or 0))
        caption = (
            f"{job.movie_title or 'Clip'}\n"
            f"{label} | {dur:.0f}s | {job.platform}\n"
            f"Title: {clip.title or '-'}\n"
            f"{clip.description or ''}\n"
            f"#{clip.hashtags or ''}\n"
            f"Part: {part or '-'} | Status: {a.state}"
        )
        kind = (job.payload or {}).get("kind", "")
        if kind == "faceless":
            kb = _kb([
                [_btn("✅ Approve", f"apv:{clip_id}"),
                 _btn("❌ Reject", f"rej:{clip_id}")],
            ])
        else:
            kb = _kb([
                [_btn("✅ Approve", f"apv:{clip_id}"),
                 _btn("❌ Reject", f"rej:{clip_id}")],
                [_btn("✏️ Edit", f"edt:{clip_id}"),
                 _btn("🔄 Regenerate", f"reg:{clip_id}")],
                [_btn("⏭ Skip", f"skp:{clip_id}")],
            ])
        path = await self._media_path(clip.s3_url)
        if path:
            try:
                await self._bot.send_video(chat_id, path, caption[:1024], kb)
                return
            except Exception:
                pass
        await self._bot.send_message(chat_id, caption[:4000], reply_markup=kb)

    async def _media_path(self, s3_url: str) -> str:
        from pathlib import Path

        if (s3_url or "").startswith("/media/"):
            cand = Path(str(self._storage.local_dir)) / s3_url.split("/media/", 1)[1]
            return str(cand) if cand.is_file() else ""
        if (s3_url or "").startswith("http"):
            from app.infrastructure.clippers import ffmpeg_clipper

            try:
                return await ffmpeg_clipper.resolve_source_to_file(
                    s3_url, str(self._storage.local_dir))
            except Exception:
                return ""
        return ""

    async def _owned(self, db, clip_id: str, uid: int):
        a = await self._approval.get(db, clip_id)
        if a is None:
            raise ValueError("clip not found")
        job = await self._workflow.get(db, a.workflow_job_id)
        if job is None or job.user_id != str(uid):
            raise PermissionError("clip belongs to another user")
        return a, job

    # --------------------------------------------------------------- actions
    async def _handle_approve(self, db, uid, chat_id, cb_id, clip_id) -> None:
        a, job = await self._owned(db, clip_id, uid)
        if a.state == "PUBLISHED":
            await self._bot.answer_callback_query(cb_id, "Already published")
            return
        if a.state == "APPROVED":
            await self._bot.answer_callback_query(cb_id, "Already approved")
            return
        if a.state != "AWAITING_APPROVAL":
            await self._bot.answer_callback_query(cb_id, f"Cannot approve ({a.state})")
            return
        await self._approval.approve(db, clip_id, str(uid))
        try:
            await ReelIdeaUseCase().mark(
                db, job.id, "approved", clip_id=clip_id)
        except Exception:
            pass
        await self._bot.answer_callback_query(cb_id, "Approved — publishing")
        await self._bot.send_message(chat_id, f"✅ Approved. Uploading to {job.platform}…")
        self._spawn(self._publish_and_continue(job.id, clip_id))

    async def _publish_and_continue(self, job_id: str, clip_id: str) -> None:
        async with self._session_factory() as db:
            job = await self._workflow.get(db, job_id)
            if job is None:
                return
            chat_id = (job.payload or {}).get("chat_id") or job.user_id
            try:
                await self._workflow.set_state(db, job, "PUBLISHING",
                                               reason="approved clip")
            except Exception:
                pass
            try:
                _, posts = await self._publish.schedule(
                    db, clip_ids=[clip_id], platforms=[job.platform],
                    dry_run=False, user_id=job.user_id)
                post = posts[0] if posts else None
                if post is not None:
                    await db.refresh(post)
                    if post.status == "done":
                        try:
                            await ReelIdeaUseCase().mark(
                                db, job.id, "published", clip_id=clip_id)
                        except Exception:
                            pass
                        clip = (await db.execute(
                            select(Clip).where(Clip.id == clip_id))).scalars().first()
                        duration = max(0.0, float(
                            (clip.end or 0.0) - (clip.start or 0.0))) if clip else 0.0
                        url = post_url(
                            job.platform, post.external_post_id,
                            is_video=bool(job.platform == "facebook"
                                          and facebook_is_video(duration)))
                        await self._bot.send_message(
                            chat_id, f"✅ Published: {url}\n{post.external_post_id}")
                    elif post.status == "dead":
                        await self._bot.send_message(
                            chat_id, f"❌ Upload failed: {post.error[:400]}")
                    else:
                        await self._bot.send_message(
                            chat_id, f"⏳ Upload queued (retry): {post.error[:300]}")
            except Exception as exc:
                try:
                    await self._approval.mark_upload_failed(db, clip_id, str(exc))
                except Exception:
                    pass
                await self._bot.send_message(chat_id, f"❌ Publish failed: {str(exc)[:500]}")
            try:
                await db.refresh(job)
            except Exception:
                return
            if job.state not in ("CANCELLED", "COMPLETED"):
                try:
                    await self._workflow.set_state(db, job, "AWAITING_CLIP_APPROVAL",
                                                   reason="publish finished")
                except Exception:
                    pass
                await self._send_next(db, job)

    async def _handle_reject(self, db, uid, chat_id, cb_id, clip_id) -> None:
        a, job = await self._owned(db, clip_id, uid)
        if a.state == "PUBLISHED":
            await self._bot.answer_callback_query(cb_id, "Already published")
            return
        if a.state != "AWAITING_APPROVAL":
            await self._bot.answer_callback_query(cb_id, f"Cannot reject ({a.state})")
            return
        await self._approval.reject(db, clip_id, "rejected via Telegram")
        try:
            await ReelIdeaUseCase().mark(
                db, job.id, "rejected", reason="rejected via Telegram",
                clip_id=clip_id)
        except Exception:
            pass
        st = await self._state(db, uid)
        await self._set_state(
            db, st, "awaiting_reject_reason",
            {**(st.data or {}), "reject_clip_id": clip_id,
             "reject_job_id": job.id, "chat_id": chat_id})
        await self._bot.answer_callback_query(cb_id, "Rejected — why?")
        await self._bot.send_message(
            chat_id, "❌ Rejected — it will not be published.\n\n"
                     "What was wrong, or what needs to change? "
                     "Reply with a short reason.\n"
                     "Send /skip to move on without a reason.")

    async def _apply_reject_reason(self, db, st, uid, chat_id, text: str) -> None:
        data = st.data or {}
        clip_id = data.get("reject_clip_id")
        if not clip_id:
            await self._set_state(db, st, "idle", data)
            return
        raw = (text or "").strip()
        skipped = raw.lower() in ("/skip", "/cancel", "skip", "cancel")
        reason = "" if skipped else raw[:1000]
        try:
            await self._approval.set_note(
                db, clip_id, reason or "no reason provided")
        except Exception as exc:
            await self._bot.send_message(
                chat_id, f"Could not save the reason: {str(exc)[:200]}")
        clean = {k: v for k, v in data.items()
                 if k not in ("reject_clip_id", "reject_job_id",
                              "edit_clip_id", "edit_job_id")}
        clean["chat_id"] = chat_id
        await self._set_state(db, st, "idle", clean)
        job = await self._workflow.get(db, data.get("reject_job_id", ""))
        if job is not None:
            try:
                await ReelIdeaUseCase().mark(
                    db, job.id, "rejected",
                    reason=reason or "no reason provided", clip_id=clip_id)
            except Exception:
                pass
        if reason:
            await self._bot.send_message(
                chat_id, f"📝 Reason saved:\n<i>{reason}</i>")
        else:
            await self._bot.send_message(chat_id, "Skipped reason.")
        if job is not None:
            if (job.payload or {}).get("kind") == "faceless":
                await self._bot.send_message(
                    chat_id, "Rebuild the reel using this feedback?",
                    reply_markup=_kb([
                        [_btn("🔁 Rebuild reel", f"reb:{clip_id}")],
                    ]))
            else:
                await self._bot.send_message(
                    chat_id, "Want another cut with the same feedback noted?",
                    reply_markup=_kb([
                        [_btn("🔁 Regenerate this clip", f"reg:{clip_id}")],
                    ]))
            await self._send_next(db, job)

    async def _handle_skip(self, db, uid, chat_id, cb_id, clip_id) -> None:
        a, job = await self._owned(db, clip_id, uid)
        if a.state == "PUBLISHED":
            await self._bot.answer_callback_query(cb_id, "Already published")
            return
        if a.state != "AWAITING_APPROVAL":
            await self._bot.answer_callback_query(cb_id, f"Cannot skip ({a.state})")
            return
        await self._approval.reject(db, clip_id, "skipped")
        await self._bot.answer_callback_query(cb_id, "Skipped")
        await self._bot.send_message(chat_id, "⏭ Skipped.")
        await self._send_next(db, job)

    async def _handle_edit_prompt(self, db, uid, chat_id, cb_id, clip_id) -> None:
        a, job = await self._owned(db, clip_id, uid)
        if a.state != "AWAITING_APPROVAL":
            await self._bot.answer_callback_query(cb_id, f"Cannot edit ({a.state})")
            return
        st = await self._state(db, uid)
        await self._set_state(db, st, "awaiting_edit",
                              {**(st.data or {}), "edit_clip_id": clip_id,
                               "edit_job_id": job.id, "chat_id": chat_id})
        await self._bot.answer_callback_query(cb_id, "Send the new text")
        await self._bot.send_message(
            chat_id, "Send:\n<code>title | caption | hashtags</code>\n"
                     "You can send just the title, or /cancel to abort.")

    async def _apply_edit(self, db, st, uid, chat_id, text: str) -> None:
        data = st.data or {}
        clip_id = data.get("edit_clip_id")
        if not clip_id:
            await self._set_state(db, st, "idle", data)
            return
        if text.strip() == "/cancel":
            await self._set_state(db, st, "idle", data)
            await self._bot.send_message(chat_id, "Edit cancelled.")
            return
        parts = [p.strip() for p in text.split("|")]
        title = parts[0] if parts and parts[0] else None
        desc = parts[1] if len(parts) > 1 and parts[1] else None
        tags = parts[2] if len(parts) > 2 and parts[2] else None
        if tags:
            tags = ",".join(t.strip().lstrip("#") for t in re.split(r"[, ]+", tags) if t.strip())
        try:
            await self._approval.set_metadata(db, clip_id, title=title,
                                              description=desc, hashtags=tags)
            clean = {k: v for k, v in data.items()
                     if k not in ("edit_clip_id", "edit_job_id")}
            clean["chat_id"] = chat_id
            await self._set_state(db, st, "idle", clean)
            await self._bot.send_message(chat_id, "✏️ Updated. Here is the new preview:")
            await self._send_review(db, clip_id)
        except Exception as exc:
            await self._bot.send_message(chat_id, f"Edit failed: {exc}")

    async def _handle_rebuild(self, db, uid, chat_id, cb_id, clip_id) -> None:
        a, job = await self._owned(db, clip_id, uid)
        if a.state != "REJECTED":
            await self._bot.answer_callback_query(cb_id, f"Cannot rebuild ({a.state})")
            return
        if (job.payload or {}).get("kind") != "faceless":
            await self._bot.answer_callback_query(cb_id, "Use regenerate for movie clips")
            return
        payload = job.payload or {}
        ideas = ReelIdeaUseCase()
        recent = await ideas.recent(db, str(uid), 8)
        feedback = (a.note or ideas.reject_feedback(recent)
                    or "Improve the hook and pacing.")
        await self._bot.answer_callback_query(cb_id, "Rebuilding with feedback")
        await self._start_faceless(
            db, uid, chat_id,
            payload.get("topic") or "",
            job.full_url or "", payload.get("outro_text", ""),
            language=payload.get("language", "hi"),
            niche=payload.get("niche", ""),
            scenes=int(payload.get("scenes") or 4),
            seconds=int(payload.get("seconds") or 24),
            feedback=feedback)

    async def _handle_regenerate(self, db, uid, chat_id, cb_id, clip_id) -> None:
        a, job = await self._owned(db, clip_id, uid)
        if a.state not in ("AWAITING_APPROVAL", "REJECTED"):
            await self._bot.answer_callback_query(cb_id, f"Cannot regenerate ({a.state})")
            return
        if (job.payload or {}).get("kind") == "faceless":
            if a.state == "AWAITING_APPROVAL":
                await self._approval.reject(db, clip_id, "regenerate requested")
            st = await self._state(db, uid)
            await self._set_state(db, st, "awaiting_reject_reason",
                                  {**(st.data or {}),
                                   "reject_clip_id": clip_id,
                                   "reject_job_id": job.id,
                                   "chat_id": chat_id})
            await self._bot.answer_callback_query(cb_id, "Send what to change")
            await self._bot.send_message(
                chat_id,
                "What should change in the next version? Reply with feedback "
                "(e.g. <code>less skin, playback speed 1.15</code>), then "
                "tap 🔁 Rebuild reel. Send /skip for defaults.")
            return
        await self._approval.regenerating(db, clip_id)
        await self._bot.answer_callback_query(cb_id, "Regenerating")
        await self._bot.send_message(chat_id, "🔄 Regenerating a replacement clip…")
        self._spawn(self._regenerate_and_review(job.id, clip_id))

    async def _regenerate_and_review(self, job_id: str, old_clip_id: str) -> None:
        async with self._session_factory() as db:
            job = await self._workflow.get(db, job_id)
            old = (await db.execute(
                select(Clip).where(Clip.id == old_clip_id))).scalars().first()
            if job is None or old is None:
                return
            chat_id = (job.payload or {}).get("chat_id") or job.user_id
            old_a = await self._approval.get(db, old_clip_id)
            position = old_a.position if old_a else 0
            old_part = await series_uc.part_for(db, old_clip_id)
            old_mp = await self._movie_parts.for_reel_clip(db, old_clip_id)
            full_url = ((old_mp.long_url or job.full_url)
                        if old_mp is not None else job.full_url)
            end_lines = None
            if old_mp is not None:
                from app.core.urls import watch_full_lines

                end_lines = watch_full_lines(full_url) if full_url else None
            try:
                length = max(3, int(round((old.end or 0) - (old.start or 0))))
                s = (job.payload or {}).get("settings") or {}
                feedback = (old_a.note if old_a else "") or ""
                clip_job = await self._clips.generate(
                    db, master_video_id=old.master_video_id, count=1,
                    min_len=length, max_len=length, ratio="9:16",
                    strategy=("ai" if feedback else "scene"),
                    subtitles=bool(s.get("subtitles", True)),
                    subtitle_lang=s.get("lang", self._settings.DEFAULT_SUBTITLE_LANG),
                    outro_text=("" if end_lines else s.get(
                        "fulltext_outro", "WATCH FULL VIDEO: LINK IN CAPTION")),
                    feedback=feedback, user_id=job.user_id,
                    end_card_lines=end_lines,
                    end_card_seconds=float(
                        self._settings.MOVIE_REEL_END_CARD_SECONDS),
                    require_audible=True)
                new_ids = (clip_job.result or {}).get("clip_ids", [])
                if not new_ids:
                    raise RuntimeError(clip_job.error or "no replacement clip")
                new_id = new_ids[0]
                if old_mp is None:
                    await series_uc.release(db, old_clip_id)
                    try:
                        await self._pack.package_clip(
                            db, new_id, job.platform, full_url=job.full_url,
                            series=job.series_key, part=old_part)
                    except Exception:
                        pass
                else:
                    try:
                        await self._pack.package_clip(
                            db, new_id, job.platform, full_url=full_url,
                            series="", part=0)
                    except Exception:
                        pass
                    reel = (await db.execute(
                        select(Clip).where(Clip.id == new_id))).scalars().first()
                    if reel is not None:
                        reel.description = (
                            f"{job.movie_title or job.series_key} - "
                            f"Part {old_mp.part:02d} (Reel)\n\n"
                            f"{reel.description}")[:2000]
                        await db.commit()
                await self._approval.ensure(db, new_id, job.id, position,
                                            state="AWAITING_APPROVAL")
                try:
                    await self._approval.reject(db, old_clip_id, "regenerated")
                except Exception:
                    pass
                if old_mp is not None:
                    await self._movie_parts.update(
                        db, old_mp, reel_clip_id=new_id, reel_url="",
                        reel_status="awaiting_approval", reel_error="")
                await self._bot.send_message(chat_id, "🔄 Replacement ready:")
                await self._send_review(db, new_id)
            except Exception as exc:
                try:
                    await self._approval.reject(db, old_clip_id,
                                                f"regeneration failed: {exc}")
                except Exception:
                    pass
                await self._bot.send_message(
                    chat_id, f"❌ Regeneration failed: {str(exc)[:400]}")
                await self._send_next(db, job)
