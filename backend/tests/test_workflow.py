"""Approval workflow, series numbering, and Telegram control guards."""

import asyncio

import pytest

from app.application.usecases import series as series_uc
from app.application.usecases.workflow import ApprovalUseCase, WorkflowUseCase


@pytest.fixture()
def db_env(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_wf.db").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    monkeypatch.setenv("TELEGRAM_ADMIN_IDS", "111")
    from app.core import config as cfg
    from app.core import db as dbmod

    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None
    asyncio.run(dbmod.init_db())
    yield dbmod
    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None


def test_series_auto_increment_idempotent_and_release(db_env):
    async def run():
        async with db_env.get_session_factory()() as db:
            assert await series_uc.reserve(db, "Doraemon!", clip_id="c1") == 1
            assert await series_uc.reserve(db, "Doraemon!", clip_id="c2") == 2
            assert await series_uc.reserve(db, "Doraemon!", clip_id="c1") == 1
            assert await series_uc.part_for(db, "c2") == 2
            await series_uc.release(db, "c2")
            assert await series_uc.reserve(db, "Doraemon!", clip_id="c3") == 2
            assert await series_uc.reserve(db, "Doraemon!", clip_id="c4",
                                           part=10) == 10
            with pytest.raises(ValueError):
                await series_uc.reserve(db, "Doraemon!", clip_id="c5", part=10)
            await series_uc.set_locked(db, "Doraemon!", True)
            with pytest.raises(ValueError):
                await series_uc.reserve(db, "Doraemon!", clip_id="c6")
            assert await series_uc.reserve(db, "Doraemon!", clip_id="c7",
                                           part=11) == 11

    asyncio.run(run())


def test_workflow_transitions_and_approval_state(db_env):
    async def run():
        async with db_env.get_session_factory()() as db:
            wf = WorkflowUseCase()
            job = await wf.create_job(db, user_id="1", state="QUEUED")
            await wf.set_state(db, job, "DOWNLOADING")
            with pytest.raises(ValueError):
                await wf.set_state(db, job, "COMPLETED")
            await wf.set_state(db, job, "PROCESSING")
            await wf.set_state(db, job, "CLIPS_GENERATED")
            await wf.set_state(db, job, "AWAITING_CLIP_APPROVAL")

            ap = ApprovalUseCase()
            await ap.ensure(db, "clip1", job.id, 0, "AWAITING_APPROVAL")
            a = await ap.approve(db, "clip1", "111")
            again = await ap.approve(db, "clip1", "111")
            assert a.state == again.state == "APPROVED"
            assert a.approved_at == again.approved_at
            await ap.mark_publishing(db, "clip1")
            await ap.mark_published(db, "clip1", "https://x/y")
            with pytest.raises(ValueError):
                await ap.reject(db, "clip1", "late")

    asyncio.run(run())


class _FakeBot:
    def __init__(self):
        self.sent = []
        self.raw = []
        self.answered = []
        self.edits = []
        self.configured = True

    async def send_message(self, chat_id, text, **kw):
        self.sent.append((chat_id, text))
        self.raw.append((chat_id, text, kw))
        return {"message_id": len(self.sent)}

    async def send_chat_action(self, chat_id, action):
        return {"ok": True}

    async def answer_callback_query(self, cb_id, text=""):
        self.answered.append((cb_id, text))
        return {"ok": True}

    async def call(self, method, **params):
        if method == "getMe":
            return {"username": "hope_test_bot"}
        return {}

    async def edit_message_text(self, chat_id, message_id, text, **kw):
        self.edits.append((chat_id, message_id, text))
        return {"ok": True}


class _FakeUc:
    pass


def test_telegram_denies_non_admin_and_dedups(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        async with db_env.get_session_factory()() as db:
            await svc.handle_update(db, {
                "update_id": 1,
                "message": {"from": {"id": 222}, "chat": {"id": 222},
                            "text": "/start"}})
            assert bot.sent and "Unauthorized" in bot.sent[0][1]

            update = {"update_id": 2,
                      "message": {"from": {"id": 111}, "chat": {"id": 111},
                                  "text": "/help"}}
            await svc.handle_update(db, update)
            n = len(bot.sent)
            await svc.handle_update(db, update)
            assert len(bot.sent) == n  # duplicate update_id ignored
            assert svc.authorized(111) and not svc.authorized(222)

    asyncio.run(run())


def test_telegram_reject_asks_reason_and_saves_it(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        wf = WorkflowUseCase()
        ap = ApprovalUseCase()
        async with db_env.get_session_factory()() as db:
            job = await wf.create_job(
                db, user_id="111", movie_title="Test Movie",
                state="AWAITING_CLIP_APPROVAL",
                payload={"chat_id": 111, "settings": {}})
            await ap.ensure(db, "clip-reject", job.id, 0, "AWAITING_APPROVAL")
            bot = _FakeBot()
            svc = TelegramControlService(
                bot, settings=get_settings(), storage=_FakeUc(),
                friend_uc=_FakeUc(), clips_uc=_FakeUc(),
                packaging_uc=_FakeUc(), publish_uc=_FakeUc())
            await svc._handle_reject(db, 111, 111, "cb1", "clip-reject")
            assert any("What was wrong" in text for _, text in bot.sent)
            st = await svc._state(db, 111)
            assert st.state == "awaiting_reject_reason"
            await svc._on_text(db, 111, 111, "Too slow and boring")
            row = await ap.get(db, "clip-reject")
            assert row.state == "REJECTED"
            assert row.note == "Too slow and boring"
            assert any("Reason saved" in text for _, text in bot.sent)

    asyncio.run(run())


def test_faceless_review_has_only_approve_reject(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings
    from app.infrastructure.db_models import Clip

    async def run():
        wf = WorkflowUseCase()
        ap = ApprovalUseCase()
        async with db_env.get_session_factory()() as db:
            job = await wf.create_job(
                db, user_id="111", movie_title="Faceless",
                state="AWAITING_CLIP_APPROVAL",
                payload={"chat_id": 111, "kind": "faceless", "settings": {}})
            db.add(Clip(id="clip-face", user_id="111", master_video_id="m1",
                        start=0, end=10, s3_url="", title="T",
                        description="D", hashtags="a,b", status="draft"))
            await db.commit()
            await ap.ensure(db, "clip-face", job.id, 0, "AWAITING_APPROVAL")
            bot = _FakeBot()
            svc = TelegramControlService(
                bot, settings=get_settings(), storage=_FakeUc(),
                friend_uc=_FakeUc(), clips_uc=_FakeUc(),
                packaging_uc=_FakeUc(), publish_uc=_FakeUc())
            await svc._send_review(db, "clip-face")
            kb = bot.raw[-1][2]["reply_markup"]

            async def regenerate_redirects_to_reason():
                await svc._handle_regenerate(db, 111, 111, "cb2", "clip-face")
                st = await svc._state(db, 111)
                row = await ap.get(db, "clip-face")
                assert st.state == "awaiting_reject_reason"
                assert row.state == "REJECTED"
                assert bot.answered[-1][1] == "Send what to change"

            await regenerate_redirects_to_reason()

        rows = kb["inline_keyboard"]
        assert len(rows) == 1, rows
        assert [b["callback_data"] for b in rows[0]] == [
            "apv:clip-face", "rej:clip-face"]

    asyncio.run(run())


def test_telegram_ai_help_is_token_free(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        async with db_env.get_session_factory()() as db:
            await svc._on_text(db, 111, 111, "/ai")
            assert any("AI Assistant" in text for _, text in bot.sent)

    asyncio.run(run())


def test_ai_intent_parser_reel_movie_and_continue():
    from app.application.usecases.ai_intents import parse_ai_intent

    reel = parse_ai_intent("generate a hindi motivation reel")
    assert reel["kind"] == "reel"
    assert reel["language"] == "hi"

    movie = parse_ai_intent(
        "make a movie clip of Interstellar 10-15 min")
    assert movie["kind"] == "movie"
    assert "interstellar" in movie["query"].lower()
    assert movie["long"] is True
    assert (movie["min_len"], movie["max_len"]) == (600, 900)

    cont = parse_ai_intent("continue the movie")
    assert cont["kind"] == "continue"
    assert cont["count"] == 0  # unspecified -> 1 default

    # `/ai continue <N>` must carry N through to the plan/job.
    assert parse_ai_intent("continue 3")["count"] == 3
    assert parse_ai_intent("continue 99")["count"] == 10
    assert parse_ai_intent("continue 0")["count"] == 1
    assert parse_ai_intent("next 2 parts")["count"] == 2
    nex = parse_ai_intent("next part of Dhamaal 4")
    assert nex["kind"] == "continue"
    assert nex["query"] == "Dhamaal 4"
    assert nex["count"] == 0

    assert parse_ai_intent("cancel")["kind"] == "cancel"
    assert parse_ai_intent("no")["kind"] == "deny"


def test_reel_args_default_hindi_and_detect_language():
    from app.application.usecases.telegram_control import parse_reel_args

    assert parse_reel_args("") == ("", "hi")
    assert parse_reel_args("discipline") == ("discipline", "hi")
    assert parse_reel_args("motivation english") == ("motivation", "en")
    assert parse_reel_args("english discipline") == ("discipline", "en")
    assert parse_reel_args("finance hinglish") == ("finance", "hinglish")
    assert parse_reel_args("hindi motivation") == ("motivation", "hi")


def test_ai_mode_plans_then_confirms_reel(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        calls = []

        async def fake_start(*args, **kwargs):
            calls.append((args, kwargs))

        svc._start_faceless = fake_start
        async with db_env.get_session_factory()() as db:
            await svc._on_text(db, 111, 111, "/ai")
            st = await svc._state(db, 111)
            assert st.state == "ai_mode"
            await svc._on_text(db, 111, 111,
                               "generate a hindi motivation reel")
            st = await svc._state(db, 111)
            plan = st.data["ai_pending"]
            assert plan["kind"] == "faceless"
            assert plan["language"] == "hi"
            assert not calls
            await svc._handle_ai_confirm(db, 111, 111, "cb1", plan["id"])
            assert calls and calls[0][1]["language"] == "hi"
            st = await svc._state(db, 111)
            assert "ai_pending" not in st.data

    asyncio.run(run())


def test_ai_movie_plan_uses_sequential_long_clips(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        async with db_env.get_session_factory()() as db:
            await svc._on_text(db, 111, 111, "/ai")
            await svc._on_text(
                db, 111, 111,
                "make a movie clip of Interstellar 10-15 min")
            st = await svc._state(db, 111)
            plan = st.data["ai_pending"]
            assert plan["kind"] == "movie_search"
            assert plan["query"].lower() == "interstellar"
            overrides = plan["overrides"]
            assert overrides["min"] == 600 and overrides["max"] == 900
            # Movie default: three 10-15 minute full parts per request.
            assert overrides["clips"] == 3
            assert overrides["sequence_mode"] is True
            assert overrides["strategy"] == "sequential"
            assert overrides["movie_reels"] is True
            assert overrides["movie_auto_upload"] is True

    asyncio.run(run())


def test_search_overrides_do_not_leak_to_next_movie(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    class _SearchResult:
        id = "friend-job-1"
        result = {"options": [{"label": "Interstellar (2014)",
                               "key": "opt-1"}]}

    class _Friend:
        async def search(self, *args, **kwargs):
            return _SearchResult()

    async def run():
        svc = TelegramControlService(
            _FakeBot(), settings=get_settings(), storage=_FakeUc(),
            friend_uc=_Friend(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        async with db_env.get_session_factory()() as db:
            st = await svc._state(db, 111)
            await svc._search(
                db, st, 111, 111, "Interstellar",
                overrides={"clips": 1, "min": 600, "max": 900,
                           "strategy": "sequential", "sequence_mode": True})
            st = await svc._state(db, 111)
            assert st.data["search_overrides"]["sequence_mode"] is True
            await svc._search(db, st, 111, 111, "Doraemon")
            st = await svc._state(db, 111)
            assert "search_overrides" not in st.data

    asyncio.run(run())


def test_sequence_progress_and_sequential_windows(db_env):
    from app.infrastructure.clippers.strategies import SequentialStrategy

    wins = SequentialStrategy().pick(2000, 750, 1, start_at=750)
    assert [(w.start, w.end) for w in wins] == [(750, 1500)]

    async def run():
        async with db_env.get_session_factory()() as db:
            seq = await series_uc.get_or_create_sequence(
                db, user_id="111", series_key="interstellar",
                movie_title="Interstellar", source_id="src",
                duration=2000, clip_len=750)
            await series_uc.update_sequence(
                db, seq, next_start=750, clips_done=1)
            info = series_uc.sequence_info(seq)
            assert info["percent"] == 37.5
            assert info["clips_done"] == 1
            latest = await series_uc.latest_sequence(db, "111")
            assert latest.series_key == "interstellar"
            assert (await series_uc.get_sequence(db, seq.id)).next_start == 750

    asyncio.run(run())


def test_movie_pipeline_saves_sequence_progress(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    class _ClipJob:
        result = {"clip_ids": ["clip-seq-1"], "duration": 2000,
                  "windows": [{"start": 0, "end": 750}]}
        error = ""

    class _Clips:
        def __init__(self):
            self.kwargs = {}

        async def generate(self, *args, **kwargs):
            self.kwargs = kwargs
            return _ClipJob()

    class _Pack:
        async def package_clip(self, *args, **kwargs):
            return None

    async def run():
        clips = _Clips()
        svc = TelegramControlService(
            _FakeBot(), settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=clips,
            packaging_uc=_Pack(), publish_uc=_FakeUc())
        async with db_env.get_session_factory()() as db:
            wf = WorkflowUseCase()
            job = await wf.create_job(
                db, user_id="111", movie_title="Interstellar",
                source_id="src-1", master_video_id="src-1",
                series_key="interstellar", state="QUEUED",
                payload={"chat_id": 111, "settings": {
                    "clips": 1, "min": 600, "max": 900,
                    "strategy": "sequential", "sequence_mode": True,
                    "movie_reels": False, "subtitles": False}})
            await svc._run_pipeline(job.id)
            assert clips.kwargs["start_at"] == 0
            assert clips.kwargs["strategy"] == "sequential"
            seq = await series_uc.latest_sequence(db, "111")
            assert seq is not None
            assert seq.next_start == 750
            assert seq.duration == 2000
            assert seq.clips_done == 1

    asyncio.run(run())


def test_movie_pipeline_uploads_each_part_then_makes_one_reel(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings
    from app.infrastructure.db_models import Clip, ScheduledPost

    class _ClipJob:
        def __init__(self, ids):
            self.result = {"clip_ids": ids, "duration": 750,
                           "windows": [{"start": 0, "end": 750}]}
            self.error = ""

    class _Clips:
        def __init__(self):
            self.calls = []

        async def generate(self, *args, **kwargs):
            self.calls.append(kwargs)
            if kwargs.get("ensure_approval") is False:
                return _ClipJob(["long-1"])
            return _ClipJob(["reel-1"])

    class _Pack:
        async def package_clip(self, *args, **kwargs):
            return None

    class _Publish:
        async def schedule(self, db, *, clip_ids, platforms, **kwargs):
            post = ScheduledPost(
                user_id="111", clip_id=clip_ids[0], platform=platforms[0],
                status="done", external_post_id="vid-123")
            db.add(post)
            await db.commit()
            await db.refresh(post)
            return None, [post]

        async def process_due(self, *args, **kwargs):
            return {}

    async def run():
        clips = _Clips()
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=clips,
            packaging_uc=_Pack(), publish_uc=_Publish())
        async with db_env.get_session_factory()() as db:
            db.add(Clip(
                id="long-1", user_id="111", master_video_id="src-1",
                start=0.0, end=750.0, s3_url="https://x/long.mp4",
                title="Part 1", status="draft"))
            await db.commit()
            wf = WorkflowUseCase()
            job = await wf.create_job(
                db, user_id="111", movie_title="Interstellar",
                source_id="src-1", master_video_id="src-1",
                series_key="interstellar", state="QUEUED",
                payload={"chat_id": 111, "settings": {
                    "clips": 1, "min": 600, "max": 900,
                    "strategy": "auto", "movie_reels": True,
                    "movie_auto_upload": True, "reel_seconds": 20,
                    "subtitles": False}})
            await svc._run_pipeline(job.id)

            parts = await svc._movie_parts.for_job(db, job.id)
            assert len(parts) == 1, bot.sent
            part = parts[0]
            assert part.part == 1
            assert part.long_status == "uploaded"
            assert part.long_url.startswith("https://www.facebook.com/")
            assert part.reel_clip_id == "reel-1"
            assert part.reel_status == "awaiting_approval"

            # First call cuts the long part (no approval); second cuts its reel.
            assert len(clips.calls) == 2
            assert clips.calls[0]["ensure_approval"] is False
            assert clips.calls[1]["master_video_id"] == "long-1"
            assert clips.calls[1]["strategy"] == "energy"
            assert "PART 01" in clips.calls[1]["hook_text"]
            assert "|" in clips.calls[1]["thumbnail_text"]
            assert clips.calls[1]["end_card_lines"][0] == "WATCH FULL VIDEO"
            assert part.long_url in clips.calls[1]["end_card_lines"][1]
            assert any("Full part 01 uploaded" in text
                       for _, text in bot.sent)

            await svc._on_text(db, 111, 111, "/status")
            assert any("Full parts: <b>1/1</b>" in text
                       for _, text in bot.sent)
            assert any("Reels: <b>1</b> awaiting" in text
                       for _, text in bot.sent)

    asyncio.run(run())


def test_faceless_reject_rebuild_uses_feedback(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        svc = TelegramControlService(
            _FakeBot(), settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        calls = []

        async def fake_start(*args, **kwargs):
            calls.append((args, kwargs))

        svc._start_faceless = fake_start
        wf = WorkflowUseCase()
        ap = ApprovalUseCase()
        async with db_env.get_session_factory()() as db:
            job = await wf.create_job(
                db, user_id="111", movie_title="Discipline",
                state="AWAITING_CLIP_APPROVAL",
                payload={"kind": "faceless", "topic": "discipline",
                         "language": "hi", "scenes": 4, "seconds": 24,
                         "niche": "Hindi motivation", "chat_id": 111})
            await ap.ensure(db, "clip-rebuild", job.id, 0, "AWAITING_APPROVAL")
            await ap.reject(db, "clip-rebuild", "too slow")
            await ap.set_note(db, "clip-rebuild", "too slow")
            await svc._handle_rebuild(db, 111, 111, "cb1", "clip-rebuild")
            assert calls
            assert calls[0][1]["feedback"] == "too slow"
            assert calls[0][0][3] == "discipline"

    asyncio.run(run())


def test_ai_continue_honours_requested_part_count(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        spawned = []

        def fake_spawn(coro):
            spawned.append(coro)
            coro.close()

        svc._spawn = fake_spawn
        wf = WorkflowUseCase()
        async with db_env.get_session_factory()() as db:
            await series_uc.get_or_create_sequence(
                db, user_id="111", series_key="interstellar",
                movie_title="Interstellar", source_id="src-1",
                duration=6000, clip_len=750)
            await svc._on_text(db, 111, 111, "/ai continue 3")
            st = await svc._state(db, 111)
            plan = st.data["ai_pending"]
            assert plan["kind"] == "movie_continue"
            assert plan["count"] == 3
            assert any("3 full parts" in text for _, text in bot.sent)
            await svc._on_text(db, 111, 111, "yes")
            rows = await wf.list_jobs(db, "111", 1)
            assert rows and rows[0].state == "QUEUED"
            assert rows[0].payload["settings"]["clips"] == 3
            assert len(spawned) == 1

            # No number -> default 1.
            await svc._on_text(db, 111, 111, "/ai continue")
            st = await svc._state(db, 111)
            assert st.data["ai_pending"]["count"] == 1
            assert any("1 full part" in text for _, text in bot.sent)

    asyncio.run(run())


def test_ai_failed_continue_clears_stale_plan(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        async with db_env.get_session_factory()() as db:
            await svc._on_text(db, 111, 111, "/ai")
            await svc._on_text(db, 111, 111, "generate a hindi reel")
            st = await svc._state(db, 111)
            assert "ai_pending" in st.data
            await svc._on_text(db, 111, 111, "continue the movie")
            st = await svc._state(db, 111)
            assert "ai_pending" not in st.data
            assert any("No saved movie sequence" in text
                       for _, text in bot.sent)

    asyncio.run(run())


def test_ai_unsupported_request_is_recorded(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        async with db_env.get_session_factory()() as db:
            await svc._on_text(db, 111, 111, "/ai")
            await svc._on_text(db, 111, 111, "book me a flight to Goa")
            st = await svc._state(db, 111)
            assert st.data["ai_requests"][-1]["text"] == "book me a flight to Goa"
            assert any("advanced-version request" in text
                       for _, text in bot.sent)

    asyncio.run(run())


def test_ai_planner_routes_arbitrary_text_behind_confirmation(db_env, monkeypatch):
    import app.application.usecases.ai_planner as planner
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def fake_plan(text):
        assert "discipline" in text
        return {"kind": "reel", "topic": "discipline", "language": "en",
                "seconds": 30, "scenes": 4, "via": "planner"}

    monkeypatch.setattr(planner, "plan_ai_request", fake_plan)

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        calls = []

        async def fake_start(*args, **kwargs):
            calls.append((args, kwargs))

        svc._start_faceless = fake_start
        async with db_env.get_session_factory()() as db:
            await svc._on_text(db, 111, 111, "/ai")
            await svc._on_text(db, 111, 111,
                               "I want a short video about discipline")
            st = await svc._state(db, 111)
            plan = st.data["ai_pending"]
            assert plan["kind"] == "faceless"
            assert plan["topic"] == "discipline"
            assert plan["language"] == "en"
            assert not calls  # nothing runs before confirmation
            assert any("Interpreted from your request" in text
                       for _, text in bot.sent)
            await svc._handle_ai_confirm(db, 111, 111, "cb1", plan["id"])
            assert calls and calls[0][1]["language"] == "en"

    asyncio.run(run())


def test_reel_command_shows_fresh_angle_and_can_reroll(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        async with db_env.get_session_factory()() as db:
            await svc._on_text(db, 111, 111, "/reel")
            texts = [text for _, text in bot.sent]
            assert any("New AI reel angle" in text for text in texts)
            assert not any("अनुशासन ही सफलता की कुंजी है" in text
                           for text in texts)
            kb = (bot.raw[-1][2].get("reply_markup") or {})
            data = [b["callback_data"]
                    for row in kb.get("inline_keyboard", []) for b in row]
            assert any(d.startswith("rplan:") for d in data)
            assert any(d.startswith("rang:") for d in data)
            st = await svc._state(db, 111)
            plan = st.data["reel_pending"]
            old = plan["angle"]["id"]
            assert plan["angle"]["pillar"] == "motivation"
            await svc._handle_reel_reroll(db, 111, 111, "cb1", plan["id"])
            st = await svc._state(db, 111)
            new = st.data["reel_pending"]
            assert new["id"] != plan["id"]
            assert new["angle"]["id"] != old

    asyncio.run(run())


def test_reel_idea_memory_tracks_status_and_cooldown(db_env):
    from app.application.usecases.reel_ideas import ReelIdeaUseCase
    from app.application.usecases.workflow import WorkflowUseCase

    async def run():
        ideas = ReelIdeaUseCase()
        wf = WorkflowUseCase()
        async with db_env.get_session_factory()() as db:
            job = await wf.create_job(
                db, user_id="111", movie_title="Angle test",
                payload={"kind": "faceless", "language": "hi",
                         "niche": "Hindi motivation"})
            row = await ideas.record(
                db, job,
                {"title": "A title", "hook": "A hook",
                 "provider": "template", "angle": "A specific angle"},
                angle={"id": "mot_5am_trap", "pillar": "motivation",
                       "text": "The 5 AM trap"})
            assert row.angle_id == "mot_5am_trap"
            assert row.status == "generated"
            used = await ideas.used_angle_ids(db, "111")
            assert "mot_5am_trap" in used
            await ideas.mark(db, job.id, "rejected", reason="too generic")
            assert "mot_5am_trap" in await ideas.used_angle_ids(db, "111")
            recent = await ideas.list_recent(db, "111", 5)
            assert recent and recent[0].status == "rejected"
            assert "too generic" in ideas.reject_feedback(recent)

    asyncio.run(run())


def test_retry_clears_stale_facebook_upload_state(db_env):
    """A 413/400 left a queued post and an 'unknown' upload claim behind.

    Without clearing them, /retry refuses with "clip already scheduled" and
    "upload already in progress", so a failed movie part can never be
    re-uploaded.
    """
    from sqlalchemy import select

    from app.application.usecases.publish import ACCOUNT, MAX_ATTEMPTS
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings
    from app.infrastructure.db_models import (
        Clip, PublishRecord, ScheduledPost)

    async def run():
        svc = TelegramControlService(
            _FakeBot(), settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        async with db_env.get_session_factory()() as db:
            db.add(Clip(id="clip-stale", master_video_id="mv", title="Part 05"))
            db.add(ScheduledPost(
                clip_id="clip-stale", platform="facebook", status="queued",
                attempts=MAX_ATTEMPTS, error="HTTP 413"))
            db.add(PublishRecord(
                clip_id="clip-stale", platform="facebook", account=ACCOUNT,
                status="unknown"))
            await db.commit()

            await svc._unblock_stale_upload(db, "clip-stale", "facebook")

            post = (await db.execute(select(ScheduledPost).where(
                ScheduledPost.clip_id == "clip-stale"))).scalars().one()
            rec = (await db.execute(select(PublishRecord).where(
                PublishRecord.clip_id == "clip-stale"))).scalars().one()
            assert post.status == "dead"
            assert rec.status == "failed"

    asyncio.run(run())


def test_telegram_movie_file_import_starts_clipping_job(db_env, tmp_path,
                                                        monkeypatch):
    """Forwarding/sending a movie file to the bot must start the pipeline."""
    from pathlib import Path

    from sqlalchemy import select

    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings
    from app.core.storage import Storage
    from app.domain.entities import ChannelFile
    from app.infrastructure.db_models import Source, WorkflowJob
    from app.infrastructure.movies import telethon_big

    async def run():
        bot = _FakeBot()
        storage = Storage(local_dir=str(tmp_path / "media"))
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=storage,
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        called = []

        async def fake_download(bot_username, message_id, dest_dir,
                                progress_cb=None):
            assert bot_username == "@hope_test_bot"
            assert message_id == 77
            out = Path(dest_dir)
            out.mkdir(parents=True, exist_ok=True)
            p = out / "Doraemon.S20E49.1080p.mkv"
            p.write_bytes(b"fake-movie-bytes")
            return ChannelFile(
                message_id=message_id, file_id="", file_name=p.name,
                mime="video/x-matroska", size=p.stat().st_size, date=0)

        async def fake_pipeline(job_id):
            called.append(job_id)

        monkeypatch.setattr(telethon_big, "download_bot_message_media",
                            fake_download)
        monkeypatch.setattr(svc, "_run_pipeline", fake_pipeline)

        long_caption = (
            "Doraemon S20E49-52 COMBINED 1080p DSNP WEB-DL x264 "
            "(AAC 2.0 - 128Kbps) [Tel + Tam + Hin] ~ BoY ~ ANToNi.mkv "
            "© @MVHuntUpdates"
        )
        assert len(long_caption) > 120
        async with db_env.get_session_factory()() as db:
            await svc.handle_update(db, {
                "update_id": 880001,
                "message": {
                    "message_id": 77,
                    "from": {"id": 111},
                    "chat": {"id": 111},
                    "caption": long_caption,
                    "document": {
                        "file_id": "file-77",
                        "file_name": "Doraemon.S20E49.1080p.mkv",
                        "file_size": 16,
                        "mime_type": "video/x-matroska",
                    },
                },
            })
            assert svc._background
            await asyncio.gather(*list(svc._background))

        # Verify in a fresh session so committed background writes are visible.
        async with db_env.get_session_factory()() as db:
            wf_row = (await db.execute(select(WorkflowJob))).scalars().one()
            src = (await db.execute(select(Source))).scalars().one()
            assert wf_row.state == "QUEUED"
            assert wf_row.source_id == src.id
            assert wf_row.movie_title == "Doraemon S20E49 1080p"
            assert wf_row.series_key == "doraemon-s20e49-1080p"
            assert wf_row.payload["uploaded_via"] == "telegram"
            settings = wf_row.payload["settings"]
            assert settings["sequence_mode"] is True
            assert settings["movie_reels"] is True
            assert settings["min"] >= 60
            assert src.type == "telegram"
            assert src.video_url.startswith("/media/")
            local = storage.local_path(src.video_url)
            assert local is not None and local.is_file()
            assert called == [wf_row.id]
            st = await svc._state(db, 111)
            assert st.state == "processing"
            assert any("Movie received" in text for _, text in bot.sent)
            assert any("ready. Queued" in text for _, _, text in bot.edits)

    asyncio.run(run())


def test_telegram_movie_import_failure_reports_and_resets_state(
        db_env, tmp_path, monkeypatch):
    from sqlalchemy import select

    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings
    from app.core.storage import Storage
    from app.infrastructure.db_models import Source, WorkflowJob
    from app.infrastructure.movies import telethon_big

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(),
            storage=Storage(local_dir=str(tmp_path / "media")),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())

        async def fail_download(bot_username, message_id, dest_dir,
                                progress_cb=None):
            raise RuntimeError("Telegram message not found")

        monkeypatch.setattr(telethon_big, "download_bot_message_media",
                            fail_download)
        async with db_env.get_session_factory()() as db:
            await svc.handle_update(db, {
                "update_id": 880003,
                "message": {
                    "message_id": 79,
                    "from": {"id": 111},
                    "chat": {"id": 111},
                    "video": {
                        "file_id": "vid-79",
                        "file_name": "Missing.mp4",
                        "file_size": 100,
                        "mime_type": "video/mp4",
                    },
                },
            })
            await asyncio.gather(*list(svc._background))

        async with db_env.get_session_factory()() as db:
            assert not (await db.execute(select(Source))).scalars().all()
            assert not (await db.execute(select(WorkflowJob))).scalars().all()
            st = await svc._state(db, 111)
            assert st.state == "idle"
        assert any("Movie failed" in text for _, text in bot.sent)

    asyncio.run(run())


def test_telegram_rejects_non_video_document(db_env):
    from app.application.usecases.telegram_control import TelegramControlService
    from app.core.config import get_settings

    async def run():
        bot = _FakeBot()
        svc = TelegramControlService(
            bot, settings=get_settings(), storage=_FakeUc(),
            friend_uc=_FakeUc(), clips_uc=_FakeUc(),
            packaging_uc=_FakeUc(), publish_uc=_FakeUc())
        async with db_env.get_session_factory()() as db:
            await svc.handle_update(db, {
                "update_id": 880002,
                "message": {
                    "message_id": 78,
                    "from": {"id": 111},
                    "chat": {"id": 111},
                    "document": {
                        "file_id": "doc-78",
                        "file_name": "notes.pdf",
                        "file_size": 100,
                        "mime_type": "application/pdf",
                    },
                },
            })
            assert any("video or movie file" in text
                       for _, text in bot.sent)
            assert not svc._background

    asyncio.run(run())
