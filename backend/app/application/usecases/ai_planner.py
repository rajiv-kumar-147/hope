"""LLM fallback planner for arbitrary Telegram AI-mode requests.

Deterministic parsing stays first. This module only runs when
``parse_ai_intent`` returns ``unsupported``, and it may only choose one of
Hope's existing, confirmation-gated actions. It cannot approve, publish,
delete, or execute free-form code.
"""

from __future__ import annotations

import json
import re

from app.core.config import get_settings
from app.infrastructure.ai import script_writer as sw
from app.infrastructure.credentials.runtime import with_credential

_ACTIONS = {
    "reel", "movie", "continue", "trending", "status", "jobs",
    "settings", "help", "chat", "unsupported",
}
_ALIASES = {
    "faceless": "reel", "reel_video": "reel", "short": "reel",
    "video": "reel", "movie_clip": "movie", "clip": "movie",
    "resume": "continue", "next": "continue",
}

_SYSTEM = """You are the intent router for Hope, a movie-to-reels assistant.
Return STRICT JSON only. Choose exactly one action:
- "reel": create an AI faceless short video/reel (topic, language, seconds)
- "movie": search a movie/series and cut a clip (query, min_len, max_len, count in seconds)
- "continue": continue the last saved movie sequence (query optional, count optional 1-10 parts)
- "trending": show trending movies
- "status": show current job/sequence progress
- "jobs": list recent jobs
- "settings": show defaults
- "help": explain commands
- "chat": answer a general question that needs no tool (put answer in "reply")
- "unsupported": anything else, especially publish/delete/approve/payment requests

Schema:
{"action":"...", "topic":"", "language":"hi|en|hinglish", "seconds":24,
 "scenes":4, "query":"", "min_len":0, "max_len":0, "count":1,
 "reply":""}

Rules:
- Never claim an action already happened.
- Never invent a movie title; leave query empty if the user did not name one.
- "make a reel about discipline" -> reel with topic "discipline".
- "next part of Interstellar" -> continue with query "Interstellar".
- Asking what you can do -> help.
- Publishing, approving, deleting files, or changing credentials -> unsupported.
- Keep reply under 70 words and in the user's language."""


def _clean(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip()


def _clamp(value, low: int, high: int, default: int = 0) -> int:
    try:
        number = int(value)
    except (TypeError, ValueError):
        return default
    return max(low, min(high, number))


def _parse_json(text: str) -> dict:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?", "", text, flags=re.I | re.M).strip()
    text = re.sub(r"```$", "", text, flags=re.M).strip()
    start, end = text.find("{"), text.rfind("}")
    if start >= 0 and end > start:
        text = text[start:end + 1]
    data = json.loads(text)
    if not isinstance(data, dict):
        raise ValueError("planner did not return an object")
    return data


def normalize_plan(data: dict) -> dict | None:
    """Validate/clamp untrusted planner JSON into a known intent."""
    if not isinstance(data, dict):
        return None
    action = _clean(data.get("action")).lower()
    action = _ALIASES.get(action, action)
    if action not in _ACTIONS:
        return None
    if action == "unsupported":
        return {"kind": "unsupported", "via": "planner"}
    if action == "chat":
        reply = _clean(data.get("reply"))[:700]
        if not reply:
            return None
        return {"kind": "chat", "reply": reply, "via": "planner"}
    if action == "help":
        return {"kind": "help", "via": "planner"}
    if action in ("trending", "status", "jobs", "settings"):
        return {"kind": action, "via": "planner"}
    if action == "continue":
        return {"kind": "continue", "query": _clean(data.get("query"))[:120],
                "count": _clamp(data.get("count"), 1, 10, 0),
                "via": "planner"}
    if action == "movie":
        min_len = _clamp(data.get("min_len"), 3, 900, 0)
        max_len = _clamp(data.get("max_len"), 3, 900, 0)
        if min_len and max_len and max_len < min_len:
            min_len, max_len = max_len, min_len
        return {
            "kind": "movie",
            "query": _clean(data.get("query"))[:120],
            "min_len": min_len,
            "max_len": max_len,
            "long": bool(min_len and min_len >= 600),
            "count": _clamp(data.get("count"), 1, 10, 0),
            "via": "planner",
        }
    language = _clean(data.get("language")).lower()
    if language not in ("hi", "en", "hinglish"):
        language = "hi"
    return {
        "kind": "reel",
        "topic": _clean(data.get("topic"))[:160],
        "language": language,
        "seconds": _clamp(data.get("seconds"), 15, 90, 0),
        "scenes": _clamp(data.get("scenes"), 3, 8, 4),
        "via": "planner",
    }


async def _ask(text: str, s) -> str:
    prompt = f"{_SYSTEM}\n\nUser message: {text[:500]}"
    providers = [p.strip().lower() for p in (s.SCRIPT_PROVIDERS or "").split(",")
                 if p.strip()]
    last: Exception | None = None
    for name in providers:
        try:
            if name == "groq":
                return await with_credential(
                    "groq", s.GROQ_API_KEY,
                    lambda key: sw._groq(prompt, key, s.GROQ_SCRIPT_MODEL))
            if name == "gemini":
                return await with_credential(
                    "gemini", s.GEMINI_API_KEY,
                    lambda key: sw._gemini(prompt, key, s.GEMINI_SCRIPT_MODEL))
            if name == "cohere":
                return await with_credential(
                    "cohere", s.COHERE_API_KEY,
                    lambda key: sw._cohere(prompt, key, s.COHERE_SCRIPT_MODEL))
            if name == "cerebras":
                return await with_credential(
                    "cerebras", s.CEREBRAS_API_KEY,
                    lambda key: sw._cerebras(prompt, key, s.CEREBRAS_SCRIPT_MODEL))
            if name == "nvidia":
                return await with_credential(
                    "nvidia", getattr(s, "NVIDIA_API_KEY", ""),
                    lambda key: sw._nvidia(
                        prompt, key, getattr(
                            s, "NVIDIA_SCRIPT_MODEL",
                            "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"),
                        max_tokens=600, json_mode=True,
                        fallbacks=getattr(s, "NVIDIA_SCRIPT_MODEL_FALLBACKS", "")))
            if name == "nova":
                return await with_credential(
                    "nova", getattr(s, "NOVA_API_KEY", ""),
                    lambda key: sw._nova(
                        prompt, key, getattr(
                            s, "NOVA_SCRIPT_MODEL", "nova-2-lite-v1"),
                        max_tokens=600, json_mode=True,
                        fallbacks=getattr(s, "NOVA_SCRIPT_MODEL_FALLBACKS", "")))
        except Exception as exc:
            last = exc
            continue
    if last is not None:
        raise last
    raise RuntimeError("no planner LLM configured")


async def plan_ai_request(text: str) -> dict | None:
    """Return a validated intent, or ``None`` when no planner is available."""
    if not _clean(text):
        return None
    s = get_settings()
    try:
        raw = await _ask(text, s)
        plan = normalize_plan(_parse_json(raw))
    except Exception:
        return None
    if plan is None:
        return None
    plan["provider"] = "llm-planner"
    return plan
