"""Text-to-speech for reel voiceover.

ElevenLabs = best English quality. SarvamAI = Indic/Indian-English voices.
Per-scene synthesis gives exact image/voice sync without forced alignment.

Two hard guarantees learned from production:
- ElevenLabs "library" voices return HTTP 402 on free plans. The configured
  voice is therefore tried first, then a chain of premade/free voices.
- A silent fallback is worse than a failed job. Every generated file is
  volume-checked; if no audible voice is produced the job fails loudly.
"""

import base64
import io
import re
import subprocess
import wave
from pathlib import Path

import httpx

from app.core.config import get_settings
from app.infrastructure.clippers.ffmpeg_clipper import get_ffmpeg_bin
from app.infrastructure.credentials.runtime import (
    with_credential, with_credential_meta)
from app.infrastructure.credentials.store import (balance_value,
                                                   credential_tier_rank)

_ELEVEN = "https://api.elevenlabs.io/v1/text-to-speech"
_SARVAM = "https://api.sarvam.ai/text-to-speech"
_DEEPGRAM = "https://api.deepgram.com/v1/speak"
_LANG = {"en": "en-IN", "hi": "hi-IN", "hinglish": "hi-IN"}


class _TTSCredentialUnavailable(RuntimeError):
    """Tell the credential pool to rotate after a key produced no audio."""

    status_code = 402
    retry_after = 6 * 3600


async def _require_audio(awaitable) -> bool:
    """Convert a provider's False result into a key-rotation signal."""
    if await awaitable:
        return True
    raise _TTSCredentialUnavailable("credential produced no usable audio")


def _csv(raw: str) -> list[str]:
    return [p.strip() for p in str(raw or "").split(",") if p.strip()]


def _unique(values: list[str]) -> list[str]:
    seen: set[str] = set()
    out: list[str] = []
    for value in values:
        if value and value not in seen:
            seen.add(value)
            out.append(value)
    return out


def _eleven_plan(settings, cred) -> tuple[list[str], list[str]]:
    """Pick the voice/model chain that this key's plan can actually use.

    Free keys: premade/free voices + multilingual v2.
    PAYG/Starter/Creator/Business: premium library voice + eleven_v3 first,
    then the same free-safe chain as a fallback.
    """
    free_voices = _unique(
        [settings.ELEVENLABS_VOICE_ID]
        + _csv(getattr(settings, "ELEVENLABS_VOICE_FALLBACKS", "")))
    free_models = _unique(
        [settings.ELEVENLABS_MODEL]
        + _csv(getattr(settings, "ELEVENLABS_MODEL_FALLBACKS", "")))
    tier = getattr(cred, "tier", "") if cred is not None else ""
    if credential_tier_rank(tier) < 2:
        return free_voices, free_models
    premium_voice = getattr(settings, "ELEVENLABS_PREMIUM_VOICE_ID", "")
    premium_model = getattr(settings, "ELEVENLABS_PREMIUM_MODEL", "")
    return (_unique([premium_voice] + free_voices),
            _unique([premium_model] + free_models))


def _write_wav(raw: bytes, dest: str) -> bool:
    """Write Sarvam audio bytes, preserving the real WAV format.

    Modern Sarvam responses are RIFF/WAV. Older/raw-PCM responses are
    re-wrapped with their original channels, sample width and sample rate so
    the voice never plays at the wrong speed/pitch.
    """
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    if raw[:4] in (b"RIFF", b"ID3") or raw[:2] in (b"\xff\xfb", b"\xff\xf3"):
        Path(dest).write_bytes(raw)
        return len(raw) > 1024
    try:
        with wave.open(io.BytesIO(raw), "rb") as w:
            channels = w.getnchannels()
            width = w.getsampwidth()
            rate = w.getframerate()
            data = w.readframes(w.getnframes())
        with wave.open(dest, "wb") as w:
            w.setnchannels(channels)
            w.setsampwidth(width)
            w.setframerate(rate)
            w.writeframes(data)
        return True
    except Exception:
        Path(dest).write_bytes(raw)
        return Path(dest).stat().st_size > 1024


def _mean_volume_db(path: str) -> float | None:
    """Return ffmpeg's mean_volume for a file, or None if probing failed."""
    ff = get_ffmpeg_bin()
    if not ff or not Path(path).is_file():
        return None
    try:
        r = subprocess.run(
            [ff, "-hide_banner", "-i", path, "-af", "volumedetect",
             "-f", "null", "-"],
            capture_output=True, text=True, timeout=60)
        match = re.search(r"mean_volume:\s*(-?[\d.]+)\s*dB", r.stderr or "")
        return float(match.group(1)) if match else None
    except Exception:
        return None


def is_audible(path: str, min_db: float = -45.0) -> bool:
    """True only when the file exists and is not a silent/near-silent track."""
    try:
        if not Path(path).is_file() or Path(path).stat().st_size < 2048:
            return False
    except OSError:
        return False
    mean = _mean_volume_db(path)
    if mean is None:
        # ffmpeg missing: fall back to a size heuristic, but never accept a
        # tiny file that is almost certainly an empty/silent encoding.
        return Path(path).stat().st_size > 8192
    return mean > float(min_db)


async def _eleven(text: str, dest: str, key: str, voices: list[str],
                  models: list[str]) -> bool:
    if not key:
        return False
    last_error = ""
    async with httpx.AsyncClient(timeout=90) as c:
        for model in models:
            for voice in voices:
                url = f"{_ELEVEN}/{voice}?output_format=mp3_44100_128"
                r = await c.post(
                    url, headers={"xi-api-key": key,
                                  "Accept": "audio/mpeg"},
                    json={"text": text[:2500], "model_id": model,
                          "voice_settings": {"stability": 0.45,
                                             "similarity_boost": 0.8,
                                             "style": 0.15,
                                             "use_speaker_boost": True}})
                if r.status_code == 200 and len(r.content) > 2048:
                    Path(dest).parent.mkdir(parents=True, exist_ok=True)
                    Path(dest).write_bytes(r.content)
                    if is_audible(dest):
                        return True
                    last_error = "silent_audio"
                    continue
                # 401/403/429/5xx are key-level problems: raise so the
                # credential pool rotates to the next key.
                if r.status_code in (401, 403, 408, 425, 429,
                                     500, 502, 503, 504):
                    r.raise_for_status()
                # 400/402/404 usually mean this key cannot use this voice
                # (free-tier library voice); try the next voice/model.
                last_error = f"{r.status_code}"
    if last_error:
        return False
    return False


async def _sarvam(text: str, dest: str, key: str, speakers: list[str],
                  models: list[str], language: str) -> bool:
    if not key:
        return False
    async with httpx.AsyncClient(timeout=90) as c:
        # Model must be the outer loop: speakers are model-specific, so we
        # exhaust the compatible speaker list before falling back to v2.
        for model in models:
            for speaker in speakers:
                r = await c.post(
                    _SARVAM, headers={"api-subscription-key": key},
                    json={"inputs": [text[:2500]],
                          "target_language_code": _LANG.get(language, "en-IN"),
                          "speaker": speaker, "model": model,
                          "speech_sample_rate": 22050,
                          "enable_preprocessing": True})
                if r.status_code == 200:
                    data = r.json()
                    audios = data.get("audios") or []
                    if audios and _write_wav(base64.b64decode(audios[0]),
                                             dest):
                        if is_audible(dest):
                            return True
                    continue
                if r.status_code in (401, 403, 408, 425, 429,
                                     500, 502, 503, 504):
                    r.raise_for_status()
                # 400 "speaker/model not compatible": try the next pair.
    return False


async def _deepgram(text: str, dest: str, key: str,
                    models: list[str]) -> bool:
    """Deepgram Aura TTS. Returns MP3 directly on 200."""
    if not key:
        return False
    async with httpx.AsyncClient(timeout=90) as c:
        for model in models:
            r = await c.post(
                _DEEPGRAM, headers={"Authorization": f"Token {key}",
                                    "Content-Type": "application/json"},
                params={"model": model}, json={"text": text[:2500]})
            if r.status_code == 200 and len(r.content) > 2048:
                Path(dest).parent.mkdir(parents=True, exist_ok=True)
                Path(dest).write_bytes(r.content)
                if is_audible(dest):
                    return True
                continue
            # Auth, quota, rate-limit and server errors are key-level: raise
            # so the credential pool rotates to the next Deepgram key.
            if r.status_code in (401, 402, 403, 408, 425, 429,
                                 500, 502, 503, 504):
                r.raise_for_status()
    return False


def _silence(text: str, dest: str) -> bool:
    """Last-resort placeholder. Disabled by default (TTS_ALLOW_SILENCE)."""
    ff = get_ffmpeg_bin()
    if not ff:
        return False
    words = max(1, len(text.split()))
    dur = max(2.5, min(20.0, words / 2.6 + 0.8))
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    try:
        r = subprocess.run(
            [ff, "-y", "-f", "lavfi", "-i", "anullsrc=r=44100:cl=mono",
             "-t", f"{dur:.2f}", "-q:a", "9", "-acodec", "libmp3lame", dest],
            capture_output=True, timeout=60)
        return r.returncode == 0 and Path(dest).stat().st_size > 512
    except Exception:
        return False


async def synthesize(texts: list[str], out_dir: str, language: str = "en",
                      settings=None) -> list[dict]:
    s = settings or get_settings()
    Path(out_dir).mkdir(parents=True, exist_ok=True)
    order = [p.strip().lower() for p in (s.TTS_PROVIDERS or "").split(",")
             if p.strip()]
    if language.lower() in ("hi", "hinglish"):
        order = sorted(order, key=lambda p: 0 if p == "sarvam" else 1)

    speakers = _unique([s.SARVAM_SPEAKER]
                       + _csv(getattr(s, "SARVAM_SPEAKER_FALLBACKS", "")))
    sarvam_models = _unique([s.SARVAM_MODEL]
                            + _csv(getattr(s, "SARVAM_MODEL_FALLBACKS", "")))
    deepgram_models = _unique(
        [getattr(s, "DEEPGRAM_TTS_MODEL", "aura-asteria-en")]
        + _csv(getattr(s, "DEEPGRAM_TTS_MODEL_FALLBACKS", "")))
    min_db = float(getattr(s, "TTS_MIN_MEAN_VOLUME_DB", -45.0))
    allow_silence = bool(getattr(s, "TTS_ALLOW_SILENCE", False))

    rows: list[dict] = []
    for i, text in enumerate(texts):
        dest = str(Path(out_dir) / f"voice-{i + 1:02d}.mp3")
        done = False
        used = ""
        last_error = ""
        for name in order:
            try:
                if name == "elevenlabs":
                    async def _one(key, cred):
                        remaining = balance_value(getattr(cred, "balance", ""))
                        if 0 <= remaining < len(text):
                            raise _TTSCredentialUnavailable(
                                "recorded character balance is too low")
                        voices, models = _eleven_plan(s, cred)
                        return await _require_audio(
                            _eleven(text, dest, key, voices, models))

                    done = await with_credential_meta(
                        "elevenlabs", s.ELEVENLABS_API_KEY, _one)
                elif name == "sarvam":
                    done = await with_credential(
                        "sarvam", s.SARVAM_API_KEY,
                        lambda key: _require_audio(_sarvam(
                            text, dest, key, speakers, sarvam_models,
                            language)))
                elif name == "deepgram":
                    done = await with_credential(
                        "deepgram", getattr(s, "DEEPGRAM_API_KEY", ""),
                        lambda key: _require_audio(
                            _deepgram(text, dest, key, deepgram_models)))
            except Exception as exc:
                # Never include the key or full URL in the job error.
                last_error = f"{name}:{type(exc).__name__}"
                done = False
            if done and not is_audible(dest, min_db):
                done = False
                last_error = f"{name}:silent_audio"
            if done:
                used = name
                break
        if not done and allow_silence and _silence(text, dest):
            done, used = True, "silent"
        if not done:
            detail = f" ({last_error})" if last_error else ""
            raise RuntimeError(
                "no audible TTS provider produced speech"
                f"{detail}; check ELEVENLABS_VOICE_ID / "
                "ELEVENLABS_API_KEY, SARVAM_API_KEY or DEEPGRAM_API_KEY")
        rows.append({"path": dest, "provider": used, "text": text})
    return rows
