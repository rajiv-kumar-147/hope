"""TTS credential rotation when an authenticated key cannot make audio."""

import asyncio
from types import SimpleNamespace

from app.infrastructure.ai import tts
from app.infrastructure.credentials.store import Credential


def test_elevenlabs_false_result_rotates_to_next_key(tmp_path, monkeypatch):
    settings = SimpleNamespace(
        TTS_PROVIDERS="elevenlabs",
        ELEVENLABS_API_KEY="env-fallback",
        ELEVENLABS_VOICE_ID="free-voice",
        ELEVENLABS_VOICE_FALLBACKS="",
        ELEVENLABS_MODEL="eleven_multilingual_v2",
        ELEVENLABS_MODEL_FALLBACKS="",
        ELEVENLABS_PREMIUM_VOICE_ID="premium-voice",
        ELEVENLABS_PREMIUM_MODEL="eleven_v3",
        SARVAM_SPEAKER="priya", SARVAM_SPEAKER_FALLBACKS="",
        SARVAM_MODEL="bulbul:v3", SARVAM_MODEL_FALLBACKS="",
        DEEPGRAM_TTS_MODEL="aura-asteria-en",
        DEEPGRAM_TTS_MODEL_FALLBACKS="",
        TTS_MIN_MEAN_VOLUME_DB=-45.0, TTS_ALLOW_SILENCE=False,
    )
    credentials = [
        Credential(id="one", provider="elevenlabs", key="low-key",
                   tier="free", balance="14 chars"),
        Credential(id="two", provider="elevenlabs", key="live-key",
                   tier="creator", balance="9999 chars"),
    ]
    tried = []

    async def fake_eleven(text, dest, key, voices, models):
        tried.append(key)
        return key == "live-key"

    async def fake_with_meta(provider, fallback, operation):
        last = None
        for cred in credentials:
            try:
                return await operation(cred.key, cred)
            except Exception as exc:
                last = exc
        raise last

    monkeypatch.setattr(tts, "_eleven", fake_eleven)
    monkeypatch.setattr(tts, "with_credential_meta", fake_with_meta)
    monkeypatch.setattr(tts, "is_audible", lambda *args, **kwargs: True)

    rows = asyncio.run(tts.synthesize(
        ["Authorized voice test"], str(tmp_path), language="en",
        settings=settings))
    # The 14-character key is rejected from DB metadata without spending an
    # ElevenLabs request; synthesis starts with the sufficiently funded key.
    assert tried == ["live-key"]
    assert rows[0]["provider"] == "elevenlabs"
