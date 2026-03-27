"""Gemini 1.5 Flash FREE tier (15 RPM) — primary enhancer.

REST docs: https://ai.google.dev/api/generate-content
No key -> raises so the factory falls back (never crashes the pipeline).
"""

import httpx

_MODEL = "gemini-1.5-flash"
_URL = f"https://generativelanguage.googleapis.com/v1beta/models/{_MODEL}:generateContent"


class GeminiAdapter:
    def __init__(self, api_key: str = "") -> None:
        self._key = api_key

    @property
    def configured(self) -> bool:
        return bool(self._key)

    async def enhance(self, raw: str, trend_context: str = "", style: str = "Cinematic") -> dict:
        if not self.configured:
            raise RuntimeError("GEMINI_API_KEY not configured")
        instruction = (
            "Rewrite this into a director-level text-to-video prompt "
            "(camera, lighting, motion, mood, viral hook first 3s). "
            f"Style: {style}. Trend context: {trend_context[:600]}. "
            f"Raw prompt: {raw[:600]}. Reply with the enhanced prompt only, ≤120 words."
        )
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(
                _URL,
                params={"key": self._key},
                json={"contents": [{"parts": [{"text": instruction}]}]},
            )
            r.raise_for_status()
            data = r.json()
        try:
            text = data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except (KeyError, IndexError, TypeError) as exc:
            raise RuntimeError(f"unexpected Gemini response: {str(data)[:300]}") from exc
        if not text:
            raise RuntimeError("empty Gemini response")
        return {"enhanced": text, "provider": "gemini"}


def build_gemini() -> GeminiAdapter:
    from app.core.config import get_settings

    return GeminiAdapter(get_settings().GEMINI_API_KEY)
