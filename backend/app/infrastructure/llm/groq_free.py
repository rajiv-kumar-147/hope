"""Groq Llama FREE tier — fallback enhancer.

OpenAI-compatible endpoint: https://api.groq.com/openai/v1/chat/completions
No key -> raises so the factory falls back to the offline template.
"""

import httpx

_URL = "https://api.groq.com/openai/v1/chat/completions"
_MODELS = ("openai/gpt-oss-20b", "llama-3.1-8b-instant", "qwen/qwen3.8-27b")


class GroqAdapter:
    def __init__(self, api_key: str = "") -> None:
        self._key = api_key

    @property
    def configured(self) -> bool:
        return bool(self._key)

    async def enhance(self, raw: str, trend_context: str = "", style: str = "Cinematic") -> dict:
        if not self.configured:
            raise RuntimeError("GROQ_API_KEY not configured")
        instruction = (
            "Rewrite this into a director-level text-to-video prompt "
            "(camera, lighting, motion, mood, viral hook first 3s). "
            f"Style: {style}. Trend context: {trend_context[:600]}. "
            f"Raw prompt: {raw[:600]}. Reply with the enhanced prompt only, ≤120 words."
        )
        async with httpx.AsyncClient(timeout=15) as c:
            for model in _MODELS:
                try:
                    r = await c.post(
                        _URL,
                        headers={"Authorization": f"Bearer {self._key}"},
                        json={
                            "model": model,
                            "messages": [{"role": "user", "content": instruction}],
                            "temperature": 0.7,
                            "max_tokens": 300,
                        },
                    )
                    r.raise_for_status()
                    data = r.json()
                    text = data["choices"][0]["message"]["content"].strip()
                    if text:
                        return {"enhanced": text, "provider": "groq"}
                except Exception:
                    continue
        raise RuntimeError("Groq response failed across models")


def build_groq() -> GroqAdapter:
    from app.core.config import get_settings

    return GroqAdapter(get_settings().GROQ_API_KEY)
