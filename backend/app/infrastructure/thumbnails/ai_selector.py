"""Low-token AI thumbnail planner for movie -> clip / reel outputs.

Extracts 6 labelled candidate frames locally, tiles them into ONE small
contact sheet, asks a vision model to pick the best frame + a short cover
hook (strict JSON, ~100 output tokens), and returns the chosen timestamp.
The caller renders one clean frame with FFmpeg - the grid is only an
internal working image and is never published or shown to viewers.
"""

from __future__ import annotations

import asyncio
import base64
import json
import re
import shutil
import subprocess
import tempfile
from pathlib import Path

import httpx

from app.infrastructure.clippers.ffmpeg_clipper import get_ffmpeg_bin

FRAME_COUNT = 6
_FRACTIONS = (0.06, 0.22, 0.38, 0.54, 0.70, 0.86)


def candidate_times(duration: float, count: int = FRAME_COUNT, *,
                    skip_start: float = 0.0, skip_end: float = 0.0) -> list[float]:
    """Evenly spaced timestamps inside the usable part of a clip."""
    total = max(1.0, float(duration or 0.0))
    start = max(0.0, min(float(skip_start or 0.0), total - 0.5))
    usable = max(0.5, total - start - max(0.0, float(skip_end or 0.0)))
    times = [round(start + usable * f, 3)
             for f in _FRACTIONS[:max(1, min(count, FRAME_COUNT))]]
    while len(times) < count:
        times.append(times[-1])
    return times[:count]


def build_contact_sheet(video: str, times: list[float], dest: str,
                        ratio: str = "9:16") -> str | None:
    """Render a numbered 3x2 contact sheet (frames 1..6) as one small JPEG."""
    ff = get_ffmpeg_bin()
    if not ff or not Path(video).is_file() or not times:
        return None
    tile_w = 160
    if ratio == "16:9":
        tile_h = 90
    elif ratio == "1:1":
        tile_h = 160
    else:
        tile_h = 284
    work = Path(dest).resolve().parent
    work.mkdir(parents=True, exist_ok=True)
    frames: list[str] = []
    try:
        for i, at in enumerate(times[:FRAME_COUNT]):
            frame = work / f"sheet_f_{i}.jpg"
            vf = (
                f"scale={tile_w}:{tile_h}:force_original_aspect_ratio=increase,"
                f"crop={tile_w}:{tile_h},"
                f"drawtext=text='{i + 1}':fontcolor=yellow:fontsize=30:"
                "borderw=3:bordercolor=black:box=1:boxcolor=black@0.65:"
                "boxborderw=6:x=6:y=6")
            subprocess.run(
                [ff, "-y", "-ss", str(max(0.0, float(at))), "-i", str(video),
                 "-frames:v", "1", "-vf", vf, "-q:v", "4", str(frame)],
                capture_output=True, timeout=30, check=True)
            if frame.is_file() and frame.stat().st_size > 0:
                frames.append(str(frame))
        if not frames:
            return None
        # tile always expects a full 3x2 grid: repeat the last good frame if
        # a seek at the very end of a clip failed.
        while len(frames) < FRAME_COUNT:
            frames.append(frames[-1])
        seq = work / "sheet_seq"
        seq.mkdir(exist_ok=True)
        for index, frame in enumerate(frames):
            shutil.copyfile(frame, seq / f"f_{index}.jpg")
        subprocess.run(
            [ff, "-y", "-framerate", "1", "-i", str(seq / "f_%d.jpg"),
             "-vf", "tile=3x2:padding=4:margin=4:color=0x101010",
             "-frames:v", "1", "-update", "1", "-q:v", "4", str(dest)],
            capture_output=True, timeout=60, check=True)
        if Path(dest).is_file() and Path(dest).stat().st_size > 1024:
            return dest
    except Exception:
        return None
    return None


def _clean_text(raw) -> str:
    text = " ".join(str(raw or "").split())
    text = "".join(c for c in text if c.isalnum() or c in " !?.,-'")
    text = " ".join(text.split())
    if len(text) > 30:
        text = text[:30].rsplit(" ", 1)[0].rstrip(" ,.-")
    return text[:30]


def _parse_choice(raw: str) -> tuple[int, str]:
    text = (raw or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\s*", "", text)
        text = re.sub(r"\s*```$", "", text).strip()
    match = re.search(r"\{.*\}", text, re.S)
    data = json.loads(match.group(0) if match else text)
    frame = int(data.get("frame"))
    if frame < 1 or frame > FRAME_COUNT:
        raise ValueError("frame out of range")
    return frame - 1, _clean_text(data.get("text", ""))


def _prompt(context: str, ratio: str) -> str:
    return (
        "You pick the cover frame for a viral short video. The image is a "
        "3x2 contact sheet of 6 frames numbered 1-6 (left to right, top to "
        "bottom) from ONE clip. Pick the single most scroll-stopping frame: "
        "clear face/emotion or dramatic action, sharp, well-lit, strong "
        "curiosity. Avoid blurry, dark, text-only or end-card frames. "
        "Also write short thumbnail overlay text: 2-4 words, no emoji, no "
        "quotes, no hashtags, same language as the context, curiosity gap, "
        "no spoilers. Context: " + (context or "short movie clip")[:240] +
        f". Aspect ratio: {ratio}. Reply STRICT JSON only: "
        '{"frame": <1-6>, "text": "<max 28 chars>"}'
    )


async def _gemini_vision(sheet: str, prompt: str, key: str, model: str) -> str:
    if not key:
        raise RuntimeError("gemini key missing")
    b64 = base64.b64encode(Path(sheet).read_bytes()).decode("ascii")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent")
    async with httpx.AsyncClient(timeout=45) as c:
        r = await c.post(url, params={"key": key}, json={
            "contents": [{"parts": [
                {"text": prompt},
                {"inline_data": {"mime_type": "image/jpeg", "data": b64}},
            ]}],
            "generationConfig": {"temperature": 0.3, "maxOutputTokens": 120,
                                 "responseMimeType": "application/json"}})
        r.raise_for_status()
        data = r.json()
    return data["candidates"][0]["content"]["parts"][0]["text"]


def _openai_vision_body(model: str, prompt: str, sheet: str,
                        *, json_mode: bool = True, max_tokens: int = 160) -> dict:
    b64 = base64.b64encode(Path(sheet).read_bytes()).decode("ascii")
    body = {
        "model": model, "temperature": 0.3, "max_tokens": max_tokens,
        "messages": [{"role": "user", "content": [
            {"type": "text", "text": prompt},
            {"type": "image_url", "image_url": {
                "url": f"data:image/jpeg;base64,{b64}"}},
        ]}],
    }
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    return body


def _completion_text(data: dict) -> str:
    content = (((data.get("choices") or [{}])[0].get("message") or {})
               .get("content"))
    if isinstance(content, list):
        content = "".join(
            str(part.get("text") or "") for part in content
            if isinstance(part, dict))
    return str(content or "")


async def _openai_vision(url: str, sheet: str, prompt: str, key: str,
                         model: str, *, json_mode: bool = True,
                         max_tokens: int = 160) -> str:
    if not key:
        raise RuntimeError("vision key missing")
    body = _openai_vision_body(model, prompt, sheet, json_mode=json_mode,
                               max_tokens=max_tokens)
    async with httpx.AsyncClient(timeout=45) as c:
        r = await c.post(url, headers={"Authorization": f"Bearer {key}"},
                         json=body)
        if (json_mode and r.status_code == 400
                and "response_format" in r.text):
            body.pop("response_format", None)
            r = await c.post(url, headers={"Authorization": f"Bearer {key}"},
                             json=body)
        r.raise_for_status()
        data = r.json()
    return _completion_text(data)


async def _groq_vision(sheet: str, prompt: str, key: str, model: str) -> str:
    return await _openai_vision(
        "https://api.groq.com/openai/v1/chat/completions",
        sheet, prompt, key, model, max_tokens=120)


async def _nova_vision(sheet: str, prompt: str, key: str, model: str) -> str:
    # Amazon Nova rejects response_format; JSON is requested in the prompt and
    # cleaned by _parse_choice (handles fenced JSON).
    return await _openai_vision(
        "https://api.nova.amazon.com/v1/chat/completions",
        sheet, prompt, key, model, json_mode=False, max_tokens=240)


async def choose_thumbnail(video: str, duration: float, *, context: str = "",
                           ratio: str = "9:16", skip_start: float = 0.0,
                           skip_end: float = 0.0) -> dict | None:
    """Pick frame + hook text with one small vision call.

    Returns ``{"frame", "time", "text", "provider"}``. Returns ``None`` when
    a contact sheet could not be built (caller keeps the old local thumbnail).
    When every AI provider fails, returns a deterministic midpoint fallback
    with empty text so publishing never blocks on the LLM.
    """
    ff = get_ffmpeg_bin()
    if not ff or not Path(video).is_file():
        return None
    times = candidate_times(duration, FRAME_COUNT,
                            skip_start=skip_start, skip_end=skip_end)
    work = tempfile.mkdtemp(prefix="hope_sheet_")
    try:
        sheet = await asyncio.to_thread(
            build_contact_sheet, video, times,
            str(Path(work) / "sheet.jpg"), ratio)
        if not sheet:
            return None
        prompt = _prompt(context, ratio)
        choice = None
        provider = ""
        try:
            from app.core.config import get_settings
            from app.infrastructure.credentials.runtime import with_credential

            s = get_settings()
            available = {
                "gemini": (
                    s.GEMINI_API_KEY,
                    getattr(s, "THUMBNAIL_VISION_MODEL",
                            "gemini-3.5-flash-lite"),
                    "THUMBNAIL_VISION_MODEL_FALLBACKS", _gemini_vision),
                "nova": (
                    getattr(s, "NOVA_API_KEY", ""),
                    getattr(s, "THUMBNAIL_VISION_NOVA_MODEL",
                            "nova-2-lite-v1"),
                    "THUMBNAIL_VISION_NOVA_MODEL_FALLBACKS", _nova_vision),
                "groq": (
                    s.GROQ_API_KEY,
                    getattr(s, "THUMBNAIL_VISION_GROQ_MODEL",
                            "meta-llama/llama-4-scout-17b-16e-instruct"),
                    "", _groq_vision),
            }
            wanted = [p.strip().lower() for p in str(
                getattr(s, "THUMBNAIL_VISION_PROVIDERS", "gemini,nova")
                or "gemini,nova").split(",") if p.strip()]
            for name in wanted:
                entry = available.get(name)
                if entry is None:
                    continue
                fallback_key, model, fallback_attr, adapter = entry
                models = [model]
                if fallback_attr:
                    models += [
                        m.strip() for m in str(getattr(
                            s, fallback_attr, "") or "").split(",")
                        if m.strip() and m.strip() != model]
                for candidate_model in models:
                    if not candidate_model:
                        continue
                    try:
                        raw = await with_credential(
                            name, fallback_key,
                            lambda key, _a=adapter, _m=candidate_model: _a(
                                sheet, prompt, key, _m))
                        idx, hook = _parse_choice(raw)
                        choice = (idx, hook)
                        provider = name
                        break
                    except Exception:
                        continue
                if choice is not None:
                    break
        except Exception:
            choice = None
        if choice is None:
            return {"frame": 2, "time": times[2], "text": "",
                    "provider": "fallback"}
        idx, hook = choice
        return {"frame": idx, "time": times[idx], "text": hook,
                "provider": provider}
    finally:
        shutil.rmtree(work, ignore_errors=True)
