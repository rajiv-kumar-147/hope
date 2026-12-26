"""Groq Llama FREE tier - fallback enhancer.

OpenAI-compatible endpoint: https://api.groq.com/openai/v1/chat/completions
No key -> raises so the factory falls back to the offline template.
"""

import httpx

from app.infrastructure.credentials.runtime import api_key, with_credential

_URL = "https://api.groq.com/openai/v1/chat/completions"
_MODELS = ("openai/gpt-oss-20b", "llama-3.1-8b-instant", "qwen/qwen3.8-27b")


class GroqAdapter:
    def __init__(self, api_key: str = "") -> None:
        self._key = api_key

    @property
    def configured(self) -> bool:
        return bool(api_key("groq", self._key))

    async def chat(self, prompt: str, *, system: str = "",
                   max_tokens: int = 160) -> str:
        """Small, bounded chat completion for the Telegram assistant."""
        if not self.configured:
            raise RuntimeError("GROQ_API_KEY not configured")
        return await with_credential(
            "groq", self._key,
            lambda key: self._chat_with_key(
                key, prompt, system=system, max_tokens=max_tokens))

    async def _chat_with_key(self, key: str, prompt: str, *, system: str = "",
                             max_tokens: int = 160) -> str:
        if not key:
            raise RuntimeError("GROQ_API_KEY not configured")
        messages = []
        if system:
            messages.append({"role": "system", "content": system[:1200]})
        messages.append({"role": "user",
                         "content": (prompt or "").strip()[:2000]})
        last: Exception | None = None
        async with httpx.AsyncClient(timeout=20) as c:
            for model in _MODELS:
                try:
                    r = await c.post(
                        _URL,
                        headers={"Authorization": f"Bearer {key}"},
                        json={"model": model, "messages": messages,
                              "temperature": 0.4,
                              "max_tokens": max(32, min(300,
                                                        int(max_tokens)))},
                    )
                    r.raise_for_status()
                    text = r.json()["choices"][0]["message"]["content"].strip()
                    if text:
                        return text
                except Exception as exc:
                    last = exc
                    continue
        if last is not None:
            raise last
        raise RuntimeError("Groq chat failed across models")

    async def enhance(self, raw: str, trend_context: str = "",
                      style: str = "Cinematic") -> dict:
        if not self.configured:
            raise RuntimeError("GROQ_API_KEY not configured")
        return await with_credential(
            "groq", self._key,
            lambda key: self._enhance_with_key(
                key, raw, trend_context=trend_context, style=style))

    async def _enhance_with_key(self, key: str, raw: str,
                                trend_context: str = "",
                                style: str = "Cinematic") -> dict:
        instruction = (
            "Rewrite this into a director-level text-to-video prompt "
            "(camera, lighting, motion, mood, viral hook first 3s). "
            f"Style: {style}. Trend context: {trend_context[:600]}. "
            f"Raw prompt: {raw[:600]}. Reply with the enhanced prompt only, "
            "<=120 words."
        )
        last: Exception | None = None
        async with httpx.AsyncClient(timeout=15) as c:
            for model in _MODELS:
                try:
                    r = await c.post(
                        _URL,
                        headers={"Authorization": f"Bearer {key}"},
                        json={
                            "model": model,
                            "messages": [{"role": "user",
                                          "content": instruction}],
                            "temperature": 0.7,
                            "max_tokens": 300,
                        },
                    )
                    r.raise_for_status()
                    data = r.json()
                    text = data["choices"][0]["message"]["content"].strip()
                    if text:
                        return {"enhanced": text, "provider": "groq"}
                except Exception as exc:
                    last = exc
                    continue
        if last is not None:
            raise last
        raise RuntimeError("Groq response failed across models")


def build_groq() -> GroqAdapter:
    from app.core.config import get_settings

    return GroqAdapter(get_settings().GROQ_API_KEY)
