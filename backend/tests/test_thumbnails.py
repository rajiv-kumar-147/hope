"""AI thumbnail picker for movie -> clips/reels (unit + integration)."""

import asyncio
import json
import subprocess
from pathlib import Path

import pytest


def test_candidate_times_skip_hook_and_end_card():
    from app.infrastructure.thumbnails import ai_selector

    times = ai_selector.candidate_times(
        30.0, 6, skip_start=2.7, skip_end=3.0)
    assert len(times) == 6
    assert times == sorted(times)
    assert times[0] >= 2.7
    assert times[-1] <= 30.0 - 3.0 + 0.05


def test_parse_choice_accepts_fenced_json_and_sanitizes_text():
    from app.infrastructure.thumbnails import ai_selector

    raw = '```json\n{"frame": 4, "text": "  Wait... \\"for it\\" 😱 "}\n```'
    index, text = ai_selector._parse_choice(raw)
    assert index == 3
    assert text == "Wait... for it"
    with pytest.raises(Exception):
        ai_selector._parse_choice('{"frame": 9, "text": "x"}')


def test_gemini_vision_sends_inline_image_and_json_mode(tmp_path, monkeypatch):
    from app.infrastructure.thumbnails import ai_selector

    sheet = tmp_path / "sheet.jpg"
    sheet.write_bytes(b"\xff\xd8fakejpeg")
    captured = {}

    class Resp:
        def raise_for_status(self):
            pass

        def json(self):
            return {"candidates": [{"content": {"parts": [
                {"text": '{"frame": 2, "text": "Hook"}'}]}}]}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, params=None, json=None):
            captured.update({"url": url, "params": params, "json": json})
            return Resp()

    monkeypatch.setattr(ai_selector.httpx, "AsyncClient", FakeClient)
    raw = asyncio.run(ai_selector._gemini_vision(
        str(sheet), "pick", "k", "gemini-2.0-flash"))
    assert '"frame": 2' in raw
    parts = captured["json"]["contents"][0]["parts"]
    assert parts[1]["inline_data"]["mime_type"] == "image/jpeg"
    assert captured["json"]["generationConfig"]["responseMimeType"] == "application/json"
    assert captured["params"] == {"key": "k"}
    assert captured["url"].endswith("gemini-2.0-flash:generateContent")


def test_nova_vision_sends_data_url_without_response_format(tmp_path,
                                                            monkeypatch):
    from app.infrastructure.thumbnails import ai_selector

    sheet = tmp_path / "sheet.jpg"
    sheet.write_bytes(b"\xff\xd8fakejpeg")
    captured = {}

    class Resp:
        status_code = 200

        def raise_for_status(self):
            pass

        def json(self):
            return {"choices": [{"message": {
                "content": '```json\n{"frame": 3, "text": "Stay tuned"}\n```'}}]}

    class FakeClient:
        def __init__(self, *a, **k):
            pass

        async def __aenter__(self):
            return self

        async def __aexit__(self, *a):
            return False

        async def post(self, url, headers=None, json=None):
            captured.update({"url": url, "headers": headers, "json": json})
            return Resp()

    monkeypatch.setattr(ai_selector.httpx, "AsyncClient", FakeClient)
    raw = asyncio.run(ai_selector._nova_vision(
        str(sheet), "pick", "nova-key", "nova-2-lite-v1"))
    assert ai_selector._parse_choice(raw) == (2, "Stay tuned")
    assert captured["url"] == "https://api.nova.amazon.com/v1/chat/completions"
    assert captured["headers"]["Authorization"] == "Bearer nova-key"
    assert "response_format" not in captured["json"]
    parts = captured["json"]["messages"][0]["content"]
    assert parts[1]["image_url"]["url"].startswith("data:image/jpeg;base64,")


def test_choose_thumbnail_falls_back_from_gemini_to_nova(tmp_path,
                                                         monkeypatch):
    from app.infrastructure.clippers import ffmpeg_clipper
    from app.infrastructure.thumbnails import ai_selector

    ff = ffmpeg_clipper.get_ffmpeg_bin()
    if not ff:
        pytest.skip("ffmpeg not available")
    video = tmp_path / "clip.mp4"
    subprocess.run([
        ff, "-y", "-f", "lavfi", "-i",
        "testsrc2=size=360x640:rate=20:duration=3",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
    ], check=True, capture_output=True)

    async def gemini_missing(sheet, prompt, key, model):
        raise RuntimeError("gemini unavailable")

    async def nova_ok(sheet, prompt, key, model):
        return json.dumps({"frame": 4, "text": "Don't miss this"})

    async def fake_with_credential(provider, fallback, operation):
        if provider == "gemini":
            raise RuntimeError("no gemini credentials")
        assert provider == "nova"
        return await operation("nova-test-key")

    import app.infrastructure.credentials.runtime as runtime

    monkeypatch.setattr(ai_selector, "_gemini_vision", gemini_missing)
    monkeypatch.setattr(ai_selector, "_nova_vision", nova_ok)
    monkeypatch.setattr(runtime, "with_credential", fake_with_credential)
    monkeypatch.setenv("THUMBNAIL_VISION_PROVIDERS", "gemini,nova")
    from app.core import config as cfg

    cfg.get_settings.cache_clear()
    try:
        plan = asyncio.run(ai_selector.choose_thumbnail(
            str(video), 3.0, context="Movie reel", ratio="9:16"))
    finally:
        cfg.get_settings.cache_clear()
    assert plan is not None
    assert plan["provider"] == "nova"
    assert plan["frame"] == 3  # 0-based index of chosen frame 4
    assert plan["text"] == "Don't miss this"


def test_contact_sheet_and_ai_choice(tmp_path, monkeypatch):
    from app.infrastructure.clippers import ffmpeg_clipper
    from app.infrastructure.thumbnails import ai_selector

    ff = ffmpeg_clipper.get_ffmpeg_bin()
    if not ff:
        pytest.skip("ffmpeg not available")
    video = tmp_path / "clip.mp4"
    subprocess.run([
        ff, "-y", "-f", "lavfi", "-i",
        "testsrc2=size=360x640:rate=20:duration=4",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
    ], check=True, capture_output=True)

    times = ai_selector.candidate_times(4.0, 6, skip_start=0.35)
    sheet = ai_selector.build_contact_sheet(
        str(video), times, str(tmp_path / "sheet.jpg"), "9:16")
    assert sheet and Path(sheet).is_file()
    assert Path(sheet).stat().st_size > 1024

    async def fake_gemini(image, prompt, key, model):
        assert Path(image).is_file()
        assert "STRICT JSON" in prompt
        assert key == "test-key"
        return json.dumps({"frame": 5, "text": "Wait for it"})

    import app.infrastructure.credentials.runtime as runtime

    async def fake_with_credential(provider, fallback, operation):
        assert provider == "gemini"
        return await operation("test-key")

    monkeypatch.setattr(ai_selector, "_gemini_vision", fake_gemini)
    monkeypatch.setattr(runtime, "with_credential", fake_with_credential)
    plan = asyncio.run(ai_selector.choose_thumbnail(
        str(video), 4.0, context="Movie reel", ratio="9:16",
        skip_start=0.35))
    assert plan is not None
    assert plan["frame"] == 4 and plan["provider"] == "gemini"
    assert plan["text"] == "Wait for it"
    assert plan["time"] == times[4]


def test_choose_thumbnail_falls_back_without_ai(tmp_path, monkeypatch):
    from app.infrastructure.clippers import ffmpeg_clipper
    from app.infrastructure.thumbnails import ai_selector

    if not ffmpeg_clipper.get_ffmpeg_bin():
        pytest.skip("ffmpeg not available")
    video = tmp_path / "clip.mp4"
    subprocess.run([
        ffmpeg_clipper.get_ffmpeg_bin(), "-y", "-f", "lavfi", "-i",
        "testsrc2=size=360x640:rate=20:duration=3",
        "-c:v", "libx264", "-pix_fmt", "yuv420p", str(video),
    ], check=True, capture_output=True)

    import app.infrastructure.credentials.runtime as runtime

    async def boom(provider, fallback, operation):
        raise RuntimeError("all keys exhausted")

    monkeypatch.setattr(runtime, "with_credential", boom)
    plan = asyncio.run(ai_selector.choose_thumbnail(
        str(video), 3.0, context="Movie", ratio="9:16"))
    assert plan is not None
    assert plan["provider"] == "fallback"
    assert plan["text"] == ""
    assert plan["frame"] == 2


def test_movie_clip_uses_ai_picked_frame_and_text(tmp_path, monkeypatch):
    db_file = (tmp_path / "hope_thumb.db").resolve()
    monkeypatch.setenv("DATABASE_URL", f"sqlite+aiosqlite:///{db_file.as_posix()}")
    monkeypatch.setenv("SKIP_SCHEDULER", "True")
    monkeypatch.setenv("CLIP_AI_THUMBNAILS", "True")
    monkeypatch.setenv("LOCAL_STORAGE_DIR", str(tmp_path / "media"))

    from app.core import config as cfg
    from app.core import db as dbmod

    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None
    asyncio.run(dbmod.init_db())

    from app.infrastructure.clippers import ffmpeg_clipper
    from app.infrastructure.thumbnails import ai_selector

    seen = {}
    calls = []
    original_grab = ffmpeg_clipper.grab_thumbnail

    async def fake_choose(video, duration, **kwargs):
        seen["video"] = video
        seen["context"] = kwargs.get("context")
        seen["skip_start"] = kwargs.get("skip_start")
        return {"frame": 3, "time": 1.2, "text": "WAIT FOR IT",
                "provider": "gemini"}

    def spy_grab(src, at, dest, overlay_text="", ratio="9:16",
                 style="yellow_outline", font="DejaVu Sans"):
        calls.append({"src": src, "at": at, "text": overlay_text})
        return original_grab(src, at, dest, overlay_text, ratio, style, font)

    monkeypatch.setattr(ai_selector, "choose_thumbnail", fake_choose)
    monkeypatch.setattr(ffmpeg_clipper, "grab_thumbnail", spy_grab)

    from fastapi.testclient import TestClient

    from app.main import app
    from tests.helpers import generate_video

    with TestClient(app, raise_server_exceptions=False) as c:
        pr = c.post("/api/prompts/enhance", json={
            "raw": "city flyover dusk neon", "style": "Cinematic"}).json()
        vid = generate_video(c, prompt_id=pr["data"]["prompt"]["id"],
                             duration=10)
        g = c.post("/api/clips/generate", json={
            "master_video_id": vid, "count": 1, "min_len": 5,
            "max_len": 5, "strategy": "viral_hook"}).json()
        assert g["success"] is True and g["data"]["status"] == "done", g
        cid = g["data"]["result"]["clip_ids"][0]
        clip = c.get(f"/api/clips/{cid}").json()["data"]
        assert clip["thumb"].endswith(".jpg")
        # The AI plan was used: chosen timestamp + hook text on the clip file.
        assert any(call["text"] == "WAIT FOR IT" and call["at"] == 1.2
                   for call in calls)
        assert seen.get("video") and Path(seen["video"]).name.endswith(".mp4")
        # Manual regenerate endpoint re-runs the picker for movie clips/reels.
        regen = c.post(f"/api/clips/{cid}/thumbnail", json={}).json()
        assert regen["success"] is True, regen
        assert regen["data"]["thumb"].endswith(".jpg")

    cfg.get_settings.cache_clear()
    dbmod._engine = None
    dbmod._SessionFactory = None
