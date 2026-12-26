"""Free subtitle pipeline: Groq Whisper transcription/translation -> ASS burn-in.

Modes:
- "en":      Whisper translate -> English captions.
- "hi":      Whisper transcribe -> Devanagari (needs a Devanagari font).
- "hinglish": Whisper transcribe -> romanize with Groq LLM -> Roman Hindi
              (no font dependency, best for India short-form).

Any failure is swallowed by the caller so clipping never breaks.
"""

import json
import re
from pathlib import Path

import httpx

_CHAT_URL = "https://api.groq.com/openai/v1/chat/completions"
_ROMAN_MODEL = "qwen/qwen3.8-27b"

_GROQ_STT = "https://api.groq.com/openai/v1/audio/transcriptions"
_GROQ_TRANSLATE = "https://api.groq.com/openai/v1/audio/translations"

_ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: {w}
PlayResY: {h}
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,{font},{size},&H0000FFFF,&H000000FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,4,2,2,40,40,{margin_v},1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _ass_time(seconds: float) -> str:
    seconds = max(0.0, float(seconds))
    h = int(seconds // 3600)
    m = int((seconds % 3600) // 60)
    s = seconds % 60
    return f"{h}:{m:02d}:{s:05.2f}"


def _wrap(text: str, width: int = 32) -> str:
    words = text.split()
    lines: list[str] = []
    cur = ""
    for w in words:
        if cur and len(cur) + 1 + len(w) > width:
            lines.append(cur)
            cur = w
        else:
            cur = f"{cur} {w}".strip()
    if cur:
        lines.append(cur)
    return "\\N".join(lines[:3])


def _clean(text: str) -> str:
    return (text.replace("{", "(").replace("}", ")")
            .replace("\r", " ").replace("\n", " ").strip())


async def transcribe(audio_path: str, api_key: str, translate: bool = True,
                     language: str = "") -> list[dict]:
    """Return [{start,end,text}] from a local audio file via Groq Whisper."""
    if not api_key or not Path(audio_path).is_file():
        return []
    url = _GROQ_TRANSLATE if translate else _GROQ_STT
    data = {"model": "whisper-large-v3" if translate else "whisper-large-v3-turbo",
            "response_format": "verbose_json"}
    if not translate and language:
        data["language"] = language
    with open(audio_path, "rb") as fh:
        files = {"file": (Path(audio_path).name, fh, "audio/mpeg")}
        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.post(url, headers={"Authorization": f"Bearer {api_key}"},
                             data=data, files=files)
            r.raise_for_status()
            payload = r.json()
    out: list[dict] = []
    for seg in payload.get("segments") or []:
        text = _clean(seg.get("text") or "")
        if text:
            out.append({"start": float(seg.get("start", 0)),
                        "end": float(seg.get("end", 0)), "text": text})
    if not out and payload.get("text"):
        out.append({"start": 0.0, "end": 0.0, "text": _clean(payload["text"])})
    return out


async def romanize(texts: list[str], api_key: str) -> list[str]:
    """Roman Hindi (Hinglish): keep Hindi words, swap Devanagari -> Latin."""
    texts = [t for t in texts]
    if not texts or not api_key:
        return texts
    prompt = (
        "Transliterate each Hindi line into Roman Hindi (Hinglish). Keep the "
        "Hindi words and meaning; only change the script. Do NOT translate to "
        "English. Return ONLY a strict JSON array of strings, same order and "
        "same length as the input.\n\n" + json.dumps(texts, ensure_ascii=False)
    )
    async with httpx.AsyncClient(timeout=90) as c:
        r = await c.post(_CHAT_URL, headers={"Authorization": f"Bearer {api_key}"},
                         json={"model": _ROMAN_MODEL, "temperature": 0.1,
                               "max_tokens": 2048,
                               "messages": [{"role": "user", "content": prompt}]})
        r.raise_for_status()
        content = ((r.json().get("choices") or [{}])[0]
                   .get("message", {}).get("content") or "")
    content = re.sub(r"^```(?:json)?|```$", "", content.strip(), flags=re.M).strip()
    try:
        parsed = json.loads(content)
    except json.JSONDecodeError:
        return texts
    if not isinstance(parsed, list) or len(parsed) != len(texts):
        return texts
    return [_clean(str(x)) if str(x).strip() else t for x, t in zip(parsed, texts)]


async def transcribe_hinglish(audio_path: str, api_key: str,
                              language: str = "hi") -> list[dict]:
    """Hindi speech -> Roman Hindi captions (falls back to English)."""
    segments = await transcribe(audio_path, api_key, translate=False,
                                language=language)
    if not segments:
        return []
    roman = await romanize([s["text"] for s in segments], api_key)
    if roman and roman != [s["text"] for s in segments]:
        for seg, text in zip(segments, roman):
            seg["text"] = text
        return segments
    return await transcribe(audio_path, api_key, translate=True)


def _split(seg: dict, max_dur: float = 5.5, max_chars: int = 90) -> list[dict]:
    """Split long Whisper segments so captions stay short and readable."""
    text = _clean(seg.get("text", ""))
    start = float(seg.get("start", 0))
    end = max(start + 0.5, float(seg.get("end", 0)))
    words = text.split()
    if not words:
        return []
    parts = max(1, -(-len(text) // max_chars), -(-int(end - start) // int(max_dur)))
    if parts <= 1:
        return [{"start": start, "end": end, "text": text}]
    per = -(-len(words) // parts)
    groups = [words[i:i + per] for i in range(0, len(words), per)]
    total = sum(len(g) for g in groups) or 1
    out, cursor = [], start
    for gi, g in enumerate(groups):
        share = (end - start) * len(g) / total
        stop = end if gi == len(groups) - 1 else cursor + share
        out.append({"start": cursor, "end": stop, "text": " ".join(g)})
        cursor = stop
    return out


def build_ass(segments: list[dict], width: int = 720, height: int = 1280,
              font: str = "Arial", size: int = 46, split: bool = True) -> str:
    margin_v = int(height * 0.11)
    lines = [_ASS_HEADER.format(w=width, h=height, font=font, size=size,
                               margin_v=margin_v)]
    flat: list[dict] = []
    for seg in segments:
        flat.extend(_split(seg) if split else [seg])
    for i, seg in enumerate(flat):
        start = float(seg.get("start", 0))
        end = float(seg.get("end", 0))
        if end <= start:
            end = start + 2.0
        if i + 1 < len(flat):
            nxt = float(flat[i + 1].get("start", end))
            if nxt > start:
                end = min(end, nxt)
        text = _wrap(_clean(seg.get("text", "")))
        if text:
            lines.append(f"Dialogue: 0,{_ass_time(start)},{_ass_time(end)},"
                         f"Default,,0,0,0,,{text}")
    return "\n".join(lines) + "\n"
