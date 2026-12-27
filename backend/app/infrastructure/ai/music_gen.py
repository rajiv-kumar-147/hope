"""Original background music via Stability Stable Audio (optional).

No key / failure -> returns None; the reel is still assembled with voice only.
"""

from pathlib import Path

import httpx

from app.core.config import get_settings
from app.infrastructure.credentials.runtime import with_credential

_URL = "https://api.stability.ai/v2beta/audio/stable-audio-2/text-to-audio"


class _MusicProviderError(RuntimeError):
    """Key-level failure so the credential pool rotates to the next key."""

    def __init__(self, message: str, *, status_code: int = 0) -> None:
        super().__init__(message)
        self.status_code = int(status_code or 0)


async def _music_with_key(key: str, prompt: str, seconds: int,
                          dest: str) -> str | None:
    async with httpx.AsyncClient(timeout=180) as c:
        r = await c.post(_URL, headers={"Authorization": f"Bearer {key}",
                                        "Accept": "audio/*"},
                         files={"prompt": (None, prompt[:400]),
                                "duration": (None, str(max(10, min(190, seconds)))),
                                "output_format": (None, "mp3")})
        if r.status_code in (401, 402, 403, 408, 425, 429) or r.status_code >= 500:
            raise _MusicProviderError(
                f"stability audio {r.status_code}: {r.text[:160]}",
                status_code=r.status_code)
        if r.status_code != 200 or len(r.content) <= 4096:
            return None
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        Path(dest).write_bytes(r.content)
    return dest if Path(dest).stat().st_size > 4096 else None


async def generate_music(prompt: str, seconds: int, dest: str,
                         settings=None) -> str | None:
    s = settings or get_settings()
    if not s.MUSIC_ENABLED:
        return None
    if not s.STABILITY_API_KEY and not getattr(s, "CREDENTIALS_DATABASE_URL", ""):
        return None
    try:
        got = await with_credential(
            "stability", s.STABILITY_API_KEY,
            lambda key: _music_with_key(key, prompt, seconds, dest))
        return got or None
    except Exception:
        return None
