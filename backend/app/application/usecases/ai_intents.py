"""Deterministic natural-language intents for Telegram AI mode.

This module deliberately does not call an LLM. It turns short commands like
"generate a hindi motivation reel" or "make a movie clip of Interstellar" into
a structured plan that the Telegram service can confirm before doing work.
"""

import re

_DURATION_RE = re.compile(
    r"\b(\d+)\s*(?:-|to|–|—)\s*(\d+)\s*(?:min|mins|minute|minutes|m)\b",
    re.I,
)
_ONE_DURATION_RE = re.compile(
    r"\b(\d+)\s*(?:min|mins|minute|minutes|m)\b", re.I
)
_COUNT_RE = re.compile(r"\b(\d+)\s*(?:clips?|parts?|videos?)\b", re.I)
_CONTINUE_COUNT_RE = re.compile(
    r"^\s*(?:(?:/ai|ai)\s+)?(?:continue|resume|next(?:\s+part)?|aage)"
    r"(?:\s+(?:the\s+)?movie)?\s+(\d+)\s*$",
    re.I,
)
_YES = {"yes", "y", "ok", "okay", "confirm", "start", "do it", "go ahead",
        "haan", "ha", "हाँ", "हां", "karo", "chalo"}
_NO = {"no", "n", "stop", "not now", "nahi", "नहीं", "रुको"}
_EXIT = {"exit", "quit", "leave", "stop ai", "ai off", "band karo"}
_QUESTION_START = ("what ", "which ", "who ", "how ", "why ", "when ",
                   "where ", "can you ", "do you ", "is there ", "are there ")

_MOVIE_STOP = {
    "movie", "film", "video", "clip", "reel", "please", "full", "in",
    "sequence", "the", "a", "an", "so", "then", "and", "for", "me",
    "want", "make", "create", "start", "new", "download", "chahiye",
    "banao", "banado", "banade", "part", "parts", "min", "minutes",
}


def _clean(text: str) -> str:
    text = re.sub(r"\s+", " ", (text or "")).strip(" .,!?:;-\t\r\n")
    return text[:300]


def _parse_duration(text: str) -> tuple[int, int] | None:
    m = _DURATION_RE.search(text or "")
    if m:
        a, b = int(m.group(1)), int(m.group(2))
        lo, hi = min(a, b), max(a, b)
        return max(3, lo * 60), max(3, hi * 60)
    m = _ONE_DURATION_RE.search(text or "")
    if m:
        n = max(3, int(m.group(1)) * 60)
        return n, n
    return None


def _parse_count(text: str) -> int:
    m = _COUNT_RE.search(text or "")
    if m:
        return max(1, min(10, int(m.group(1))))
    words = {"one": 1, "two": 2, "three": 3, "four": 4, "five": 5}
    for word, n in words.items():
        if re.search(rf"\b{word}\s+(?:clips?|parts?)\b", text or "", re.I):
            return n
    return 0


def _parse_continue_count(text: str) -> int:
    """Parse `/ai continue <N>` (or "next N parts") safely.

    A bare number is only treated as a count when the whole request is a
    continue command plus that number, so titles like "Dhamaal 4" are not
    mistaken for a count.
    """
    count = _parse_count(text)
    if count:
        return count
    match = _CONTINUE_COUNT_RE.match(text or "")
    if match:
        return max(1, min(10, int(match.group(1))))
    return 0


def _extract_topic(text: str) -> str:
    s = text or ""
    s = re.sub(r"^(?:please\s+)?(?:generate|make|create|start|new|banao|banado)\s+",
               "", s, flags=re.I)
    s = re.sub(r"\b(?:hindi|english|hinglish|motivational|motivation|video|"
               r"reel|reels|short|shorts)\b", " ", s, flags=re.I)
    s = re.sub(r"\b(?:about|on|for|regarding|banao|banado|chahiye|please)\b",
               " ", s, flags=re.I)
    s = _DURATION_RE.sub(" ", s)
    s = _ONE_DURATION_RE.sub(" ", s)
    s = _COUNT_RE.sub(" ", s)
    s = _clean(s)
    if s.lower() in _MOVIE_STOP or len(s) < 2:
        return ""
    return s[:160]


def _extract_movie(text: str) -> str:
    s = _DURATION_RE.sub(" ", text or "")
    s = _ONE_DURATION_RE.sub(" ", s)
    s = _COUNT_RE.sub(" ", s)
    patterns = [
        r"\b(?:movie|film)\s*(?:clip|reel)?\s*(?:of|from|about)\s+(.+)$",
        r"\b(?:clip|reel)\s+(?:of|from|about)\s+(.+)$",
        r"\b(?:of|from|about)\s+(.+)$",
        r"\b(?:make|create|start|new|download)\s+(?:a\s+)?(?:movie|film)\s+"
        r"(?:clip|reel)?\s*(.+)$",
        r"\b(?:movie|film)\s+(?:clip|reel)\s+(?:banao|banado)?\s*(.+)$",
        r"^(.+?)\s+(?:movie|film)(?:\s+(?:clip|reel))?$",
    ]
    cand = ""
    for pat in patterns:
        m = re.search(pat, s, flags=re.I)
        if m:
            cand = m.group(1)
            break
    if not cand:
        return ""
    cand = re.sub(r"\b(?:please|for me|chahiye|banao|banado|in sequence|"
                  r"full movie|clip|reel|video)\b", " ", cand, flags=re.I)
    cand = _clean(cand)
    words = [w for w in re.split(r"\s+", cand.lower()) if w]
    if not words or all(w in _MOVIE_STOP for w in words):
        return ""
    return cand[:120]


def parse_ai_intent(text: str) -> dict:
    raw = (text or "").strip()
    low = raw.lower().strip(" .,!?:;")
    if not low:
        return {"kind": "empty"}

    if low in _YES:
        return {"kind": "confirm"}
    if low in _NO:
        return {"kind": "deny"}
    if low in _EXIT:
        return {"kind": "exit"}
    if low in ("help", "?", "commands", "what can you do"):
        return {"kind": "help"}
    if low in ("requests", "feature requests", "advanced requests"):
        return {"kind": "requests"}
    if re.search(r"\b(?:status|progress|kitna|how much)\b", low):
        return {"kind": "status"}
    if re.search(r"\bjobs?\b", low) and not re.search(r"\b(?:make|create|start)\b", low):
        return {"kind": "jobs"}
    if re.search(r"\bsettings?\b", low) and not re.search(r"\b(?:make|create|start)\b", low):
        return {"kind": "settings"}
    if re.search(r"\b(?:cancel|stop the job|abort)\b", low):
        return {"kind": "cancel"}
    if re.search(r"\btrending\b", low) or "what should i post" in low:
        return {"kind": "trending"}

    wants_continue = bool(re.search(
        r"\b(?:continue|resume|next(?:\s+\d+)?\s+parts?|aage)\b", low))
    wants_movie = bool(re.search(r"\b(?:movie|film)\b", low))
    wants_clip = bool(re.search(r"\bclip\b", low))
    wants_reel = bool(re.search(r"\b(?:reel|motivat|motivational)\b", low))

    if wants_continue and not re.search(r"\b(?:make|create|generate|start)\b", low):
        return {"kind": "continue", "query": _extract_movie(raw),
                "count": _parse_continue_count(raw)}

    if wants_movie or (wants_clip and not wants_reel):
        duration = _parse_duration(low)
        count = _parse_count(low)
        query = _extract_movie(raw)
        return {
            "kind": "movie",
            "query": query,
            "long": bool(duration and duration[0] >= 600),
            "min_len": duration[0] if duration else 0,
            "max_len": duration[1] if duration else 0,
            "count": count,
        }

    if wants_reel or "hindi" in low or re.search(r"\bgenerate\b", low):
        duration = _parse_duration(low)
        language = "hi"
        if "hinglish" in low:
            language = "hinglish"
        elif re.search(r"\benglish\b", low):
            language = "en"
        return {
            "kind": "reel",
            "topic": _extract_topic(raw),
            "language": language,
            "seconds": duration[1] if duration and duration[1] <= 90 else 0,
            "scenes": 4,
        }

    if raw.endswith("?") or low.startswith(_QUESTION_START):
        return {"kind": "question"}
    return {"kind": "unsupported", "text": raw[:300]}
