"""Original background music via Stability Stable Audio (optional).

No key / failure -> returns None; the reel is still assembled with voice only.
"""

from pathlib import Path

import httpx

from app.core.config import get_settings
from app.infrastructure.credentials.runtime import api_key as pool_key

_URL = "https://api.stability.ai/v2beta/audio/stable-audio-2/text-to-audio"


async def generate_music(prompt: str, seconds: int, dest: str,
                         settings=None) -> str | None:
    s = settings or get_settings()
    key = pool_key("stability", s.STABILITY_API_KEY)
    if not (s.MUSIC_ENABLED and key):
        return None
    try:
        async with httpx.AsyncClient(timeout=180) as c:
            r = await c.post(_URL, headers={"Authorization": f"Bearer {key}",
                                            "Accept": "audio/*"},
                             files={"prompt": (None, prompt[:400]),
                                    "duration": (None, str(max(10, min(190, seconds)))),
                                    "output_format": (None, "mp3")})
            if r.status_code != 200:
                return None
            Path(dest).parent.mkdir(parents=True, exist_ok=True)
            Path(dest).write_bytes(r.content)
        return dest if Path(dest).stat().st_size > 4096 else None
    except Exception:
        return None
