"""Faceless reel pipeline: script -> images -> voice -> ffmpeg -> approval."""

import asyncio
import subprocess
from pathlib import Path

import pytest

from app.application.usecases.faceless import FacelessReelUseCase
from app.core.storage import Storage
from app.infrastructure.clippers.ffmpeg_clipper import (ffmpeg_available,
                                                        get_ffmpeg_bin)
from app.infrastructure.db_models import Clip, ClipApproval

pytestmark = pytest.mark.skipif(not ffmpeg_available(), reason="ffmpeg required")


@pytest.fixture()
def env(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_faceless.db").resolve()
    media = (tmp_path / "media").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(media))
    monkeypatch.setenv("FACELESS_ENABLED", "True")
    monkeypatch.setenv("FACELESS_WIDTH", "240")
    monkeypatch.setenv("FACELESS_HEIGHT", "426")
    monkeypatch.setenv("FACELESS_FPS", "24")
    monkeypatch.setenv("MUSIC_ENABLED", "False")
    from app.core import config as cfg
    from app.core import db as dbmod

    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None
    asyncio.run(dbmod.init_db())
    yield {"dbmod": dbmod, "media": media, "settings": cfg.get_settings()}
    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None


async def _fake_images(prompts, out_dir, settings=None):
    ff = get_ffmpeg_bin()
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    rows = []
    for i, _ in enumerate(prompts):
        dest = str(Path(out_dir) / f"scene-{i + 1:02d}.jpg")
        subprocess.run([ff, "-y", "-f", "lavfi", "-i",
                        f"color=c=0x20{i}040:s=240x426", "-frames:v", "1", dest],
                       capture_output=True, check=True)
        rows.append({"path": dest, "provider": "fake", "prompt": prompts[i]})
    return rows


async def _fake_tts(texts, out_dir, language="en", settings=None):
    ff = get_ffmpeg_bin()
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    rows = []
    for i, text in enumerate(texts):
        dest = str(Path(out_dir) / f"voice-{i + 1:02d}.mp3")
        subprocess.run([ff, "-y", "-f", "lavfi", "-i",
                        f"sine=frequency={300 + i * 80}:duration=1.2", dest],
                       capture_output=True, check=True)
        rows.append({"path": dest, "provider": "fake", "text": text})
    return rows


async def _no_music(*args, **kwargs):
    return None


async def _fake_script(**kwargs):
    n = int(kwargs.get("scenes") or 3)
    scenes = [{"narration": f"Scene {i + 1} narration for the test reel.",
               "image_prompt": f"vertical test image {i + 1}",
               "on_screen": f"Scene {i + 1}"} for i in range(n)]
    return {"title": "Test reel title", "hook": scenes[0]["narration"],
            "scenes": scenes, "caption": "Test caption. Follow for more.",
            "hashtags": ["test", "facts"], "provider": "fake",
            "quality_score": 84.0, "hook_score": 78,
            "rubric": {"hook": 8, "curiosity": 8, "pacing": 9,
                       "specificity": 8, "payoff": 9, "accuracy": 9},
            "candidate_rank": 1, "candidate_scores": [],
            "prompt_version": "test-v1"}


def test_faceless_pipeline_creates_approved_queue(env, monkeypatch):
    refreshes = {"n": 0}

    async def fake_refresh():
        refreshes["n"] += 1
        return {"enabled": True, "refreshed": True, "providers": {"groq": 2}}

    monkeypatch.setattr(
        "app.application.usecases.faceless.refresh_credentials_for_generation",
        fake_refresh)

    async def run():
        async with env["dbmod"].get_session_factory()() as db:
            uc = FacelessReelUseCase(
                storage=Storage(local_dir=str(env["media"])),
                settings=env["settings"], script_fn=_fake_script,
                images_fn=_fake_images, tts_fn=_fake_tts,
                music_fn=_no_music)
            job = await uc.create(db, topic="unit test topic", niche="facts",
                                  language="en", scenes=3, seconds=20,
                                  platform="facebook", series="test-series")
            job_id = job.id
            await uc.run(job_id)
        async with env["dbmod"].get_session_factory()() as db:
            got = await uc.get(db, job_id)
            assert got["state"] == "AWAITING_CLIP_APPROVAL", got
            assert got["result"]["clip_id"], got
            assert got["result"]["video_url"].startswith("/media/")
            clip = (await db.get(Clip, got["result"]["clip_id"]))
            assert clip is not None and clip.end > 0
            assert clip.title == "Test reel title"
            assert clip.score == 84.0
            from sqlalchemy import select
            from app.infrastructure.db_models import ReelEvaluation
            evaluation = (await db.execute(select(ReelEvaluation).where(
                ReelEvaluation.clip_id == clip.id))).scalars().one()
            assert evaluation.quality_score == 84.0
            assert evaluation.prompt_version == "test-v1"
            assert refreshes["n"] == 1
            assert got["result"]["credential_refresh"]["refreshed"] is True
            approval = (await db.get(ClipApproval, clip.id))
            assert approval is not None and approval.state == "AWAITING_APPROVAL"
            assert approval.workflow_job_id == job_id

    asyncio.run(run())


def test_script_template_fallback():
    from app.infrastructure.ai.script_writer import write_script

    async def run():
        got = await write_script(topic="habits", niche="facts", scenes=4,
                                 seconds=20, settings=_NoKeys())
        assert got["provider"] == "template"
        assert len(got["scenes"]) == 4
        assert got["hashtags"]

    asyncio.run(run())


def test_ten_reel_requests_get_ten_distinct_angles():
    """No-repeat memory must hand out ten different angles in a row."""
    from app.application.usecases.reel_angles import pick_angle

    used: set[str] = set()
    texts: list[str] = []
    for _ in range(10):
        angle = pick_angle("motivation", "hi", used_ids=used,
                           niche="Hindi motivation")
        assert angle["text"]
        used.add(angle["id"])
        texts.append(angle["text"])
    assert len(set(texts)) == 10


def test_ten_template_fallbacks_stay_distinct():
    """Even with every LLM key dead, ten reels differ in title and hook."""
    from app.application.usecases.reel_angles import pick_angle
    from app.infrastructure.ai.script_writer import write_script

    async def run():
        used: set[str] = set()
        titles: list[str] = []
        hooks: list[str] = []
        avoid: list[str] = []
        for _ in range(10):
            angle = pick_angle("motivation", "hi", used_ids=used,
                               niche="Hindi motivation")
            used.add(angle["id"])
            got = await write_script(
                topic="motivation", niche="motivation", language="Hindi",
                scenes=4, seconds=20, settings=_NoKeys(), angle=angle,
                avoid=avoid)
            assert got["provider"] == "template", got
            titles.append(got["title"])
            hooks.append(got["hook"])
            avoid.extend([got["title"], got["hook"], angle["text"]])
        assert len(set(titles)) == 10, titles
        assert len(set(hooks)) == 10, hooks

    asyncio.run(run())


def test_faceless_routes_registered():
    from app.main import create_app

    paths = {r.path for r in create_app().routes}
    assert "/api/faceless/reels" in paths
    assert "/api/faceless/reels/{job_id}" in paths
    assert "/api/faceless/reels/{job_id}/publish" in paths


def test_parse_speed_and_sfw_prompt():
    from app.application.usecases.faceless import parse_speed, strip_speed
    from app.infrastructure.ai.image_gen import _NEGATIVE, _safe_prompt

    assert parse_speed("increase playback speed to 1.15") == 1.15
    assert parse_speed("make it 1.2x") == 1.2
    assert parse_speed("no speed here", 1.0) == 1.0
    assert parse_speed("speed 9") == 1.5
    assert "playback" not in strip_speed(
        "image quality is too much nude and increase playback speed to 1.15")
    assert "no nudity" in _safe_prompt("a person")
    assert "nudity" in _NEGATIVE


def test_assemble_reel_speed_shortens_duration(tmp_path):
    from app.infrastructure.reels.ffmpeg_reel import assemble_reel

    ff = get_ffmpeg_bin()
    images, voices = [], []
    for i in range(2):
        img = str(tmp_path / f"speed-img-{i}.jpg")
        subprocess.run([ff, "-y", "-f", "lavfi", "-i",
                        "color=c=0x203040:s=240x426", "-frames:v", "1", img],
                       capture_output=True, check=True)
        voice = str(tmp_path / f"speed-voice-{i}.mp3")
        subprocess.run([ff, "-y", "-f", "lavfi", "-i",
                        "sine=frequency=440:duration=3", voice],
                       capture_output=True, check=True)
        images.append(img)
        voices.append(voice)
    captions = ["one", "two"]
    normal = assemble_reel(images, voices, captions,
                           str(tmp_path / "normal.mp4"), str(tmp_path / "wn"),
                           width=240, height=426, fps=24, speed=1.0)
    fast = assemble_reel(images, voices, captions,
                         str(tmp_path / "fast.mp4"), str(tmp_path / "wf"),
                         width=240, height=426, fps=24, speed=1.15)
    assert fast["duration"] < normal["duration"]
    assert fast["speed"] == 1.15


class _NoKeys:
    FACELESS_DEFAULT_NICHE = "facts"
    FACELESS_SCENES = 6
    FACELESS_TARGET_SECONDS = 35
    FACELESS_IDEATION_ENABLED = False
    SCRIPT_PROVIDERS = "groq,gemini,cohere,cerebras"
    GROQ_API_KEY = GEMINI_API_KEY = COHERE_API_KEY = CEREBRAS_API_KEY = ""
    GROQ_SCRIPT_MODEL = GEMINI_SCRIPT_MODEL = ""
    COHERE_SCRIPT_MODEL = CEREBRAS_SCRIPT_MODEL = ""
