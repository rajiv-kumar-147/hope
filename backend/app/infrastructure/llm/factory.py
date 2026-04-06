"""Enhance factory: Gemini FREE -> Groq FREE -> offline template.

Order and 429/quota handling per myidea.md §5 Module 5.
The template NEVER needs a key, so the pipeline never breaks.
"""

import re

from app.infrastructure.llm.gemini_free import GeminiAdapter
from app.infrastructure.llm.groq_free import GroqAdapter

_STOP = {"the", "and", "for", "with", "this", "that", "from", "have", "movie", "video"}


def keywords_of(*texts: str, limit: int = 10) -> list[str]:
    words: dict[str, int] = {}
    order: list[str] = []
    for t in texts:
        for w in re.findall(r"[A-Za-z0-9#]+", (t or "").lower()):
            w = w.strip("#")
            if len(w) < 4 or w in _STOP:
                continue
            if w not in words:
                words[w] = 0
                order.append(w)
            words[w] += 1
    ranked = sorted(order, key=lambda w: words[w], reverse=True)
    return ranked[:limit]


def template_enhance(raw: str, trend_context: str = "", style: str = "Cinematic") -> dict:
    hook = (raw or "").strip()[:140] or "viral moment"
    ctx = (trend_context or "").strip()[:200]
    enhanced = (
        f"{style} short-form video: {hook}. "
        f"Hook in first 3s with bold on-screen title. "
        f"Camera: dynamic push-in, eye-level close-ups; "
        f"lighting: high-contrast {style.lower()} grade; "
        f"motion: quick cuts on beat, subtle zoom. "
        + (f"Trend angle: {ctx}. " if ctx else "")
        + "Mood: energetic, loopable ending for rewatch."
    )
    shots = [
        f"0-3s HOOK: {hook}",
        f"3-7s ESTABLISH: {style} wide shot, subject in motion",
        "7s-end PAYOFF + loop hook: freeze-frame title card",
    ]
    return {
        "enhanced": enhanced,
        "shot_list": shots,
        "viral_keywords": keywords_of(raw, trend_context),
        "provider": "template",
    }


class EnhanceFactory:
    def __init__(self, gemini: GeminiAdapter | None = None, groq: GroqAdapter | None = None) -> None:
        self._gemini = gemini or GeminiAdapter()
        self._groq = groq or GroqAdapter()

    async def enhance(self, raw: str, trend_context: str = "", style: str = "Cinematic") -> dict:
        if not (raw or "").strip():
            raise ValueError("raw prompt is empty")
        last_err = ""
        for adapter in (self._gemini, self._groq):
            try:
                got = await adapter.enhance(raw, trend_context, style)
                text = got["enhanced"]
                return {
                    "enhanced": text,
                    "shot_list": [
                        "0-3s HOOK: bold title over action",
                        "3-7s ESTABLISH: subject in motion",
                        "7s-end PAYOFF + loop hook",
                    ],
                    "viral_keywords": keywords_of(raw, trend_context, text),
                    "provider": got["provider"],
                }
            except Exception as exc:  # 429/quota/no-key -> try next
                last_err = str(exc)[:200]
                continue
        out = template_enhance(raw, trend_context, style)
        if last_err:
            out["fallback_reason"] = last_err[:200]
        return out


def build_enhancer() -> EnhanceFactory:
    from app.infrastructure.llm.gemini_free import build_gemini
    from app.infrastructure.llm.groq_free import build_groq

    return EnhanceFactory(build_gemini(), build_groq())
