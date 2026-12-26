"""Paid video chain: provider order, JWT signing, payload shaping."""

import asyncio
import base64
import hashlib
import hmac
import json

import httpx

from app.infrastructure.generators import factory as fac
from app.infrastructure.generators import paid_video as pv


def test_find_video_url_handles_common_payloads():
    assert pv._find_video_url({"task_result": {"videos": [
        {"url": "https://cdn.example/a.mp4"}]}}) == "https://cdn.example/a.mp4"
    assert pv._find_video_url({"works": [{"resource": {
        "resource": "https://cdn.example/b.mp4?x=1"}}]}) == (
            "https://cdn.example/b.mp4?x=1")
    assert pv._find_video_url({"image": "https://cdn.example/a.jpg"}) == ""
    assert pv._find_video_url("not a url") == ""


def test_duration_and_ratio_are_clamped():
    assert pv._clamp_duration(3) == 5
    assert pv._clamp_duration(10) == 10
    assert pv._clamp_duration("bad") == 5
    assert pv._ratio("9:16") == "9:16"
    assert pv._ratio("4:3") == "9:16"


def test_kling_jwt_is_valid_hs256():
    token = asyncio.run(pv._kling_token("AK123", "SK456"))
    header_b64, payload_b64, signature = token.split(".")
    expected = base64.urlsafe_b64encode(hmac.new(
        b"SK456", f"{header_b64}.{payload_b64}".encode(),
        hashlib.sha256).digest()).rstrip(b"=").decode()
    assert signature == expected
    payload = json.loads(base64.urlsafe_b64decode(
        payload_b64 + "=" * (-len(payload_b64) % 4)))
    assert payload["iss"] == "AK123"
    assert payload["exp"] > payload["nbf"]


def test_replicate_input_is_model_aware():
    kling = pv._replicate_input(
        "kwaivgi/kling-v1.6-standard", "p", "nsfw", 9, "16:9")
    assert kling["duration"] == 10
    assert kling["aspect_ratio"] == "16:9"
    assert kling["negative_prompt"] == "nsfw"
    minimax = pv._replicate_input("minimax/video-01", "p", "", 10, "9:16")
    assert minimax == {"prompt": "p", "prompt_optimizer": True}


def _response(status: int, text: str) -> httpx.Response:
    return httpx.Response(
        status, text=text,
        request=httpx.Request("POST", "https://provider.example/task"))


def test_credit_errors_request_a_long_cooldown():
    err = pv._extra_service_error(_response(
        402, '{"detail": "Insufficient credit"}'))
    assert isinstance(err, pv.ProviderError)
    assert err.status_code == 402
    assert err.retry_after == pv._CREDIT_COOLDOWN_SECONDS


def test_credit_error_in_200_payload_still_rotates():
    err = pv._extra_service_error(_response(
        200, '{"status": "failed", "error": "insufficient credits"}'))
    assert err.status_code == 402
    assert err.retry_after == pv._CREDIT_COOLDOWN_SECONDS


def test_transient_errors_keep_the_default_cooldown():
    err = pv._extra_service_error(_response(429, "too many requests"))
    assert err.status_code == 429
    assert err.retry_after is None


def test_credit_detection_targets_error_payloads_only():
    assert pv._has_credit_error({"code": 10002, "message": "Invalid input."})
    assert pv._has_credit_error("Account balance not enough")
    assert not pv._has_credit_error({"code": 0, "message": ""})
    assert not pv._has_credit_error("the prompt was generated")


def test_factory_tries_paid_before_free(monkeypatch):
    calls = []

    async def fake_kling(prompt, dest, **kwargs):
        calls.append(("kling", prompt, kwargs))
        return {"path": dest, "real": True, "renderer": "kling",
                "provider": "kling", "model": "test"}

    async def fake_piapi(prompt, dest, **kwargs):
        calls.append(("piapi", prompt, kwargs))
        return None

    monkeypatch.setitem(pv.PAID_PROVIDERS, "kling", fake_kling)
    monkeypatch.setitem(pv.PAID_PROVIDERS, "piapi", fake_piapi)
    factory = fac.VideoGeneratorFactory(
        "", providers="kling,piapi,pexels,slideshow")
    got = asyncio.run(factory.generate(
        title="Neon city", duration=5, ratio="9:16"))
    assert got["provider"] == "kling"
    assert got["real"] is True
    assert calls and calls[0][0] == "kling"
    assert calls[0][2]["duration"] == 5


def test_factory_falls_back_to_slideshow_when_paid_fails(monkeypatch, tmp_path):
    async def fake_kling(prompt, dest, **kwargs):
        return None

    async def fake_piapi(prompt, dest, **kwargs):
        return None

    async def fake_render(title, poster_url, duration, ratio, out):
        return {"path": out, "real": True, "renderer": "ffmpeg-slideshow"}

    monkeypatch.setitem(pv.PAID_PROVIDERS, "kling", fake_kling)
    monkeypatch.setitem(pv.PAID_PROVIDERS, "piapi", fake_piapi)
    monkeypatch.setattr(fac.free_slideshow, "render", fake_render)
    factory = fac.VideoGeneratorFactory(
        "", providers="kling,piapi,slideshow")
    got = asyncio.run(factory.generate(title="Fallback"))
    assert got["provider"] == "slideshow"
    assert got["tried"] == ["kling", "piapi"]
