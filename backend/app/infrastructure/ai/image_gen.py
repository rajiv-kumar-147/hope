"""Vertical (9:16) image generation with provider fallback.

Order is configurable via IMAGE_PROVIDERS. Every provider is optional; the
pipeline falls back to stock photos and finally to ffmpeg color cards so a
reel can still be assembled when a paid provider is out of credits.
"""

import asyncio
import base64
import json
import random
import re
import time
from pathlib import Path
from urllib.parse import quote

import httpx

from app.core.config import get_settings
from app.infrastructure.credentials.runtime import (
    with_credential, with_credential_meta)

_STABILITY_ULTRA = "https://api.stability.ai/v2beta/stable-image/generate/ultra"
_STABILITY_CORE = "https://api.stability.ai/v2beta/stable-image/generate/core"
_LEONARDO = "https://cloud.leonardo.ai/api/rest/v1"
_PIAPI = "https://api.piapi.ai/api/v1"
_UNSPLASH = "https://api.unsplash.com"
_PEXELS = "https://api.pexels.com/v1/search"
_POLLINATIONS = "https://image.pollinations.ai/prompt"

_SAFE_SUFFIX = (
    ", safe for work, fully clothed, modest, non-sexual, "
    "no nudity, no cleavage, no lingerie, no bikini, "
    "no revealing clothes, no suggestive pose")

# Words that describe the photograph, not its subject. Stock search engines
# rank far better on the bare subject tokens (observed: the full prompt
# returned US dollars / random office shots for an Indian-rupee scene).
_STOCK_STOP = {
    "a", "an", "the", "of", "in", "on", "at", "by", "with", "and", "or",
    "beside", "next", "to", "for", "from", "into", "over", "under", "near",
    "close-up", "closeup", "close", "shot", "view", "angle", "vertical",
    "horizontal", "photo", "photograph", "photorealistic", "cinematic",
    "realistic", "composition", "frame", "framing", "lighting", "light",
    "warm", "soft", "natural", "clean", "bright", "daylight", "flowing",
    "streaming", "overhead", "aerial", "top", "down", "focus", "background",
    "blurred", "ultra", "detailed", "high", "quality", "4k", "8k", "style",
    "safe", "work", "fully", "clothed", "modest", "non-sexual", "no",
    "nudity", "cleavage", "lingerie", "bikini", "swimwear", "suggestive",
    "pose", "text", "logo", "logos", "camera", "lens", "depth", "field",
    "portrait", "stock", "editorial", "scene", "composition", "hd", "uhd",
}


def _stock_query(prompt: str, limit: int = 6) -> str:
    """Subject keywords only, e.g. 'Indian rupee notes calculator'."""
    text = str(prompt or "")
    low = text.lower()
    words = re.findall(r"[A-Za-z][A-Za-z'-]*|\d+|₹", text)
    kept: list[str] = []
    for word in words:
        if word == "₹" or word.isdigit():
            continue
        clean = word.strip("'-")
        key = clean.lower()
        if not key or key in _STOCK_STOP:
            continue
        kept.append(clean)
    if ("₹" in text or re.search(r"\b(rupee|rupees|rs|inr)\b", low)):
        if not any(k.lower().startswith("rupee") for k in kept):
            kept = ["Indian", "rupee"] + kept
    out = " ".join(kept[:limit]).strip()
    return out or " ".join(text.split()[:limit])
_NEGATIVE = (
    "nudity, nude, nsfw, sexualized, cleavage, lingerie, bikini, "
    "revealing clothes, bare chest, suggestive, erotic, gore, violence, "
    "text, watermark, logo, blurry")


def _safe_prompt(prompt: str) -> str:
    return f"{(prompt or '').rstrip(' .,')}{_SAFE_SUFFIX}"


async def _download(url: str, dest: str) -> bool:
    try:
        async with httpx.AsyncClient(timeout=90, follow_redirects=True) as c:
            async with c.stream("GET", url) as r:
                r.raise_for_status()
                Path(dest).parent.mkdir(parents=True, exist_ok=True)
                with open(dest, "wb") as f:
                    async for chunk in r.aiter_bytes(256 * 1024):
                        f.write(chunk)
        return Path(dest).is_file() and Path(dest).stat().st_size > 4096
    except Exception:
        return False


async def _stability(prompt: str, dest: str, negative: str = "") -> bool:
    from app.core.config import get_settings as gs

    return await with_credential(
        "stability", gs().STABILITY_API_KEY,
        lambda key: _stability_with_key(prompt, dest, key, negative))


async def _stability_with_key(prompt: str, dest: str, key: str,
                              negative: str = "") -> bool:
    if not key:
        return False
    # Ultra gives the best anatomy/lighting; fall back to Core when the key
    # has no Ultra access or the model is temporarily unavailable.
    for endpoint in (_STABILITY_ULTRA, _STABILITY_CORE):
        try:
            async with httpx.AsyncClient(timeout=120) as c:
                r = await c.post(
                    endpoint, headers={"Authorization": f"Bearer {key}",
                                       "Accept": "image/*"},
                    files={"prompt": (None, prompt),
                           "aspect_ratio": (None, "9:16"),
                           "output_format": (None, "jpeg"),
                           "negative_prompt": (None, negative
                                               or "text, watermark, logo, blurry")})
                if r.status_code in (401, 403, 429):
                    r.raise_for_status()
                if r.status_code >= 400:
                    continue
                ctype = r.headers.get("content-type", "")
                if "json" in ctype:
                    data = r.json()
                    raw = data.get("image") or ""
                    if not raw:
                        continue
                    Path(dest).write_bytes(base64.b64decode(raw))
                else:
                    Path(dest).write_bytes(r.content)
            if Path(dest).is_file() and Path(dest).stat().st_size > 4096:
                return True
        except httpx.HTTPStatusError:
            raise
        except Exception:
            continue
    return False


def _find_image_url(obj) -> str:
    if isinstance(obj, str):
        return obj if re.search(r"\.(png|jpe?g|webp)(\?|$)", obj, re.I) else ""
    if isinstance(obj, list):
        for v in obj:
            got = _find_image_url(v)
            if got:
                return got
    if isinstance(obj, dict):
        for k in ("image_url", "url", "image", "output"):
            if k in obj:
                got = _find_image_url(obj[k])
                if got:
                    return got
        for v in obj.values():
            got = _find_image_url(v)
            if got:
                return got
    return ""


class _ProviderError(RuntimeError):
    """Provider failure carrying status + cooldown so the pool rotates keys."""

    def __init__(self, message: str, *, status_code: int = 0,
                 retry_after: float | None = None) -> None:
        super().__init__(message)
        self.status_code = int(status_code or 0)
        self.retry_after = retry_after


_CREDIT_HINTS = (
    "insufficient credit", "insufficient credits", "no available credits",
    "not enough credit", "balance not enough", "not enough balance",
    "not enough api tokens", "credit balance", "quota exceeded",
)
_CREDIT_COOLDOWN_SECONDS = 6 * 3600


def _http_error(label: str, r: httpx.Response) -> _ProviderError:
    text = r.text or ""
    low = text.lower()
    credit = any(hint in low for hint in _CREDIT_HINTS)
    status = r.status_code
    retry_after = None
    if credit:
        status = 402
        retry_after = _CREDIT_COOLDOWN_SECONDS
    return _ProviderError(f"{label} {r.status_code}: {text[:200]}",
                          status_code=status, retry_after=retry_after)


def _credit_error(label: str, detail: object) -> _ProviderError:
    return _ProviderError(f"{label} 402 credit exhausted: {str(detail)[:200]}",
                          status_code=402,
                          retry_after=_CREDIT_COOLDOWN_SECONDS)


async def _leonardo_with_key(prompt: str, dest: str, key: str,
                             negative: str = "") -> bool:
    """Return True only when an image was written to ``dest``.

    Failures raise retryable errors so the pool cooldowns this key and
    rotates to the next Leonardo key instead of treating one bad key as
    success and stopping.
    """
    s = get_settings()
    if not key or not s.LEONARDO_MODEL_ID:
        raise _ProviderError("leonardo not configured", status_code=503)
    headers = {"Authorization": f"Bearer {key}"}
    body = {"prompt": prompt, "modelId": s.LEONARDO_MODEL_ID,
            "width": 576, "height": 1024, "num_images": 1,
            "guidance_scale": 3.5, "public": False}
    if negative:
        body["negative_prompt"] = negative
    async with httpx.AsyncClient(timeout=180) as c:
        r = await c.post(f"{_LEONARDO}/generations", headers=headers,
                         json=body)
        if r.status_code in (401, 402, 403, 429) or r.status_code >= 500:
            raise _http_error("leonardo", r)
        if r.status_code >= 400:
            if any(hint in (r.text or "").lower() for hint in _CREDIT_HINTS):
                raise _http_error("leonardo", r)
            raise _ProviderError(f"leonardo create {r.status_code}",
                                 status_code=503)
        gid = (r.json().get("sdGenerationJob") or {}).get("generationId")
        if not gid:
            raise _ProviderError("leonardo create returned no generation id",
                                 status_code=503)
        for _ in range(40):
            await asyncio.sleep(3)
            g = await c.get(f"{_LEONARDO}/generations/{gid}", headers=headers)
            if g.status_code in (401, 402, 403, 429) or g.status_code >= 500:
                raise _http_error("leonardo", g)
            if g.status_code >= 400:
                raise _ProviderError(f"leonardo poll {g.status_code}",
                                     status_code=503)
            data = g.json().get("generations_by_pk") or {}
            if data.get("status") == "COMPLETE":
                imgs = data.get("generated_images") or []
                url = (imgs[0] or {}).get("url") if imgs else ""
                if not url:
                    raise _ProviderError("leonardo complete with no image url",
                                         status_code=503)
                ok = await _download(url, dest)
                if not ok:
                    raise _ProviderError("leonardo image download failed",
                                         status_code=503)
                return True
            if data.get("status") == "FAILED":
                raise _ProviderError("leonardo generation failed",
                                     status_code=503)
    raise _ProviderError("leonardo generation timed out", status_code=504)


async def _leonardo(prompt: str, dest: str, negative: str = "") -> bool:
    s = get_settings()
    try:
        return bool(await with_credential(
            "leonardo", s.LEONARDO_API_KEY,
            lambda key: _leonardo_with_key(prompt, dest, key, negative)))
    except Exception:
        return False


def _piapi_point_balance(balance: str) -> int | None:
    """PiAPI stores a per-wallet POINT amount in the Balance column.

    Flux image tasks draw on POINT credits; keys with ``POINT: 0`` accept
    the task and then sit in ``processing`` forever, so skip them up front.
    Returns None when the column carries no POINT figure.
    """
    match = re.search(r"POINT:\s*([\d,]+)", str(balance or ""), re.I)
    if not match:
        return None
    try:
        return int(match.group(1).replace(",", ""))
    except ValueError:
        return None


async def _piapi_with_key(prompt: str, dest: str, key: str,
                          negative: str = "") -> bool:
    """Return True only when an image was written to ``dest``.

    Every failure raises a retryable ``_ProviderError`` so the credential
    pool cooldowns this key and rotates to the next one. A key that returns
    ``False`` would be treated as success and never rotated — that burns one
    key per generation instead of exhausting the pool before falling back to
    stock.
    """
    s = get_settings()
    model = getattr(s, "PIAPI_IMAGE_MODEL", "Qubico/flux1-schnell")
    timeout = max(30, int(getattr(s, "PIAPI_IMAGE_TIMEOUT_SECONDS", 180)))
    payload_input: dict = {"prompt": prompt[:1800], "width": 720,
                           "height": 1280}
    if negative:
        payload_input["negative_prompt"] = negative[:800]
    headers = {"x-api-key": key, "Content-Type": "application/json"}
    body = {"model": model, "task_type": "txt2img", "input": payload_input}
    deadline = time.monotonic() + timeout
    async with httpx.AsyncClient(timeout=90) as c:
        r = await c.post(f"{_PIAPI}/task", headers=headers, json=body)
        if r.status_code in (401, 402, 403, 429) or r.status_code >= 500:
            raise _http_error("piapi", r)
        if r.status_code >= 400:
            raise _ProviderError(f"piapi create {r.status_code}: {r.text[:160]}",
                                 status_code=503)
        payload = r.json() or {}
        data = payload.get("data") or {}
        status = str(data.get("status") or "").lower()
        code = payload.get("code")
        tid = str(data.get("task_id") or "")
        if status in ("failed", "error") or (code not in (None, 200) and not tid):
            detail = (data.get("error") or data.get("error_messages")
                      or payload.get("message") or payload)
            if any(hint in str(detail).lower() for hint in _CREDIT_HINTS):
                raise _credit_error("piapi", detail)
            raise _ProviderError(f"piapi task rejected: {str(detail)[:200]}",
                                 status_code=503)
        if not tid:
            raise _ProviderError("piapi create returned no task_id",
                                 status_code=503)
        while time.monotonic() < deadline:
            await asyncio.sleep(3)
            g = await c.get(f"{_PIAPI}/task/{tid}", headers=headers)
            if g.status_code in (401, 402, 403, 429) or g.status_code >= 500:
                raise _http_error("piapi", g)
            if g.status_code >= 400:
                raise _ProviderError(f"piapi poll {g.status_code}",
                                     status_code=503)
            task = (g.json() or {}).get("data") or {}
            st = str(task.get("status") or "").lower()
            if st in ("completed", "success", "succeeded"):
                url = _find_image_url(task.get("output") or task)
                if not url:
                    raise _ProviderError("piapi completed with no image url",
                                         status_code=503)
                ok = await _download(url, dest)
                if not ok:
                    raise _ProviderError("piapi image download failed",
                                         status_code=503)
                return True
            if st in ("failed", "error", "cancelled"):
                detail = (task.get("error") or task.get("error_messages")
                          or task.get("output") or "")
                if any(hint in str(detail).lower() for hint in _CREDIT_HINTS):
                    raise _credit_error("piapi", detail)
                raise _ProviderError(f"piapi task {st}: {str(detail)[:160]}",
                                     status_code=503)
        raise _ProviderError("piapi image task timed out", status_code=504)


async def _piapi(prompt: str, dest: str, negative: str = "") -> bool:
    s = get_settings()

    async def _one(key: str, cred) -> bool:
        points = _piapi_point_balance(getattr(cred, "balance", ""))
        if points is not None and points <= 0:
            raise _ProviderError("piapi key has no POINT credits",
                                 status_code=402,
                                 retry_after=_CREDIT_COOLDOWN_SECONDS)
        return await _piapi_with_key(prompt, dest, key, negative)

    try:
        return bool(await with_credential_meta(
            "piapi", s.PIAPI_API_KEY, _one))
    except Exception:
        return False


async def _unsplash_with_key(prompt: str, dest: str, key: str) -> bool:
    if not key:
        raise _ProviderError("unsplash key missing", status_code=503)
    query = _stock_query(prompt)
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(f"{_UNSPLASH}/photos/random",
                        params={"query": query, "orientation": "portrait",
                                "content_filter": "high",
                                "client_id": key})
        if r.status_code in (401, 403, 429) or r.status_code >= 500:
            raise _http_error("unsplash", r)
        if r.status_code != 200:
            raise _ProviderError(f"unsplash {r.status_code}", status_code=503)
        data = r.json()
        url = ((data.get("urls") or {}).get("regular")
               or (data.get("urls") or {}).get("full"))
        if not url:
            raise _ProviderError("unsplash response has no image url",
                                 status_code=503)
        ok = await _download(url, dest)
        if not ok:
            raise _ProviderError("unsplash image download failed",
                                 status_code=503)
        return True


async def _unsplash(prompt: str, dest: str) -> bool:
    s = get_settings()
    try:
        return bool(await with_credential(
            "unsplash", s.UNSPLASH_ACCESS_KEY,
            lambda key: _unsplash_with_key(prompt, dest, key)))
    except Exception:
        return False


async def _pexels_with_key(prompt: str, dest: str, key: str) -> bool:
    if not key:
        raise _ProviderError("pexels key missing", status_code=503)
    query = _stock_query(prompt)
    async with httpx.AsyncClient(timeout=30) as c:
        r = await c.get(_PEXELS, headers={"Authorization": key},
                        params={"query": query, "orientation": "portrait",
                                "per_page": 1})
        if r.status_code in (401, 403, 429) or r.status_code >= 500:
            raise _http_error("pexels", r)
        if r.status_code != 200:
            raise _ProviderError(f"pexels {r.status_code}", status_code=503)
        photos = r.json().get("photos") or []
        if not photos:
            raise _ProviderError("pexels no photos for query", status_code=503)
        src = photos[0].get("src") or {}
        url = src.get("portrait") or src.get("large2x") or src.get("original")
        if not url:
            raise _ProviderError("pexels photo has no url", status_code=503)
        ok = await _download(url, dest)
        if not ok:
            raise _ProviderError("pexels image download failed",
                                 status_code=503)
        return True


async def _pexels(prompt: str, dest: str) -> bool:
    s = get_settings()
    try:
        return bool(await with_credential(
            "pexels", s.PEXELS_API_KEY,
            lambda key: _pexels_with_key(prompt, dest, key)))
    except Exception:
        return False


async def _pollinations(prompt: str, dest: str) -> bool:
    """Free, keyless AI image fallback (opt-in only).

    Observed Jan 2026: it ignores 'fully clothed' safety prompts, drifts to
    revealing portraits of women for neutral scenes, and stamps a
    pollinations.ai watermark even with nologo=true. Keep it OUT of the
    default IMAGE_PROVIDERS until a moderated image key exists.
    """
    try:
        url = f"{_POLLINATIONS}/{quote(prompt[:400], safe='')}"
        async with httpx.AsyncClient(timeout=120, follow_redirects=True) as c:
            for attempt in range(2):
                r = await c.get(url, params={"width": 720, "height": 1280,
                                             "model": "flux",
                                             "nologo": "true",
                                             "seed": random.randint(1, 10**6)})
                ctype = r.headers.get("content-type", "")
                if (r.status_code == 200 and ctype.startswith("image/")
                        and len(r.content) >= 8192):
                    Path(dest).parent.mkdir(parents=True, exist_ok=True)
                    Path(dest).write_bytes(r.content)
                    return Path(dest).stat().st_size > 8192
                if attempt == 0 and r.status_code in (402, 429, 500, 502, 503):
                    await asyncio.sleep(4)
                    continue
                return False
        return False
    except Exception:
        return False


def _fallback_image(dest: str, index: int) -> bool:
    from app.infrastructure.clippers.ffmpeg_clipper import get_ffmpeg_bin

    ff = get_ffmpeg_bin()
    if not ff:
        return False
    colors = ["0x101826", "0x1b1230", "0x0d2430", "0x2a1420", "0x14261c", "0x241a10"]
    try:
        import subprocess

        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [ff, "-y", "-f", "lavfi", "-i",
             f"color=c={colors[index % len(colors)]}:s=1080x1920",
             "-frames:v", "1", dest],
            capture_output=True, timeout=30, check=True)
        return Path(dest).is_file() and Path(dest).stat().st_size > 1024
    except Exception:
        return False


async def generate_images(prompts: list[str], out_dir: str,
                          settings=None) -> list[dict]:
    s = settings or get_settings()
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    providers = [p.strip().lower() for p in (s.IMAGE_PROVIDERS or "").split(",")
                 if p.strip()]
    sfw = bool(getattr(s, "FACELESS_SFW", True))
    rows: list[dict] = []
    for i, prompt in enumerate(prompts):
        dest = str(Path(out_dir) / f"scene-{i + 1:02d}.jpg")
        safe = _safe_prompt(prompt) if sfw else prompt
        negative = _NEGATIVE if sfw else ""
        done = False
        used = ""
        for name in providers:
            try:
                if name == "stability":
                    done = await _stability(safe, dest, negative)
                elif name == "leonardo":
                    done = await _leonardo(safe, dest, negative)
                elif name == "piapi":
                    done = await _piapi(safe, dest, negative)
                elif name == "unsplash":
                    done = await _unsplash(prompt, dest)
                elif name == "pexels":
                    done = await _pexels(prompt, dest)
                elif name == "pollinations":
                    done = await _pollinations(safe, dest)
            except Exception:
                done = False
            if done:
                used = name
                break
        if not done and _fallback_image(dest, i):
            used = "color-card"
            done = True
        if not done:
            raise RuntimeError("no image provider available (add an image key)")
        rows.append({"path": dest, "provider": used, "prompt": prompt})
    return rows


def image_manifest(rows: list[dict]) -> str:
    return json.dumps([{"path": r["path"], "provider": r["provider"]} for r in rows])
