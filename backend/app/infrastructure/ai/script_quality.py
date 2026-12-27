"""Measured short-form script checks: hook formula bank, hook score, beat lint.

Pure Python — zero tokens, zero network. The prompts use ``formula_bank()``;
``write_script()`` uses ``hook_score()`` and ``lint_script()`` to gate an LLM
draft and feed failures back into the existing retry loop.

Rubric sources:
* Jakeschincariol/instagram-agent-skill (skills/ig-reel: hooks.json,
  hookscore.py, beats.py; skills/ig-caption)
* rediumvex/viral-hooks-skill (10 psychology triggers -> hook formulas)

The rubric catches greetings, no-concrete-marker filler and missing stakes.
It does not predict views: the repo's own validation showed AUC 0.83 for
good-vs-bad hooks but only 0.56 for a creator's hits vs misses.
"""

from __future__ import annotations

import re

HOOK_MIN_SCORE = 50

# 26 hook formulas: name, fill-in template, on-screen version.
HOOK_FORMULAS: tuple[dict[str, str], ...] = (
    {"name": "Cost Confession",
     "template": "{Specific amount} is what {one mistake} cost me.",
     "on_screen": "$18,000 MISTAKE"},
    {"name": "Negative Command",
     "template": "Stop {common action}. Do {alternative} instead.",
     "on_screen": "STOP POSTING DAILY"},
    {"name": "Nobody Tells You",
     "template": "Nobody tells you that {uncomfortable truth about the thing they want}.",
     "on_screen": "YOUR FIRST 30 WILL FLOP"},
    {"name": "The Replacement",
     "template": "{This thing} replaced {expensive thing} for {price}.",
     "on_screen": "$2,000 -> $12"},
    {"name": "Time Collapse",
     "template": "This used to take me {long time}. It now takes {short time}.",
     "on_screen": "5 HOURS -> 20 MIN"},
    {"name": "The Receipt",
     "template": "I {did thing} for {N days}. Here are the actual numbers.",
     "on_screen": "60 DAYS. REAL NUMBERS."},
    {"name": "Wrong Way, Right Way",
     "template": "You are doing {thing} wrong, and it is not your fault. {The fix}.",
     "on_screen": "YOUR CAPTIONS ARE CUT"},
    {"name": "Insider Leak",
     "template": "I spent {N years} {inside the thing}. Here is what we never said out loud.",
     "on_screen": "6 YEARS INSIDE"},
    {"name": "The Steal",
     "template": "Steal this {artifact}. It took me {time} to get right.",
     "on_screen": "STEAL THIS"},
    {"name": "If This, Then Watch",
     "template": "If you {specific situation}, this {short time} fixes it.",
     "on_screen": "VIEWS BUT NO FOLLOWERS?"},
    {"name": "Numbered With A Favourite",
     "template": "{N} {things} that {outcome}. Number {k} is the one nobody uses.",
     "on_screen": "5 EDITS. #4 IS THE ONE."},
    {"name": "The Objection",
     "template": "\"{Objection they actually say}.\" Fine. Here is the version that works anyway.",
     "on_screen": "\"I HATE BEING ON CAMERA\""},
    {"name": "Before And After",
     "template": "{Show the old thing}. {Show the new thing}. {One sentence on the lever}.",
     "on_screen": "MARCH / NOW"},
    {"name": "The Callout",
     "template": "{Specific group}, this is the one you have been ignoring.",
     "on_screen": "PHOTOGRAPHERS UNDER $2K"},
    {"name": "The Flop Record",
     "template": "My first {N} {attempts} did nothing. Here is what changed on {N+1}.",
     "on_screen": "47 FLOPS, THEN THIS"},
    {"name": "The Verbatim Question",
     "template": "\"{Question exactly as it was asked}\" - I get this every week.",
     "on_screen": "ASKED EVERY WEEK"},
    {"name": "Head To Head",
     "template": "{A} versus {B}. I ran both for {time} and one of them was not close.",
     "on_screen": "CAROUSELS vs REELS"},
    {"name": "Cold Open Demo",
     "template": "{Start mid-action, already doing the thing.} Watch what this does.",
     "on_screen": "WATCH THIS"},
    {"name": "The Deadline",
     "template": "{Thing} changes on {date}. Do {action} before then.",
     "on_screen": "BEFORE YOU POST AGAIN"},
    {"name": "Permission",
     "template": "You do not need {the thing everyone says you need}.",
     "on_screen": "YOU DON'T NEED A NICHE"},
    {"name": "Mid-Sentence Start",
     "template": "{...and that is when {the turn}.}",
     "on_screen": "HE ASKED FOR A REFUND"},
    {"name": "Contrarian Flip",
     "template": "{Well-known saying, inverted.}",
     "on_screen": "NICE GUYS FINISH FIRST"},
    {"name": "The Statistic",
     "template": "{N}% of {group} {surprising fact}.",
     "on_screen": "33% NEVER READ AGAIN"},
    {"name": "The Reveal",
     "template": "This is the new {thing}.",
     "on_screen": "THE NEW ONE"},
    {"name": "Someone Else's Result",
     "template": "There was one {person} who {outcome} in {time}.",
     "on_screen": "1M SUBS IN ONE MONTH"},
    {"name": "The Superlative",
     "template": "The {fastest / biggest / only} {thing} is {the answer}.",
     "on_screen": "THE FASTEST WAY"},
)

_WEIGHTS = {"length": 0.15, "specificity": 0.30, "stakes": 0.15,
            "frontload": 0.25, "address": 0.15}

_STAKES = (
    "stop", "never", "wrong", "lost", "lose", "losing", "nobody", "secret",
    "instead", "before", "actually", "mistake", "mistakes", "fail", "failed",
    "free", "save", "saving", "saved", "danger", "warning", "dead", "hate",
    "worst", "best", "only", "every", "broke", "cost", "costs", "price",
    "proven", "truth", "lie", "lies", "killed", "ruined", "waste", "wasted",
    "guarantee", "hidden", "trap", "scam", "shocking", "insane", "viral",
    "flop", "flopped", "change", "changes", "fixed", "fix", "beats",
    "versus", "vs", "missing", "vanish", "vanishes", "gone", "skipped",
    "ruko", "rukо", "kabhi", "nahi", "galti", "galat", "sach", "jhooth",
    "jhoot", "nuksan", "bachat", "bchao", "muft", "khatra", "dhokha",
    "asli", "sabse", "sirf", "koi", "mat", "chhodo", "barbaad", "fayda",
    "रुको", "रुकिए", "कभी", "नहीं", "गलती", "गलत", "सच", "झूठ", "राज़",
    "राज", "नुकसान", "बचत", "बचाओ", "बचा", "मुफ्त", "खतरा", "धोखा",
    "आखिर", "असली", "सबसे", "सिर्फ", "कोई", "मत", "छोड़ो", "छोड़",
    "बर्बाद", "फायदा", "गायब", "कट", "कटता", "देखो",
)

_NUMBER_WORDS = {
    "one", "two", "three", "four", "five", "six", "seven", "eight", "nine",
    "ten", "twenty", "thirty", "fifty", "hundred", "thousand", "million",
    "billion", "lakh", "lakhs", "crore", "crores", "half", "double",
    "triple", "percent", "rupees", "dollars", "rs",
    "एक", "दो", "तीन", "चार", "पांच", "पाँच", "छह", "सात", "आठ", "नौ",
    "दस", "बीस", "तीस", "सौ", "हज़ार", "हजार", "लाख", "करोड़", "आधा",
    "डबल", "फीसदी", "प्रतिशत", "रुपये", "रुपए", "डॉलर",
}

_IMPERATIVE = {
    "stop", "avoid", "never", "don't", "dont", "do", "save", "check", "watch",
    "add", "cut", "replace", "use", "try", "ask", "start", "pick", "tell",
    "learn", "delete", "drop", "quit", "fix", "make", "take", "give", "keep",
    "put", "set", "build", "write", "call", "read", "look", "listen", "think",
    "steal", "compare", "choose", "get", "go", "eat", "sleep", "spend",
    "invest", "buy", "sell", "remove", "turn", "open", "close", "post",
    "comment", "follow", "share", "tag", "send", "show", "prove", "see",
    "steal", "copy", "ignore", "unplug", "charge", "cancel", "book",
    "रुको", "रुकिए", "बंद", "शुरू", "सुनो", "सुनिए", "देखो", "देखिए",
    "बताओ", "बताइए", "लिखो", "लिखिए", "करो", "कीजिए", "छोड़ो", "छोड़िए",
    "रखो", "रखिए", "लो", "लीजिए", "दो", "दीजिए", "मत", "बचाओ", "बचा",
}

_WEAK_OPENERS = {
    "so", "hey", "today", "basically", "well", "okay", "ok", "just", "hi",
    "hello", "namaste", "yaar", "dosto", "guys", "everyone", "have",
}
_WEAK_PHRASES = ("have you", "in this", "this is", "let me", "i want to",
                 "do you know", "did you know")
_DEALBREAKERS = (
    "stop scrolling", "scroll stop", "in this video", "in this reel",
    "i'll show you", "i will show you", "welcome back", "hello guys",
    "hey guys", "hi guys", "thanks for watching",
)
_EMOJI_RE = re.compile(
    "[\U0001F300-\U0001FAFF\U00002600-\U000027BF\U0001F000-\U0001F2FF]")
_DEVANAGARI_RE = re.compile(r"[\u0900-\u097F]")
_LATIN_RE = re.compile(r"[A-Za-z]")
_CTA_WORDS = (
    "save", "follow", "comment", "share", "tag", "send", "subscribe",
    "like", "replay", "watch again", "सेव", "फॉलो", "कमेंट", "शेयर",
    "टैग", "सब्सक्राइब", "भेज", "दो", "करो",
)
_STOP = {
    "this", "that", "with", "from", "your", "yours", "have", "will", "what",
    "when", "where", "which", "there", "their", "them", "they", "about",
    "into", "than", "then", "only", "just", "more", "most", "some", "very",
    "like", "make", "made", "does", "dont", "didn", "isn", "wasn", "know",
    "karo", "karne", "liye", "mein", "main", "hain", "nahi", "kya", "aap",
    "aapko", "aapka", "aapki", "कोई", "करो", "कीजिए", "साथ", "लिए", "में",
    "यह", "वह", "आप", "अपने", "करने", "सकते", "हैं", "नहीं", "क्या",
}


def formula_bank(limit: int = 26) -> str:
    rows = []
    for i, item in enumerate(HOOK_FORMULAS[:max(1, int(limit))], 1):
        rows.append(f"{i}. {item['name']}: {item['template']} "
                    f"[on-screen: {item['on_screen']}]")
    return "\n".join(rows)


def _norm(text: str) -> str:
    return re.sub(r"\s+", " ", str(text or "")).strip().lower()


def _tokens(text: str) -> list[str]:
    return re.findall(r"[A-Za-z\u0900-\u097F]+|\d[\d,.]*", str(text or ""))


def _concrete_markers(text: str) -> list[str]:
    """Numbers, currencies, spoken numbers, quoted lines, proper names."""
    out: list[str] = []
    seen: set[str] = set()

    def add(token: str) -> None:
        key = token.lower()
        if key and key not in seen:
            seen.add(key)
            out.append(token)

    for word in _tokens(text):
        low = word.lower()
        if any(ch.isdigit() for ch in word) or word in ("$", "₹", "€", "£"):
            add(word)
        elif low in _NUMBER_WORDS:
            add(word)
    if re.search(r"[$€£¥₹]", text):
        add("currency")
    for quoted in re.findall(r"[\"“'][^\"”']{2,}[\"”']", text):
        add(quoted)
    words = str(text or "").split()
    for idx, word in enumerate(words):
        clean = word.strip(".,!?;:\"'()")
        if idx == 0 or _DEVANAGARI_RE.search(clean):
            continue
        if re.fullmatch(r"[A-Z][a-zA-Z]{2,}", clean) and clean not in (
                "I", "The", "A", "An", "This", "That", "If", "When", "Most",
                "Nobody", "Stop", "Steal", "You", "Your", "My", "It", "We"):
            add(clean)
    return out


def _stake_hits(text: str) -> int:
    low = _norm(text)
    words = set(re.findall(r"[A-Za-z\u0900-\u097F]+", low))
    hits = 0
    for word in _STAKES:
        if word in words:
            hits += 1
    return hits


def _has_concrete(text: str) -> bool:
    return bool(_concrete_markers(text))


def hook_score(text: str, language: str = "English") -> dict:
    """Score one spoken hook line 0-100 across five measured checks."""
    raw = str(text or "").strip()
    low = _norm(raw)
    words = raw.split()
    n = len(words)
    result = {
        "score": 0, "length": 0, "specificity": 0, "stakes": 0,
        "frontload": 0, "address": 0, "words": n, "dealbreaker": False,
    }
    if not raw:
        return result

    # 1. Length: 5-12 words is the sweet spot; >60 Latin chars is too long.
    if n < 5:
        length = max(0, 100 - 20 * (5 - n))
    elif n > 12:
        length = max(0, 100 - 11 * (n - 12))
    else:
        length = 100
    latin = len(_LATIN_RE.findall(raw))
    if latin > 0.6 * max(1, len(raw)) and len(raw) > 60:
        length = max(0, length - 12)

    # 2. Specificity: one concrete marker -> 45, each extra +30.
    markers = _concrete_markers(raw)
    if not markers:
        specificity = 15
    else:
        specificity = min(100, 45 + 30 * (len(markers) - 1))

    # 3. Stakes: tension words.
    stakes_hits = _stake_hits(raw)
    stakes = 20 if stakes_hits == 0 else (70 if stakes_hits == 1 else 100)

    # 4. Frontload: payload position in the first words; weak openers hurt.
    payload_pos = 0
    for idx, word in enumerate(words, 1):
        clean = word.strip(".,!?;:\"'()")
        low_clean = clean.lower()
        if (any(ch.isdigit() for ch in clean)
                or low_clean in _NUMBER_WORDS or low_clean in _STAKES
                or clean.lower() in _STAKES):
            payload_pos = idx
            break
    if payload_pos and payload_pos <= 3:
        frontload = 100
    elif payload_pos and payload_pos <= 6:
        frontload = 70
    elif payload_pos:
        frontload = 40
    else:
        frontload = 30
    first_two = low.split()[:2]
    if first_two and first_two[0] in _WEAK_OPENERS:
        frontload = max(0, frontload - 30)
    elif any(" ".join(first_two).startswith(p) for p in _WEAK_PHRASES):
        frontload = max(0, frontload - 30)

    # 5. Address: second person > imperative > first person > third person.
    if re.search(r"\b(you|your|yours|you're|youre|you'll|you've)\b", low) or (
            "आप" in raw or "तुम" in raw or "तेरा" in raw or "तेरी" in raw
            or "तेरे" in raw or "तुम्हार" in raw):
        address = 100
    elif words and (words[0].strip(".,!?;:\"'()").lower() in _IMPERATIVE
                    or words[0].strip(".,!?;:\"'()") in _IMPERATIVE):
        address = 90
    elif re.search(r"\b(i|i'm|im|i've|my|me|we|our)\b", low) or (
            "मैं" in raw or "मेरा" in raw or "मेरी" in raw or "मेरे" in raw
            or "हम" in raw):
        address = 70
    else:
        address = 35

    dealbreaker = (
        any(low.startswith(p) for p in _DEALBREAKERS)
        or any(p in low for p in _DEALBREAKERS[1:])
        or "#" in raw
        or bool(_EMOJI_RE.search(raw))
    )
    total = (length * _WEIGHTS["length"]
             + specificity * _WEIGHTS["specificity"]
             + stakes * _WEIGHTS["stakes"]
             + frontload * _WEIGHTS["frontload"]
             + address * _WEIGHTS["address"])
    score = int(round(total))
    if dealbreaker:
        score = min(score, 20)
    result.update({
        "score": max(0, min(100, score)), "length": int(length),
        "specificity": int(specificity), "stakes": int(stakes),
        "frontload": int(frontload), "address": int(address),
        "dealbreaker": dealbreaker, "markers": len(markers),
        "stakes_hits": stakes_hits,
    })
    return result


_PERIOD_WORDS = {
    "day": "day", "daily": "day", "month": "month", "monthly": "month",
    "year": "year", "yearly": "year", "annual": "year", "annum": "year",
}
_MULT = {"k": 1000, "lakh": 100000, "lakhs": 100000, "crore": 10000000,
         "crores": 10000000, "million": 1000000, "mn": 1000000}
_NUM_TOKEN_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(k|lakh|lakhs|crore|crores|million|mn)?\b",
    re.I)
# A money figure is only a "rate" when it carries a currency marker (₹, Rs,
# $, rupees, dollars) or an explicit "a/per day|month|year" suffix. Bare
# numbers ("60 days", "scene 4") must never be read as rupee amounts.
_PWORD_RE = re.compile(
    r"\b(day|daily|month|monthly|year|yearly|annual|annum)\b", re.I)
_CUR_PREFIX_RE = re.compile(
    r"(?:₹|rs\.?|inr|\$)\s*(\d[\d,]*(?:\.\d+)?)\s*"
    r"(k|lakhs?|crores?|million|mn)?\b", re.I)
_CUR_SUFFIX_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(k|lakhs?|crores?|million|mn)?\s*"
    r"(?:rupees?|rupaye|rs\.?|dollars?|usd)\b", re.I)
_BARE_RATE_RE = re.compile(
    r"(\d[\d,]*(?:\.\d+)?)\s*(k|lakhs?|crores?|million|mn)?\s*"
    r"(?:a|an|per|every|each|/)\s*(day|daily|month|monthly|year|yearly|"
    r"annual|annum)\b", re.I)
# How one period converts to another (day -> month -> year).
_PERIOD_FACTOR = {("day", "month"): 30.0, ("month", "year"): 12.0,
                  ("day", "year"): 365.0}


def _to_float(num: str, suffix: str = "") -> float:
    try:
        value = float(str(num).replace(",", ""))
    except (TypeError, ValueError):
        return 0.0
    if suffix:
        value *= _MULT.get(suffix.lower(), 1)
    return value


def _numbers(text: str) -> list[float]:
    """All plain numbers in text; ₹1,825 / 14.4k / 2 lakh are normalised."""
    out = []
    for num, suffix in _NUM_TOKEN_RE.findall(str(text or "")):
        value = _to_float(num, suffix or "")
        if value:
            out.append(value)
    return out


def _same_amount(a: float, b: float) -> bool:
    return abs(a - b) <= max(1.0, 0.01 * max(abs(a), abs(b)))


def _fmt_amount(value: float) -> str:
    if abs(value - round(value)) < 0.01:
        return f"{int(round(value)):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _add_rate(rates: dict[str, list[float]], period: str, value: float) -> None:
    if value and not any(_same_amount(value, v) for v in rates[period]):
        rates[period].append(value)


def _period_rates(text: str) -> dict[str, list[float]]:
    """Money figures tied to a day/month/year period, e.g. ₹25 a day.

    Works sentence by sentence: every currency figure is assigned to the
    nearest period word in the same sentence, so a sentence that states both
    "40 rupees a day" and "1200 rupees a month" maps each amount correctly.
    """
    rates: dict[str, list[float]] = {"day": [], "month": [], "year": []}
    for sentence in re.split(r"[.!?;\n]+", str(text or "")):
        if not sentence.strip():
            continue
        periods = [(m.start(), _PERIOD_WORDS[m.group(1).lower()])
                   for m in _PWORD_RE.finditer(sentence)]
        if periods:
            for pattern in (_CUR_PREFIX_RE, _CUR_SUFFIX_RE):
                for m in pattern.finditer(sentence):
                    value = _to_float(m.group(1), m.group(2) or "")
                    if not value:
                        continue
                    mid = (m.start() + m.end()) / 2
                    period = min(periods, key=lambda p: abs(p[0] - mid))[1]
                    _add_rate(rates, period, value)
        for num, suffix, period in _BARE_RATE_RE.findall(sentence):
            _add_rate(rates, _PERIOD_WORDS[period.lower()],
                      _to_float(num, suffix or ""))
    return rates


_TOPIC_PERIOD_RE = (
    ("year", re.compile(r"\b(yearly|annual|annum|year|per year|a year)\b",
                        re.I)),
    ("month", re.compile(r"\b(monthly|month|per month|a month)\b", re.I)),
    ("day", re.compile(r"\b(daily|day|per day|a day)\b", re.I)),
)


def _topic_period(topic: str) -> str:
    text = str(topic or "")
    for period, pattern in _TOPIC_PERIOD_RE:
        if pattern.search(text):
            return period
    return ""


def _math_issues(narrations: list[str], caption: str, topic: str) -> list[str]:
    """Catch wrong arithmetic, caption totals and ignored topic figures."""
    issues: list[str] = []
    joined = " ".join(narrations)
    rates = _period_rates(joined)
    pairs = list(_PERIOD_FACTOR.items())
    if rates.get("month"):
        # day x 30 = month and month x 12 = year are the exact chain; the
        # day x 365 shortcut is only for scripts that skip the monthly total.
        pairs = [p for p in pairs if p[0] != ("day", "year")]
    for (unit, target), factor in pairs:
        lows, highs = rates.get(unit) or [], rates.get(target) or []
        if not lows or not highs:
            continue
        ok = any(
            abs(hi - lo * factor) <= max(1.0, 0.15 * lo * factor)
            for lo in lows for hi in highs)
        if not ok:
            lo = lows[0]
            hi = highs[0]
            issues.append(
                f"arithmetic does not add up: {_fmt_amount(lo)} a {unit} is "
                f"about {_fmt_amount(round(lo * factor))} a {target}, not "
                f"{_fmt_amount(hi)}; recompute every figure from one base")
            break

    narr_nums = _numbers(joined)
    cap_nums = _numbers(caption)
    orphans = [n for n in cap_nums
               if not any(_same_amount(n, m) for m in narr_nums)]
    if narr_nums and orphans:
        issues.append(
            f"caption says {_fmt_amount(orphans[0])} but the narration never "
            "does; the caption may only repeat a figure from the script")

    topic_nums = _numbers(topic)
    if topic_nums and narr_nums and not any(
            _same_amount(t, m) for t in topic_nums for m in narr_nums):
        issues.append(
            f"the topic's figure {_fmt_amount(topic_nums[0])} never appears "
            "in the narration; build the script around it")
        return issues
    topic_period = _topic_period(topic)
    if topic_nums and topic_period:
        target = topic_nums[0]
        day, month, year = (rates.get("day") or [], rates.get("month") or [],
                            rates.get("year") or [])
        candidates: list[float] = []
        if topic_period == "year":
            candidates += year + [v * 12 for v in month] + [v * 365 for v in day]
        elif topic_period == "month":
            candidates += month + [v * 30 for v in day]
        else:
            candidates += day
        if candidates and not any(
                abs(c - target) <= max(1.0, 0.15 * target) for c in candidates):
            issues.append(
                f"the topic promises {_fmt_amount(target)} a {topic_period} but "
                f"the script's numbers work out to {_fmt_amount(candidates[0])} "
                f"a {topic_period}; build every figure from the topic's amount")
    return issues


def lint_script(script: dict, seconds: int, scenes: int,
                language: str = "English", topic: str = "") -> list[str]:
    """Return concrete issues to send back into the retry feedback."""
    issues: list[str] = []
    sc = [s for s in (script.get("scenes") or []) if isinstance(s, dict)]
    if not sc:
        return ["scenes missing"]
    if len(sc) != int(scenes):
        issues.append(
            f"script has {len(sc)} scenes; return exactly {int(scenes)} scenes")
    hook = str(script.get("hook") or "").strip()
    hs = hook_score(hook, language)
    if hs["score"] < HOOK_MIN_SCORE:
        issues.append(
            f"hook scored {hs['score']}/100; rewrite it with one concrete "
            "number or name and a stakes word, 5-12 words, payload in the "
            "first 3 words")
    if len(hook.split()) > 12:
        issues.append("hook is over 12 words; cut it to 5-12 words")
    norm_hook = _norm(hook)
    first = _norm(sc[0].get("narration"))
    if norm_hook and not first.startswith(norm_hook[:48]):
        issues.append("scene 1 narration must open with the exact hook line")

    budget = int(seconds * 2.6)
    narrations = [str(s.get("narration") or "") for s in sc]
    total = sum(len(x.split()) for x in narrations)
    if total > max(budget + 12, int(budget * 1.25)):
        issues.append(
            f"narration is {total} words for {seconds}s; target {budget} or fewer")
    per_cap = max(20, (budget // max(1, len(sc))) + 10)
    for i, s in enumerate(sc, 1):
        nw = len(narrations[i - 1].split())
        if nw > per_cap:
            issues.append(
                f"scene {i} narration is {nw} words; shorten it to about "
                f"{budget // max(1, len(sc))}")
        on_screen = str(s.get("on_screen") or "").strip()
        if len(on_screen.split()) > 6:
            issues.append(f"scene {i} on_screen is over 6 words")
        image_prompt = str(s.get("image_prompt") or "")
        if _DEVANAGARI_RE.search(image_prompt):
            issues.append(
                f"scene {i} image_prompt must be English (no Hindi script)")

    all_words = " ".join(narrations).split()
    first_half = " ".join(all_words[:max(1, len(all_words) // 2)])
    if not _has_concrete(first_half):
        issues.append(
            "put one concrete number, name, amount or example in the first half")
    last = narrations[-1].lower()
    if not any(word in last for word in _CTA_WORDS):
        issues.append(
            "last scene needs one clear ask (save / follow / comment)")
    hook_words = {
        w for w in re.findall(r"[A-Za-z\u0900-\u097F]{4,}", hook.lower())
        if w not in _STOP}
    last_words = {
        w for w in re.findall(r"[A-Za-z\u0900-\u097F]{4,}", last)
        if w not in _STOP}
    if hook_words and not (hook_words & last_words):
        issues.append("end line should echo one word from the hook (loop)")
    caption = str(script.get("caption") or "")
    issues.extend(_math_issues(narrations, caption, str(topic or "")))
    return issues[:10]


RUBRIC_WEIGHTS = {
    "hook": 0.30,
    "curiosity": 0.15,
    "pacing": 0.15,
    "specificity": 0.15,
    "payoff": 0.15,
    "accuracy": 0.10,
}


def rubric_score(rubric: dict) -> float:
    """Return the weighted 0-100 Script Doctor score."""
    total = 0.0
    for key, weight in RUBRIC_WEIGHTS.items():
        try:
            value = float((rubric or {}).get(key, 0))
        except (TypeError, ValueError):
            value = 0.0
        total += max(0.0, min(10.0, value)) * weight * 10
    return round(max(0.0, min(100.0, total)), 1)


def deterministic_rubric(script: dict, seconds: int, scenes: int,
                          language: str = "English", topic: str = "") -> dict:
    """Network-free baseline used when the Script Doctor is unavailable.

    This score is a quality ranking, not a prediction of views. Hard lint
    failures are represented separately and cap the score.
    """
    sc = [s for s in (script.get("scenes") or []) if isinstance(s, dict)]
    narrations = [str(s.get("narration") or "") for s in sc]
    hook = str(script.get("hook") or "")
    hs = hook_score(hook, language)
    joined = " ".join(narrations)
    issues = lint_script(script, seconds, scenes, language, topic=topic)
    concrete = len(_concrete_markers(joined))
    total_words = len(joined.split())
    target = max(1, int(seconds * 2.2))
    pacing_delta = abs(total_words - target) / target
    pacing = max(2.0, 9.5 - pacing_delta * 8)
    curiosity = min(10.0, 3.5 + _stake_hits(hook) * 1.5
                    + min(3, concrete) * 0.8)
    specificity = min(10.0, 3.0 + min(7, concrete))
    last = narrations[-1].lower() if narrations else ""
    has_cta = any(word in last for word in _CTA_WORDS)
    hook_words = {w for w in re.findall(
        r"[A-Za-z\u0900-\u097F]{4,}", hook.lower()) if w not in _STOP}
    last_words = {w for w in re.findall(
        r"[A-Za-z\u0900-\u097F]{4,}", last) if w not in _STOP}
    payoff = 4.0 + (3.0 if has_cta else 0.0)
    payoff += 2.0 if hook_words and hook_words & last_words else 0.0
    math_or_claim = [i for i in issues if any(
        marker in i for marker in ("arithmetic", "caption says", "topic's figure"))]
    accuracy = 10.0 if not math_or_claim else max(1.0, 10.0 - 3 * len(math_or_claim))
    rubric = {
        "hook": round(float(hs["score"]) / 10, 1),
        "curiosity": round(curiosity, 1),
        "pacing": round(min(10.0, pacing), 1),
        "specificity": round(specificity, 1),
        "payoff": round(min(10.0, payoff), 1),
        "accuracy": round(accuracy, 1),
    }
    score = rubric_score(rubric)
    if issues:
        score = min(score, max(20.0, 60.0 - len(issues) * 5))
    return {"rubric": rubric, "quality_score": round(score, 1),
            "hook_score": hs["score"], "lint_issues": issues}


__all__ = ["HOOK_FORMULAS", "HOOK_MIN_SCORE", "RUBRIC_WEIGHTS",
           "formula_bank", "hook_score", "lint_script", "rubric_score",
           "deterministic_rubric"]
