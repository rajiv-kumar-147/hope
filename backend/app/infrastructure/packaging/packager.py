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
    "You write viral short-form packaging. Context: {context}. "
    "Platform: {platform}. Reply with STRICT JSON only, no markdown: "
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
    desc = (f"{hook}. {context[:140]}".strip() + " Follow for daily drops! "
            "Like + subscribe for more.")[:250]
    base = re.findall(r"[A-Za-z0-9]+", f"{title} {context}".lower())
    tags = _clean_tags(base, platform)
    while len(tags) < 8:  # guarantee minimum without keys
        for g in GENERIC_TAGS:
            if g not in tags:
                tags.append(g)
            if len(tags) >= 8:
                break
    return {"title": ptitle, "description": desc, "hashtags": tags[:12],
            "cta": "Follow for daily drops!", "best_post_time": "18:00",
            "provider": "template"}
