"""Paid, high-quality text-to-video providers.

Best-first chain used by :class:`VideoGeneratorFactory`:

1. ``kling``    direct Kling API (AK:SK key, JWT signed)
2. ``piapi``    Kling through PiAPI (single API key)
3. ``replicate`` hosted models (Kling / Wan / MiniMax)
4. ``pexels``   free stock footage
5. ``slideshow`` free ffmpeg fallback so the pipeline never breaks

Every paid call is routed through the credential pool, so an exhausted key
rotates to the next one automatically. A provider may return ``None`` (no
usable video) and the factory simply tries the next one.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
from pathlib import Path
from typing import Any

import httpx

from app.core.config import get_settings
from app.infrastructure.credentials.runtime import with_credential

_KLING_BASE = "https://api.klingai.com/v1"
_PIAPI_BASE = "https://api.piapi.ai/api/v1"
_REPLICATE_BASE = "https://api.replicate.com/v1"

# Realistic quality first. Older models stay as fallbacks because accounts
# are sometimes pinned to an older API surface.
_KLING_MODELS = ("kling-v2-master", "kling-v1-6", "kling-v1-5")
_KLING_RATIOS = {"9:16", "16:9", "1:1"}


def _clamp_duration(value: Any) -> int:
    try:
        seconds = int(value or 5)
    except (TypeError, ValueError):
        seconds = 5
    return 10 if seconds > 7 else 5


def _ratio(value: str) -> str:
    value = (value or "9:16").strip()
    return value if value in _KLING_RATIOS else "9:16"


async def _download_video(url: str, dest: str) -> bool:
    if not url:
        return False
    try:
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=180, follow_redirects=True) as c:
            async with c.stream("GET", url) as r:
                r.raise_for_status()
                ctype = (r.headers.get("content-type") or "").lower()
                if ctype and not (ctype.startswith("video/")
                                  or ctype.startswith("application/octet-stream")):
                    return False
                with open(dest, "wb") as f:
                    async for chunk in r.aiter_bytes(256 * 1024):
                        f.write(chunk)
        path = Path(dest)
        if not path.is_file() or path.stat().st_size < 32 * 1024:
            return False
        from app.infrastructure.clippers.ffmpeg_clipper import probe_duration

        return probe_duration(dest, 0.0) > 0.5
    except Exception:
        return False


def _find_video_url(value: Any, depth: int = 0) -> str:
    """Find the best playable MP4 URL anywhere in a provider payload."""
    if depth > 8 or value is None:
        return ""
    if isinstance(value, str):
        low = value.lower()
        if low.startswith(("http://", "https://")) and (
                ".mp4" in low or "/video" in low or "video/" in low):
            return value
        return ""
    if isinstance(value, (list, tuple)):
        for item in value:
            found = _find_video_url(item, depth + 1)
            if found:
                return found
        return ""
    if isinstance(value, dict):
        # Prefer explicit video fields before walking everything.
        for name in ("video_url", "videoUrl", "url", "videos", "works",
                     "output", "resource"):
            if name in value:
                found = _find_video_url(value[name], depth + 1)
                if found:
                    return found
        for item in value.values():
            found = _find_video_url(item, depth + 1)
            if found:
                return found
    return ""


class ProviderError(RuntimeError):
    """Provider failure carrying the HTTP status and cooldown hint."""

    def __init__(self, message: str, *, status_code: int = 0,
                 retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status_code = int(status_code or 0)
        self.retry_after = retry_after


_CREDIT_HINTS = (
    "insufficient credit", "insufficient credits", "balance not enough",
    "not enough balance", "credit balance", "quota exceeded",
)
_CREDIT_COOLDOWN_SECONDS = 6 * 3600


def _extra_service_error(response: httpx.Response,
                         retry_after: float | None = None) -> ProviderError:
    """Turn auth/rate-limit/credit responses into pool-aware errors."""
    text = (response.text or "")[:300]
    credit = any(hint in text.lower() for hint in _CREDIT_HINTS)
    if credit and retry_after is None:
        retry_after = _CREDIT_COOLDOWN_SECONDS
    status = response.status_code
    if credit and 200 <= status < 300:
        status = 402
    return ProviderError(
        f"{response.status_code} {response.reason_phrase}: {text}",
        status_code=status, retry_after=retry_after)


def _credit_error(detail: Any) -> ProviderError:
    """Credit exhaustion is not an auth failure; cool the key, keep it valid."""
    return ProviderError(
        f"402 credit exhausted: {str(detail)[:300]}",
        status_code=402, retry_after=_CREDIT_COOLDOWN_SECONDS)


def _has_credit_error(value: Any) -> bool:
    if isinstance(value, dict):
        if int(value.get("code") or 0) == 10002:  # PiAPI
            return True
        value = json.dumps(value, default=str)
    return any(hint in str(value).lower() for hint in _CREDIT_HINTS)


async def _kling_token(access_key: str, secret_key: str) -> str:
    now = int(time.time())

    def _b64(raw: bytes) -> str:
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    header = _b64(json.dumps({"alg": "HS256", "typ": "JWT"},
                             separators=(",", ":")).encode())
    payload = _b64(json.dumps({"iss": access_key, "exp": now + 1800,
                               "nbf": now - 5},
                              separators=(",", ":")).encode())
    signing_input = f"{header}.{payload}".encode()
    signature = _b64(hmac.new(secret_key.encode(), signing_input,
                              hashlib.sha256).digest())
    return f"{header}.{payload}.{signature}"


async def _kling_with_key(key: str, prompt: str, dest: str, *,
                          negative: str, duration: int, ratio: str) -> str | None:
    s = get_settings()
    access_key, separator, secret_key = (key or "").partition(":")
    if not separator or not access_key or not secret_key:
        return None
    token = await _kling_token(access_key.strip(), secret_key.strip())
    headers = {"Authorization": f"Bearer {token}",
               "Content-Type": "application/json"}
    body_base = {
        "prompt": prompt[:2500],
        "negative_prompt": negative[:1500],
        "cfg_scale": 0.5,
        "mode": (s.KLING_MODE or "pro").lower(),
        "aspect_ratio": _ratio(ratio),
        "duration": str(_clamp_duration(duration)),
    }
    models = [m.strip() for m in (
        f"{s.KLING_MODEL},{s.KLING_MODEL_FALLBACKS}".split(",")) if m.strip()]
    deadline = time.monotonic() + max(60, int(s.VIDEO_TIMEOUT_SECONDS))
    async with httpx.AsyncClient(timeout=90) as c:
        task_id = ""
        for model in models:
            try:
                r = await c.post(f"{_KLING_BASE}/videos/text2video",
                                 headers=headers,
                                 json={"model_name": model, **body_base})
            except httpx.HTTPError:
                continue
            if r.status_code in (401, 402, 403, 429) or r.status_code >= 500:
                raise _extra_service_error(r)
            if r.status_code >= 400:
                continue
            data = r.json() or {}
            message = str(data.get("message") or "")
            if _has_credit_error(message):
                raise _credit_error(message)
            task_id = str((data.get("data") or {}).get("task_id") or "")
            if task_id and int(data.get("code") or 0) == 0:
                break
            task_id = ""
        if not task_id:
            return None
        poll = max(2.0, float(s.VIDEO_POLL_SECONDS or 6))
        while time.monotonic() < deadline:
            await asyncio.sleep(poll)
            try:
                g = await c.get(f"{_KLING_BASE}/videos/text2video/{task_id}",
                                headers=headers)
            except httpx.HTTPError:
                continue
            if g.status_code in (401, 402, 403, 429) or g.status_code >= 500:
                raise _extra_service_error(g)
            if g.status_code >= 400:
                continue
            data = g.json() or {}
            task = data.get("data") or {}
            status = str(task.get("task_status") or "").lower()
            if status in ("succeed", "succeeded", "success"):
                url = _find_video_url(task.get("task_result") or task)
                return await _download_video(url, dest) if url else None
            if status in ("failed", "error"):
                message = str(task.get("task_status_msg") or "")
                if _has_credit_error(message):
                    raise _credit_error(message)
                return None
            if status == "cancelled":
                return None
    return None


async def kling(prompt: str, dest: str, *, negative: str = "",
                duration: int = 5, ratio: str = "9:16") -> dict | None:
    s = get_settings()
    try:
        got = await with_credential(
            "kling", s.KLING_API_KEY,
            lambda key: _kling_with_key(
                key, prompt, dest, negative=negative,
                duration=duration, ratio=ratio))
    except Exception:
        return None
    if not got:
        return None
    return {"path": dest, "real": True, "renderer": "kling",
            "provider": "kling", "model": s.KLING_MODEL}


async def _piapi_with_key(key: str, prompt: str, dest: str, *,
                          negative: str, duration: int, ratio: str) -> str | None:
    s = get_settings()
    headers = {"x-api-key": key, "Content-Type": "application/json"}
    body = {
        "model": "kling",
        "task_type": "video_generation",
        "input": {
            "prompt": prompt[:2500],
            "negative_prompt": negative[:1500],
            "duration": _clamp_duration(duration),
            "aspect_ratio": _ratio(ratio),
            "mode": (s.KLING_MODE or "pro").lower(),
            "version": str(s.PIAPI_KLING_VERSION or "2.1"),
        },
    }
    deadline = time.monotonic() + max(60, int(s.VIDEO_TIMEOUT_SECONDS))
    async with httpx.AsyncClient(timeout=90) as c:
        try:
            r = await c.post(f"{_PIAPI_BASE}/task", headers=headers, json=body)
        except httpx.HTTPError:
            return None
        if r.status_code in (401, 402, 403, 429) or r.status_code >= 500:
            raise _extra_service_error(r)
        if r.status_code >= 400:
            return None
        payload = r.json() or {}
        task = payload.get("data") or {}
        error = task.get("error") or {}
        if (str(task.get("status") or "").lower() in ("failed", "error")
                and _has_credit_error(error)):
            raise _credit_error(error)
        task_id = str(task.get("task_id") or "")
        if not task_id:
            return None
        poll = max(2.0, float(s.VIDEO_POLL_SECONDS or 6))
        while time.monotonic() < deadline:
            await asyncio.sleep(poll)
            try:
                g = await c.get(f"{_PIAPI_BASE}/task/{task_id}", headers=headers)
            except httpx.HTTPError:
                continue
            if g.status_code in (401, 402, 403, 429) or g.status_code >= 500:
                raise _extra_service_error(g)
            if g.status_code >= 400:
                continue
            data = (g.json() or {}).get("data") or {}
            status = str(data.get("status") or "").lower()
            if (status in ("failed", "error")
                    and _has_credit_error(data.get("error") or {})):
                raise _credit_error(data.get("error") or {})
            if status in ("completed", "success", "succeeded"):
                url = _find_video_url(data.get("output") or data)
                return await _download_video(url, dest) if url else None
            if status in ("failed", "error", "cancelled"):
                return None
    return None


async def piapi(prompt: str, dest: str, *, negative: str = "",
                duration: int = 5, ratio: str = "9:16") -> dict | None:
    s = get_settings()
    try:
        got = await with_credential(
            "piapi", s.PIAPI_API_KEY,
            lambda key: _piapi_with_key(
                key, prompt, dest, negative=negative,
                duration=duration, ratio=ratio))
    except Exception:
        return None
    if not got:
        return None
    return {"path": dest, "real": True, "renderer": "piapi",
            "provider": "piapi", "model": "kling"}


def _replicate_input(model: str, prompt: str, negative: str,
                     duration: int, ratio: str) -> dict:
    name = (model or "").lower()
    payload: dict[str, Any] = {"prompt": prompt[:2500]}
    if "minimax" in name:
        payload["prompt_optimizer"] = True
        return payload
    payload.update({
        "duration": _clamp_duration(duration),
        "aspect_ratio": _ratio(ratio),
    })
    if negative:
        payload["negative_prompt"] = negative[:1000]
    if "kling" in name:
        payload["cfg_scale"] = 0.5
    return payload


async def _replicate_with_key(key: str, model: str, prompt: str, dest: str, *,
                              negative: str, duration: int,
                              ratio: str) -> str | None:
    s = get_settings()
    headers = {"Authorization": f"Bearer {key}",
               "Content-Type": "application/json",
               "Prefer": "wait=60"}
    deadline = time.monotonic() + max(60, int(s.VIDEO_TIMEOUT_SECONDS))
    async with httpx.AsyncClient(timeout=120) as c:
        try:
            r = await c.post(
                f"{_REPLICATE_BASE}/models/{model.strip('/')}/predictions",
                headers=headers,
                json={"input": _replicate_input(
                    model, prompt, negative, duration, ratio)})
        except httpx.HTTPError:
            return None
        if r.status_code in (401, 402, 403, 429) or r.status_code >= 500:
            raise _extra_service_error(r)
        if r.status_code >= 400:
            return None
        data = r.json() or {}
        poll_url = str((data.get("urls") or {}).get("get") or "")
        if not poll_url:
            return None
        poll = max(2.0, float(s.VIDEO_POLL_SECONDS or 6))
        while time.monotonic() < deadline:
            status = str(data.get("status") or "").lower()
            if status == "succeeded":
                return await _download_video(
                    _find_video_url(data.get("output")), dest)
            if status in ("failed", "canceled", "cancelled"):
                return None
            await asyncio.sleep(poll)
            try:
                g = await c.get(poll_url, headers=headers)
            except httpx.HTTPError:
                continue
            if g.status_code in (401, 402, 403, 429) or g.status_code >= 500:
                raise _extra_service_error(g)
            if g.status_code >= 400:
                continue
            data = g.json() or {}
            if (str(data.get("status") or "").lower() == "failed"
                    and _has_credit_error(data.get("error") or "")):
                raise _credit_error(data.get("error") or "")
        return None


async def replicate(prompt: str, dest: str, *, negative: str = "",
                    duration: int = 5, ratio: str = "9:16") -> dict | None:
    s = get_settings()
    models = [m.strip() for m in (
        f"{s.REPLICATE_VIDEO_MODEL},{s.REPLICATE_VIDEO_FALLBACKS}".split(","))
        if m.strip()]
    for model in models:
        try:
            got = await with_credential(
                "replicate", s.REPLICATE_API_TOKEN,
                lambda key: _replicate_with_key(
                    key, model, prompt, dest, negative=negative,
                    duration=duration, ratio=ratio))
        except Exception:
            continue
        if got:
            return {"path": dest, "real": True, "renderer": "replicate",
                    "provider": "replicate", "model": model}
    return None


PAID_PROVIDERS = {
    "kling": kling,
    "piapi": piapi,
    "replicate": replicate,
}
