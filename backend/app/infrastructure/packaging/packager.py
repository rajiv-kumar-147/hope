"""Viral packager: title/description/hashtags/cta/best_post_time.

Provider order Gemini FREE -> Groq FREE -> offline template (myidea.md §5
Module 5). LLM is asked for strict JSON; anything unparseable falls through
to the next provider so the pipeline never breaks without keys.
"""

import json
import re

import httpx

PLATFORMS = ("youtube", "instagram", "tiktok", "facebook", "telegram")
PLATFORM_TAG = {"youtube": "shorts", "instagram": "reels",
                "tiktok": "fyp", "facebook": "viral", "telegram": "movies"}
GENERIC_TAGS = ["viral", "trending", "mustwatch", "cinematic",
                "shorts", "reels", "fyp", "epic"]

_INSTRUCTION = (
    "You are a top short-form growth editor. Context: {context}. "
    "Platform: {platform}. Write packaging that stops the scroll in the "
    "first 2 seconds: a curiosity-gap hook with stakes, no spoilers, and "
    "no generic 'viral clip' wording. The description must make viewers "
    "want the full video and end with a clear CTA. "
    "Reply with STRICT JSON only, no markdown: "
    '\'{{"title": "<=100 chars hook>", '
    '"description": "<=250 chars + CTA>", '
    '"hashtags": ["8-12 lowercase tags without #"], '
    '"cta": "<short call to action>", '
    '"best_post_time": "<HH:MM local>"}}\'')


def _clean_tags(raw, platform: str) -> list[str]:
    want = PLATFORM_TAG.get(platform, "viral")
    tags: list[str] = [want]  # platform tag guaranteed even at the 12-cap
    for t in raw or []:
        if len(tags) >= 12:
            break
        t = re.sub(r"[^a-z0-9]", "", str(t).lower().strip("# "))
        if len(t) >= 3 and t not in tags:
            tags.append(t)
    for g in GENERIC_TAGS:
        if len(tags) >= 12:
            break
        if g not in tags:
            tags.append(g)
    return tags[:12]


def template_package(title: str, context: str = "", platform: str = "youtube") -> dict:
    platform = (platform or "youtube").lower()
    if platform not in PLATFORMS:
        platform = "youtube"
    hook = (title or context or "viral moment").strip()
    hook = re.sub(r"\s+", " ", hook)[:70]
    ptitle = f"{hook} \U0001f631 #{PLATFORM_TAG[platform]}"[:100]
    desc = (
        f"{hook}. Watch till the end. "
        "Follow for daily drops!")[:250]
    base = re.findall(r"[A-Za-z0-9]+", f"{title} {context}".lower())
    tags = _clean_tags(base, platform)
    while len(tags) < 8:  # guarantee minimum without keys
        for g in GENERIC_TAGS:
            if g not in tags:
                tags.append(g)
            if len(tags) >= 8:
                break
    return {"title": ptitle, "description": desc, "hashtags": tags[:12],
            "cta": "Watch till the end",
            "best_post_time": "18:00",
            "provider": "template"}


def _parse_llm_json(text: str, platform: str) -> dict:
    text = (text or "").strip()
    if text.startswith("```"):
        text = re.sub(r"^```[a-zA-Z]*\n?", "", text)
        text = re.sub(r"\n?```$", "", text).strip()
    data = json.loads(text)
    title = str(data.get("title", ""))[:100] or "Viral clip"
    desc = str(data.get("description", ""))[:250]
    tags = _clean_tags(data.get("hashtags", []), platform)
    if len(tags) < 8:
        tags = _clean_tags(tags + GENERIC_TAGS, platform)
    return {"title": title, "description": desc, "hashtags": tags,
            "cta": str(data.get("cta", ""))[:120],
            "best_post_time": str(data.get("best_post_time", "18:00"))[:5]}


class Packager:
    def __init__(self, gemini_key: str = "", groq_key: str = "") -> None:
        self._gemini_key = gemini_key
        self._groq_key = groq_key

    async def package(self, title: str, context: str = "",
                      platform: str = "youtube") -> dict:
        platform = (platform or "youtube").lower()
        if platform not in PLATFORMS:
            platform = "youtube"
        prompt = _INSTRUCTION.format(
            context=f"{title} | {(context or '')[:400]}", platform=platform)
        if self._gemini_key:
            try:
                async with httpx.AsyncClient(timeout=15) as c:
                    r = await c.post(
                        "https://generativelanguage.googleapis.com/v1beta/"
                        "models/gemini-1.5-flash:generateContent",
                        params={"key": self._gemini_key},
                        json={"contents": [{"parts": [{"text": prompt}]}]})
                    r.raise_for_status()
                    text = r.json()["candidates"][0]["content"]["parts"][0]["text"]
                out = _parse_llm_json(text, platform)
                return {**out, "provider": "gemini"}
            except Exception:
                pass
        if self._groq_key:
            for model in ("openai/gpt-oss-20b", "llama-3.1-8b-instant", "qwen/qwen3.8-27b"):
                try:
                    async with httpx.AsyncClient(timeout=15) as c:
                        r = await c.post(
                            "https://api.groq.com/openai/v1/chat/completions",
                            headers={"Authorization": f"Bearer {self._groq_key}"},
                            json={"model": model,
                                  "messages": [{"role": "user", "content": prompt}],
                                  "temperature": 0.7, "max_tokens": 350})
                        r.raise_for_status()
                        text = r.json()["choices"][0]["message"]["content"]
                    out = _parse_llm_json(text, platform)
                    return {**out, "provider": "groq"}
                except Exception:
                    continue
        return template_package(title, context, platform)


def build_packager() -> Packager:
    from app.core.config import get_settings
    from app.infrastructure.credentials.runtime import api_key as pool_key

    s = get_settings()
    return Packager(pool_key("gemini", s.GEMINI_API_KEY),
                    pool_key("groq", s.GROQ_API_KEY))
