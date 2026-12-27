"""Structured short-form script writer with variety memory.

Pipeline:
  angle bank -> ideation -> two complete scripts -> deterministic lint
  -> Script Doctor review/rewrite -> re-grade -> select the stronger script
  -> randomized template fallback (never the same canned script twice)

Providers (first configured wins, then fallback):
  groq -> gemini -> cohere -> cerebras -> deterministic template

The output is always a dict:
  {title, hook, scenes:[{narration, image_prompt, on_screen}], caption,
   hashtags, provider, angle, angle_id, ideation_provider, similarity}
so the reel pipeline never dies on one provider's quota/outage.
"""

from __future__ import annotations

import json
import random
import re

import httpx

from app.application.usecases.reel_angles import (language_key, max_similarity,
                                                  pick_angle)
from app.core.config import get_settings
from app.infrastructure.ai.script_quality import (deterministic_rubric,
                                                   formula_bank, hook_score,
                                                   lint_script, rubric_score)
from app.infrastructure.credentials.runtime import with_credential

_GROQ_URL = "https://api.groq.com/openai/v1/chat/completions"
_CEREBRAS_URL = "https://api.cerebras.ai/v1/chat/completions"
_COHERE_URL = "https://api.cohere.com/v2/chat"
_NVIDIA_URL = "https://integrate.api.nvidia.com/v1/chat/completions"
_NOVA_URL = "https://api.nova.amazon.com/v1/chat/completions"
_MISTRAL_URL = "https://api.mistral.ai/v1/chat/completions"
_UPSTAGE_URL = "https://api.upstage.ai/v1/chat/completions"

_BAD_CHARS = {"\ufffd": "", "\u2011": "-", "\u2013": "-", "\u2014": "-",
              "\u00a0": " ", "\u200b": "", "\u200c": "", "\u200d": ""}

_SCORE_KEYS = ("curiosity", "specificity", "emotion", "save_worthiness",
               "audience_fit")

_ARCHETYPES = ("mistake", "myth", "contrarian", "method", "story", "warning",
               "challenge", "question", "list", "transformation")


def _tidy(text: str) -> str:
    text = str(text or "")
    for bad, good in _BAD_CHARS.items():
        text = text.replace(bad, good)
    return re.sub(r"\s+", " ", text).strip()


def _clean_json(text: str) -> str:
    text = (text or "").strip()
    text = re.sub(r"^```(?:json)?", "", text, flags=re.I | re.M).strip()
    text = re.sub(r"```$", "", text, flags=re.M).strip()
    start = text.find("{")
    end = text.rfind("}")
    if start >= 0 and end > start:
        return text[start:end + 1]
    start, end = text.find("["), text.rfind("]")
    if start >= 0 and end > start:
        return text[start:end + 1]
    return text


def _parse(text: str) -> dict | list:
    return json.loads(_clean_json(text))


# ---------------------------------------------------------------------------
# Candidate scoring
# ---------------------------------------------------------------------------

def _score_candidate(candidate: dict) -> dict:
    raw = candidate.get("scores")
    scores = raw if isinstance(raw, dict) else {}
    clean: dict[str, float] = {}
    total = 0.0
    for key in _SCORE_KEYS:
        try:
            value = float(scores.get(key, 0))
        except (TypeError, ValueError):
            value = 0.0
        value = max(0.0, min(10.0, value))
        clean[key] = value
        total += value
    candidate["scores"] = clean
    candidate["total"] = round(total, 2)
    return candidate


def _normalize_candidates(data: dict | list, language: str) -> list[dict]:
    raw = data.get("candidates") if isinstance(data, dict) else data
    if not isinstance(raw, list):
        return []
    out: list[dict] = []
    seen: list[str] = []
    for item in raw:
        if not isinstance(item, dict):
            continue
        angle = _tidy(item.get("angle") or item.get("idea") or "")
        title = _tidy(item.get("title") or "")
        hook = _tidy(item.get("hook") or "")
        if not angle and not title and not hook:
            continue
        if not angle:
            angle = title or hook
        if not title:
            title = angle[:100]
        if not hook:
            hook = angle[:140]
        probe = f"{title} {hook}"
        if max_similarity(probe, seen) > 0.82:
            continue
        candidate = {
            "angle": angle[:240],
            "title": title[:120],
            "hook": hook[:200],
            "archetype": _tidy(item.get("archetype") or "")[:32],
            "emotion": _tidy(item.get("emotion") or "")[:32],
            "audience": _tidy(item.get("audience") or "")[:64],
            "why": _tidy(item.get("why") or "")[:240],
            "formula": _tidy(item.get("formula") or "")[:64],
        }
        scored = _score_candidate(candidate)
        scored["hook_score"] = hook_score(hook, language)["score"]
        out.append(scored)
        seen.append(probe)
    out.sort(key=lambda c: (c.get("hook_score", 0) >= 50,
                            c.get("total", 0.0)), reverse=True)
    return out


# ---------------------------------------------------------------------------
# Prompts
# ---------------------------------------------------------------------------

def _avoid_line(avoid: list[str], limit: int = 26) -> str:
    rows = [str(x).strip()[:220] for x in (avoid or []) if str(x).strip()]
    if not rows:
        return ""
    rows = rows[:limit]
    return ("Recently used reels — DO NOT repeat, paraphrase, or reuse the "
            "same hook structure:\n- " + "\n- ".join(rows) + "\n")


def _ideation_prompt(topic: str, niche: str, language: str, angle: str,
                     avoid: list[str], candidates: int) -> str:
    return f"""You are a viral short-form content strategist for Indian Instagram Reels and Facebook Reels.

Pillar / niche: {niche}
Selected angle (the core promise): {angle or topic}
Language: {language}
Language rule: write angle, title and hook in {language}. Hindi must use Devanagari, not Roman.
{_avoid_line(avoid)}
Generate {candidates} DISTINCT executions of this same angle. Each execution must use a
different example, number, story, or framing, and a different hook formula below.
Use at least four different archetypes from:
{", ".join(_ARCHETYPES)}
The audience is Indian 18-30 year olds: students, first-jobbers and young professionals.

Hook formula bank (pick one per candidate; replace every {{placeholder}} with a
real, specific noun, number, name or amount from the topic):
{formula_bank()}

Every hook must pass these measured checks:
- 5-12 spoken words.
- One concrete marker: a number, currency amount, percentage, date, quoted line,
  or named tool/brand/place.
- One stakes word (stop, never, wrong, mistake, secret, lost, wasted, nobody,
  fix, truth, trap, before, instead, save).
- Payload word (number or stakes word) inside the first 3 words.
- Spoken to "you" or an imperative; never open with "Hey / So / Today / Basically".
- No "stop scrolling", "welcome back", "hello guys", "in this video", hashtags,
  emoji, or clickbait with no substance.

Score every candidate honestly from 0-10 on curiosity, specificity, emotion,
save_worthiness and audience_fit. A generic "work hard" line must score low.

Return STRICT JSON only:
{{
  "candidates": [
    {{
      "angle": "one specific, concrete angle in one sentence",
      "title": "clickable title, max 80 chars",
      "hook": "first spoken line, 5-12 words, filled hook formula",
      "archetype": "one of the archetypes above",
      "emotion": "curiosity|relief|regret|hope|pride|fear|urgency|surprise",
      "audience": "students|young professionals|couples|parents|beginners|everyone",
      "formula": "which hook formula from the bank was used",
      "why": "why this can go viral in one short line",
      "scores": {{"curiosity": 0, "specificity": 0, "emotion": 0,
                  "save_worthiness": 0, "audience_fit": 0}}
    }}
  ]
}}

Rules:
- No two candidates may make the same promise.
- Use one concrete number, technique, example or mini-story per candidate.
- Keep every number consistent with the topic's own figure; if you state a
  monthly or yearly total, the arithmetic (daily x 30, monthly x 12) must be
  correct.
- No medical cures, guaranteed income, fake claims, or copied creator scripts.
- Do not mention the recently used titles/hooks above.
"""


def _script_prompt(topic: str, niche: str, language: str, scenes: int,
                   seconds: int, seeds: list[str] | None, feedback: str,
                   angle: str, candidate: dict, avoid: list[str]) -> str:
    seed_line = ""
    if seeds:
        seed_line = ("Trending seeds (inspiration only; never mention "
                     "copyrighted titles/characters): "
                     + "; ".join(seeds[:8]) + "\n")
    feedback_line = ""
    if feedback:
        feedback_line = ("Reviewer feedback to apply (do not mention it): "
                         f"{feedback[:800]}\n")
    chosen_hook = (candidate.get("hook") or "").strip()
    chosen_title = (candidate.get("title") or "").strip()
    chosen_line = ""
    if chosen_hook or chosen_title:
        chosen_line = (f"Best candidate hook: {chosen_hook}\n"
                       f"Best candidate title: {chosen_title}\n")
    budget = max(45, min(240, int(seconds * 2.2)))
    per = max(10, budget // max(1, scenes))
    beat = max(2.5, round(seconds / max(1, scenes), 1))
    return f"""You are a short-form video writer. Write an original, monetizable faceless reel.

Selected angle (do not change the core promise): {angle}
Niche: {niche}
Topic: {topic or niche}
Language: {language}
Language rule: write title, hook, narration, on_screen and caption in {language}.
For Hindi use Devanagari script, not Roman/English; only unavoidable brand names may stay English.
image_prompt is the exception: ALWAYS English.
Target length: {seconds} seconds. Spoken budget: {budget} words maximum total,
at most {per} words per scene. Scenes: exactly {scenes}; about {beat}s per beat.

Structure (measured):
- Scene 1 = HOOK. Its narration must OPEN with the exact "hook" string,
  copied character-for-character, then continue. Never paraphrase it there.
- Hook: 5-12 spoken words. Fill one formula from the bank below with a concrete
  number/amount/name and one stakes word (stop, never, wrong, mistake, secret,
  lost, wasted, nobody, fix, truth, trap, before, instead, save). Put the
  payload (number or stakes word) inside the first 3 words.
- Never open with "Hey / So / Today / Basically"; never use "stop scrolling",
  "welcome back", "hello guys", "in this video", hashtags or emoji.
- Scenes 2..{max(1, scenes - 1)}: one beat each, open a curiosity loop or advance one
  concrete example. A mid-reel scene must contain a real number, name, amount or
  mini-story. No filler, no repeated sentence, no generic "work hard" lines.
- Last scene: one clear CTA (save / follow / comment / share) and literally
  repeat one 4+ letter word from the hook so the reel loops. Only one ask.
- on_screen: bold ALL-CAPS caption, max 6 words, no emoji, no hashtags.
- image_prompt: English, photorealistic vertical 9:16 photo for each scene
  (subject, action, setting, lighting, camera). Safe for work, fully clothed,
  modest, non-sexual, no nudity, no text, no logos.
- caption: Facebook caption, 1-2 sentences + a question or save CTA, max 300 chars.
- Numbers must add up exactly. If the topic names a figure, that figure is
  fixed: build the daily/monthly/yearly numbers from it and repeat it in the
  narration. Derive daily x 30 = monthly and monthly x 12 = yearly (or daily x
  365 = yearly) out loud. The caption may only repeat a figure that already
  appears in the narration; never invent a new total in the caption.

Hook formula bank (pick one; replace every {{placeholder}} with something real):
{formula_bank()}

{chosen_line}{seed_line}{feedback_line}{_avoid_line(avoid)}
Return STRICT JSON only (no markdown, no commentary):
{{
  "title": "clickable title, max 80 chars, curiosity gap",
  "hook": "spoken first line, 5-12 words; copy it verbatim into scene 1",
  "scenes": [
    {{"narration": "starts with the exact hook text, then 1 more short sentence; at most {per} words total",
      "image_prompt": "cinematic vertical 9:16 photo prompt, safe for work, fully clothed, modest, non-sexual, no nudity, no text, no logos",
      "on_screen": "short bold caption, max 6 words"}}
  ],
  "caption": "Facebook caption, 1-2 sentences + a question or save CTA, max 300 chars",
  "hashtags": ["5-8", "lowercase", "tags"]
}}

Reject rules (these fail review and get rewritten):
- hook over 12 words or scoring under 50/100 on the checks above.
- scene 1 not opening with the exact hook.
- generic platitudes: "work hard", "believe in yourself", "never give up",
  "mehnat karo", "sapne dekho", "kamyabi milegi".
- Hindi script in image_prompt; emoji anywhere.
- total narration over {budget} words or any scene over {per} words.
- no CTA in the last scene, or more than one ask.
- wrong arithmetic: a daily amount that does not multiply into the stated
  monthly/yearly total, a caption figure the narration never says, or a
  topic figure that is ignored or contradicted.
- medical cures, guaranteed income, fake claims, copyrighted characters,
  celebrities, logos, or movie stills.
"""


def _doctor_prompt(script: dict, topic: str, language: str, scenes: int,
                   seconds: int, lint_issues: list[str], *,
                   allow_rewrite: bool = True) -> str:
    rewrite_rule = (
        "Rewrite the complete script when any component can materially improve."
        if allow_rewrite else
        "Grade only. Set rewritten_script to null and do not rewrite anything.")
    return f"""You are a strict short-form Script Doctor. Evaluate this draft for
retention and factual safety. Scores are 0-10 and must be honest.

Topic: {topic}
Language: {language}
Target: exactly {scenes} scenes, about {seconds} seconds
Deterministic failures: {json.dumps(lint_issues, ensure_ascii=False)}
Draft JSON: {json.dumps(script, ensure_ascii=False)}

Weights: hook 30%, curiosity 15%, pacing 15%, specificity 15%, payoff 15%,
accuracy 10%. Generic motivation, unsupported claims, inconsistent numbers,
slow openings and filler must score low. Keep image_prompt in English.
{rewrite_rule}

Return STRICT JSON only:
{{
  "rubric": {{"hook": 0, "curiosity": 0, "pacing": 0,
               "specificity": 0, "payoff": 0, "accuracy": 0}},
  "issues": ["specific weakness"],
  "rewritten_script": {{
    "title": "...", "hook": "...", "scenes": [
      {{"narration": "...", "image_prompt": "English prompt",
        "on_screen": "..."}}
    ], "caption": "...", "hashtags": ["..."]
  }}
}}

If no rewrite is needed, rewritten_script must be null. A rewrite must preserve
the topic, language, exact scene count and every verifiable number. Do not add
facts that are not already supported by the draft.
"""


# ---------------------------------------------------------------------------
# Provider calls
# ---------------------------------------------------------------------------

def _model_chain(primary: str, fallbacks: str,
                 defaults: tuple[str, ...]) -> list[str]:
    out: list[str] = []
    for item in [primary, *(str(fallbacks or "").split(",")), *defaults]:
        model = str(item or "").strip()
        if model and model not in out:
            out.append(model)
    return out


async def _nvidia(prompt: str, key: str, model: str, *,
                  temperature: float = 0.75, top_p: float = 0.95,
                  presence_penalty: float = 0.3, max_tokens: int = 2600,
                  json_mode: bool = True, fallbacks: str = "") -> str:
    if not key:
        raise RuntimeError("NVIDIA_API_KEY not configured")
    chain = _model_chain(model, fallbacks, (
        "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning",
        "qwen/qwen4-35b-a3b", "nvidia/nemotron-3.5-super-vl-120b-a12b"))
    # NVIDIA's reasoning models spend hidden tokens before the answer, so
    # triple the budget and fall through the chain when content comes back
    # empty (finish_reason=length while still in reasoning).
    budget = max(2048, min(12288, int(max_tokens) * 3))
    last: Exception | None = None
    async with httpx.AsyncClient(timeout=150) as c:
        for name in chain:
            body = {"model": name, "temperature": temperature, "top_p": top_p,
                    "max_tokens": budget,
                    "messages": [{"role": "user", "content": prompt}]}
            if json_mode:
                body["response_format"] = {"type": "json_object"}
            if presence_penalty is not None:
                body["presence_penalty"] = presence_penalty
            try:
                r = await c.post(_NVIDIA_URL,
                                 headers={"Authorization": f"Bearer {key}"},
                                 json=body)
                if r.status_code == 400 and "response_format" in r.text:
                    body.pop("response_format", None)
                    r = await c.post(
                        _NVIDIA_URL, headers={"Authorization": f"Bearer {key}"},
                        json=body)
                if r.status_code == 400 and "presence_penalty" in r.text:
                    body.pop("presence_penalty", None)
                    r = await c.post(
                        _NVIDIA_URL, headers={"Authorization": f"Bearer {key}"},
                        json=body)
                r.raise_for_status()
                choice = (r.json().get("choices") or [{}])[0]
                msg = choice.get("message") or {}
                text = str(msg.get("content") or "").strip()
                if text:
                    return text
                last = RuntimeError(
                    f"{name}: empty content (finish={choice.get('finish_reason')})")
            except httpx.HTTPStatusError as exc:
                last = exc
                code = exc.response.status_code
                # Auth, rate-limit and server errors belong to the key/pool,
                # not the model chain: let with_credential cool and rotate.
                if code not in (400, 404):
                    raise
            except Exception as exc:
                last = exc
    raise last or RuntimeError("nvidia returned empty content")


async def _nova(prompt: str, key: str, model: str, *,
                temperature: float = 0.75, top_p: float = 0.95,
                presence_penalty: float = 0.3, max_tokens: int = 2200,
                json_mode: bool = True, fallbacks: str = "") -> str:
    if not key:
        raise RuntimeError("NOVA_API_KEY not configured")
    chain = _model_chain(model, fallbacks, (
        "nova-2-lite-v1", "nova-pro-v1", "nova-micro-v1"))
    # Amazon Nova rejects response_format on these models; strict JSON is
    # requested in the prompt and _clean_json strips any fences.
    del json_mode, presence_penalty
    last: Exception | None = None
    async with httpx.AsyncClient(timeout=90) as c:
        for name in chain:
            body = {"model": name, "temperature": temperature, "top_p": top_p,
                    "max_tokens": int(max_tokens),
                    "messages": [{"role": "user", "content": prompt}]}
            try:
                r = await c.post(_NOVA_URL,
                                 headers={"Authorization": f"Bearer {key}"},
                                 json=body)
                if r.status_code == 400 and "top_p" in r.text:
                    body.pop("top_p", None)
                    r = await c.post(
                        _NOVA_URL, headers={"Authorization": f"Bearer {key}"},
                        json=body)
                r.raise_for_status()
                msg = (r.json().get("choices") or [{}])[0].get("message") or {}
                text = str(msg.get("content") or "").strip()
                if text:
                    return text
                last = RuntimeError(f"{name}: empty content")
            except httpx.HTTPStatusError as exc:
                last = exc
                if exc.response.status_code not in (400, 404):
                    raise
            except Exception as exc:
                last = exc
    raise last or RuntimeError("nova returned empty content")


async def _groq(prompt: str, key: str, model: str, *,
                temperature: float = 0.75, top_p: float = 0.95,
                presence_penalty: float = 0.3, max_tokens: int = 2600,
                json_mode: bool = True) -> str:
    if not key:
        raise RuntimeError("GROQ_API_KEY not configured")
    body = {"model": model, "temperature": temperature, "top_p": top_p,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}]}
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    if presence_penalty is not None:
        body["presence_penalty"] = presence_penalty
    async with httpx.AsyncClient(timeout=90) as c:
        r = await c.post(_GROQ_URL, headers={"Authorization": f"Bearer {key}"},
                         json=body)
        if r.status_code == 400 and "response_format" in r.text:
            body.pop("response_format", None)
            r = await c.post(_GROQ_URL,
                             headers={"Authorization": f"Bearer {key}"},
                             json=body)
        if r.status_code == 404 and model != "openai/gpt-oss-120b":
            body["model"] = "openai/gpt-oss-120b"
            r = await c.post(_GROQ_URL,
                             headers={"Authorization": f"Bearer {key}"},
                             json=body)
        r.raise_for_status()
        msg = r.json()["choices"][0].get("message") or {}
        text = msg.get("content") or ""
        if not text.strip():
            raise RuntimeError("groq returned empty content")
        return text


async def _cerebras(prompt: str, key: str, model: str, *,
                    temperature: float = 0.75, top_p: float = 0.95,
                    presence_penalty: float = 0.3, max_tokens: int = 2200,
                    json_mode: bool = True) -> str:
    if not key:
        raise RuntimeError("CEREBRAS_API_KEY not configured")
    body = {"model": model, "temperature": temperature, "top_p": top_p,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}]}
    if presence_penalty is not None:
        body["presence_penalty"] = presence_penalty
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(_CEREBRAS_URL,
                         headers={"Authorization": f"Bearer {key}"}, json=body)
        r.raise_for_status()
        return r.json()["choices"][0]["message"]["content"]


async def _gemini(prompt: str, key: str, model: str, *,
                  temperature: float = 0.75, top_p: float = 0.95,
                  presence_penalty: float = 0.3, max_tokens: int = 2200,
                  json_mode: bool = True) -> str:
    if not key:
        raise RuntimeError("GEMINI_API_KEY not configured")
    url = (f"https://generativelanguage.googleapis.com/v1beta/models/"
           f"{model}:generateContent")
    config: dict = {"temperature": temperature, "topP": top_p,
                    "maxOutputTokens": max_tokens}
    if json_mode:
        config["responseMimeType"] = "application/json"
    async with httpx.AsyncClient(timeout=60) as c:
        r = await c.post(url, params={"key": key}, json={
            "contents": [{"parts": [{"text": prompt}]}],
            "generationConfig": config})
        r.raise_for_status()
        data = r.json()
    return data["candidates"][0]["content"]["parts"][0]["text"]


async def _cohere(prompt: str, key: str, model: str, *,
                  temperature: float = 0.75, top_p: float = 0.95,
                  presence_penalty: float = 0.3, max_tokens: int = 2200,
                  json_mode: bool = True) -> str:
    if not key:
        raise RuntimeError("COHERE_API_KEY not configured")
    body = {"model": model, "temperature": temperature, "p": top_p,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}]}
    async with httpx.AsyncClient(timeout=120) as c:
        r = await c.post(_COHERE_URL, headers={"Authorization": f"Bearer {key}"},
                         json=body)
        r.raise_for_status()
        data = r.json()
    msg = data.get("message") or {}
    content = msg.get("content")
    if isinstance(content, list):
        return "".join(str(p.get("text", "")) for p in content
                       if isinstance(p, dict))
    return str(content or "")


async def _openai_compat(url: str, label: str, prompt: str, key: str,
                         model: str, *, temperature: float = 0.75,
                         top_p: float = 0.95, presence_penalty: float = 0.3,
                         max_tokens: int = 2200, json_mode: bool = True) -> str:
    """Generic OpenAI-compatible chat completion (Mistral, Upstage, ...)."""
    if not key:
        raise RuntimeError(f"{label.upper()}_API_KEY not configured")
    body = {"model": model, "temperature": temperature, "top_p": top_p,
            "max_tokens": max_tokens,
            "messages": [{"role": "user", "content": prompt}]}
    if presence_penalty is not None:
        body["presence_penalty"] = presence_penalty
    if json_mode:
        body["response_format"] = {"type": "json_object"}
    async with httpx.AsyncClient(timeout=90) as c:
        r = await c.post(url, headers={"Authorization": f"Bearer {key}"},
                         json=body)
        if r.status_code == 400 and "response_format" in r.text:
            body.pop("response_format", None)
            r = await c.post(url, headers={"Authorization": f"Bearer {key}"},
                             json=body)
        r.raise_for_status()
        msg = (r.json().get("choices") or [{}])[0].get("message") or {}
        text = msg.get("content") or ""
        if not text.strip():
            raise RuntimeError(f"{label} returned empty content")
        return text


async def _mistral(prompt: str, key: str, model: str, **kwargs) -> str:
    return await _openai_compat(_MISTRAL_URL, "mistral", prompt, key, model,
                                **kwargs)


async def _upstage(prompt: str, key: str, model: str, **kwargs) -> str:
    return await _openai_compat(_UPSTAGE_URL, "upstage", prompt, key, model,
                                **kwargs)


def _providers(settings) -> list[str]:
    return [p.strip().lower() for p in (settings.SCRIPT_PROVIDERS or "").split(",")
            if p.strip()]


async def _call_provider(name: str, prompt: str, settings, *,
                         temperature: float, max_tokens: int,
                         json_mode: bool = True) -> str:
    common = {"temperature": temperature, "top_p": _float_setting(
        settings, "FACELESS_TOP_P", 0.95), "presence_penalty": _float_setting(
        settings, "FACELESS_PRESENCE_PENALTY", 0.3),
        "max_tokens": max_tokens, "json_mode": json_mode}
    if name == "groq":
        return await with_credential(
            "groq", getattr(settings, "GROQ_API_KEY", ""),
            lambda key: _groq(prompt, key, getattr(
                settings, "GROQ_SCRIPT_MODEL", "openai/gpt-oss-120b"), **common))
    if name == "gemini":
        return await with_credential(
            "gemini", getattr(settings, "GEMINI_API_KEY", ""),
            lambda key: _gemini(prompt, key, getattr(
                settings, "GEMINI_SCRIPT_MODEL", "gemini-2.0-flash"), **common))
    if name == "cohere":
        return await with_credential(
            "cohere", getattr(settings, "COHERE_API_KEY", ""),
            lambda key: _cohere(prompt, key, getattr(
                settings, "COHERE_SCRIPT_MODEL", "command-r-plus-08-2024"),
                **common))
    if name == "cerebras":
        return await with_credential(
            "cerebras", getattr(settings, "CEREBRAS_API_KEY", ""),
            lambda key: _cerebras(prompt, key, getattr(
                settings, "CEREBRAS_SCRIPT_MODEL", "gpt-oss-120b"), **common))
    if name == "nvidia":
        return await with_credential(
            "nvidia", getattr(settings, "NVIDIA_API_KEY", ""),
            lambda key: _nvidia(
                prompt, key, getattr(
                    settings, "NVIDIA_SCRIPT_MODEL",
                    "nvidia/nemotron-3-nano-omni-30b-a3b-reasoning"),
                fallbacks=getattr(settings, "NVIDIA_SCRIPT_MODEL_FALLBACKS", ""),
                **common))
    if name == "nova":
        return await with_credential(
            "nova", getattr(settings, "NOVA_API_KEY", ""),
            lambda key: _nova(
                prompt, key, getattr(
                    settings, "NOVA_SCRIPT_MODEL", "nova-2-lite-v1"),
                fallbacks=getattr(settings, "NOVA_SCRIPT_MODEL_FALLBACKS", ""),
                **common))
    if name == "mistral":
        return await with_credential(
            "mistral", getattr(settings, "MISTRAL_API_KEY", ""),
            lambda key: _mistral(prompt, key, getattr(
                settings, "MISTRAL_SCRIPT_MODEL", "mistral-small-latest"),
                **common))
    if name == "upstage":
        return await with_credential(
            "upstage", getattr(settings, "UPSTAGE_API_KEY", ""),
            lambda key: _upstage(prompt, key, getattr(
                settings, "UPSTAGE_SCRIPT_MODEL", "solar-mini4"), **common))
    raise RuntimeError(f"unknown script provider {name}")


def _float_setting(settings, name: str, default: float) -> float:
    try:
        return float(getattr(settings, name, default))
    except (TypeError, ValueError):
        return default


async def _run_chain(prompt: str, settings, *, temperature: float,
                     max_tokens: int, json_mode: bool = True,
                     validator=None) -> tuple[str, str, str]:
    """Try each configured provider until one returns usable output.

    ``validator`` (optional) parses the text and raises when the provider
    returned malformed JSON or an unusable structure. A provider that
    answers with junk is skipped so the next provider in the chain still
    gets a turn instead of the caller falling straight to the template.
    """
    last_err = ""
    for name in _providers(settings):
        try:
            text = await _call_provider(
                name, prompt, settings, temperature=temperature,
                max_tokens=max_tokens, json_mode=json_mode)
            if not (text and text.strip()):
                last_err = f"{name}: empty response"
                continue
            if validator is not None:
                try:
                    validator(text)
                except Exception as exc:
                    last_err = f"{name}: invalid response: {str(exc)[:180]}"
                    continue
            return text, name, ""
        except Exception as exc:
            last_err = f"{name}: {str(exc)[:220]}"
    return "", "", last_err


async def _ideate(topic: str, niche: str, language: str, angle: str,
                  avoid: list[str], settings, *,
                  rng: random.Random) -> tuple[dict | None, str, str]:
    count = max(4, min(12, int(_float_setting(
        settings, "FACELESS_IDEATION_CANDIDATES", 8))))
    prompt = _ideation_prompt(topic, niche, language, angle, avoid, count)

    def _check(text: str) -> None:
        if not _normalize_candidates(_parse(text), language):
            raise ValueError("no usable candidates")

    text, provider, err = await _run_chain(
        prompt, settings,
        temperature=_float_setting(settings, "FACELESS_IDEATION_TEMPERATURE", 0.85),
        max_tokens=2400, json_mode=True, validator=_check)
    if not text:
        return None, "", err
    try:
        candidates = _normalize_candidates(_parse(text), language)
    except Exception as exc:
        return None, provider, f"{provider}: bad ideation JSON: {str(exc)[:160]}"
    if not candidates:
        return None, provider, f"{provider}: no usable candidates"
    best = candidates[0]
    top = [c for c in candidates
           if float(c.get("total", 0)) >= float(best.get("total", 0)) - 1.0]
    # Prefer candidates whose hook clears the measured bar; fall back to the
    # score-ranked pool when none of the model's hooks pass.
    passing = [c for c in top if int(c.get("hook_score", 0)) >= 50]
    return dict(rng.choice(passing or top or [best])), provider, ""


# ---------------------------------------------------------------------------
# Deterministic fallback pools (randomised on every use)
# ---------------------------------------------------------------------------

_POOLS: dict[str, dict[str, list[str]]] = {
    "hi": {
        "titles": [
            "{short} — पूरा सच",
            "{short}: जो आपको पता होना चाहिए",
            "{topic} का छिपा हुआ सच",
            "इस एक बात से {topic} बदल जाएगा",
            "30 दिन में {topic} बदलने का तरीका",
            "{topic} में सबसे बड़ी गलती",
            "जो कोई {topic} के बारे में नहीं बताता",
            "{topic}: शुरू करने से पहले यह देखिए",
            "एक छोटा कदम, {topic} में बड़ा बदलाव",
            "{topic} का वह सबक जो देर से समझ आता है",
        ],
        "hooks": [
            "{angle} — और यही बात ज्यादातर लोग मिस कर देते हैं।",
            "{angle}। इसके पीछे की वजह आपको चौंका देगी।",
            "अगर आप {topic} में अटके हैं, तो यह 20 सेकंड आपके लिए है।",
            "{angle}। लेकिन असली खेल यहीं से शुरू होता है।",
            "{topic} पर एक कड़वा सच, जो कोई आपको नहीं बताता।",
            "{angle} — सुनने में आसान, करने में मुश्किल।",
            "रुकिए। {topic} के बारे में आपको जो पता है, वह अधूरा है।",
            "{angle}। और इसका सबूत आपके अगले 7 दिन में मिलेगा।",
            "अगर आपको लगता है {topic} में सिर्फ मेहनत चाहिए, तो यह सुनिए।",
            "{angle}। यही वह बात है जो नतीजे बदल देती है।",
        ],
        "context": [
            "ज्यादातर लोग {topic} को बड़ा और मुश्किल समझते हैं, इसलिए शुरू ही नहीं करते।",
            "{topic} में असली अंतर बड़े कदमों से नहीं, रोज के छोटे फैसलों से आता है।",
            "हम {topic} को एक काम समझते हैं, जबकि यह एक आदत है।",
            "{topic} में फंसने की सबसे बड़ी वजह साफ योजना का न होना है।",
            "लोग {topic} पर घंटों सोचते हैं, लेकिन 10 मिनट करते नहीं।",
            "{topic} का दबाव तब बढ़ता है जब हम दूसरों के नतीजे देखते हैं।",
            "शुरुआत में {topic} धीमा लगता है, इसलिए ज्यादातर लोग छोड़ देते हैं।",
            "{topic} में सफल लोग अलग काम नहीं करते, वे वही काम लगातार करते हैं।",
        ],
        "mechanism": [
            "असली तरकीब है: काम को इतना छोटा कर दीजिए कि बहाना न मिले।",
            "पहले 2 मिनट सबसे जरूरी हैं; शुरू होते ही दिमाग विरोध करना बंद कर देता है।",
            "अपना माहौल बदलिए; सिर्फ इच्छाशक्ति पर भरोसा करना महंगा पड़ता है।",
            "एक समय पर एक ही काम; मल्टीटास्किंग {topic} को धीमा कर देती है।",
            "रोज एक छोटा सबूत बनाइए कि आप बदल रहे हैं।",
            "जो चीज मापी जाती है, वही सुधरती है — {topic} भी।",
            "अपने दिन का सबसे ताकदवर 30 मिनट {topic} को दीजिए।",
            "{topic} को मोटिवेशन से नहीं, टाइमर से चलाइए।",
        ],
        "proof": [
            "एक हफ्ते में फर्क सिर्फ इस बात से दिखेगा कि आपने शुरू किया।",
            "30 दिन बाद आपकी पहचान बदल जाती है, नतीजे अपने आप पीछे आते हैं।",
            "जो रोज 10 मिनट देते हैं, वे 6 महीने में उनसे आगे निकल जाते हैं जो कभी-कभी 2 घंटे देते हैं।",
            "रोज का 1% सुधार साल में 37 गुना बड़ा हो जाता है।",
            "जो आप आज करते हैं, वही 6 महीने बाद आपका डिफॉल्ट बन जाता है।",
            "सबसे बड़ा सबूत वह दिन है जब मन नहीं था, फिर भी आपने किया।",
        ],
        "action": [
            "आज बस 2 मिनट का टाइमर लगाइए और शुरू कर दीजिए।",
            "अपने फोन में एक रिमाइंडर बनाइए — समय और जगह तय कीजिए।",
            "कल से नहीं, अभी एक छोटा कदम लीजिए।",
            "जो चीज आपको रोकती है, उसे 20 सेकंड दूर रख दीजिए।",
            "आज एक काम पूरा कीजिए, चाहे वह 5 मिनट का ही हो।",
            "अपने काम का एक सबूत बनाइए — फोटो, नोट या टिक मार्क।",
            "इस हफ्ते सिर्फ एक चीज पर फोकस कीजिए।",
            "दिन के आखिर में खुद से पूछिए: आज क्या बदला?",
        ],
        "payoff": [
            "जब आप ऐसा करते हैं, तो आत्मविश्वास अपने आप बनता है।",
            "फिर आपको मोटिवेशन का इंतजार नहीं करना पड़ता।",
            "यही आदत आपको उस शख्स से अलग बनाती है जो सिर्फ सोचता है।",
            "धीरे-धीरे आपका पूरा दिन बदलने लगता है।",
            "यही छोटा बदलाव बड़े फैसलों को आसान बना देता है।",
            "और सबसे अच्छी बात — यह किसी की परमिशन पर नहीं रुकता।",
        ],
        "cta": [
            "इसे सेव कीजिए और उस इंसान को भेजिए जिसे यह सुनने की जरूरत है।",
            "फॉलो कीजिए, अगली रील में इसका अगला कदम मिलेगा।",
            "कमेंट में लिखिए: आप आज कौन सा एक कदम लेंगे?",
            "अगर यह बात जमी हो, तो सेव करके कल फिर देखिए।",
            "अपने दोस्त को टैग कीजिए जो हमेशा कल से शुरू करता है।",
            "फॉलो करें — रोज एक छोटा बदलाव, बड़ा नतीजा।",
            "सेव कीजिए, वरना यह रील दोबारा नहीं मिलेगी।",
            "कमेंट में 'START' लिखिए और आज शुरू कीजिए।",
            "इसे उस दोस्त को भेजिए जो इस वक्त हिम्मत ढूंढ रहा है।",
            "अगली बार जब मन हारे, यह रील फिर देखिए।",
        ],
        "captions": [
            "{title}\n\n{angle}\n\nइसे सेव कीजिए और आगे भेजिए।",
            "{angle}\n\nआपका अनुभव क्या है? कमेंट में बताइए।",
            "{title}\n\n{angle}\n\nफॉलो करें — रोज एक काम की बात।",
            "छोटा कदम, बड़ा बदलाव। {angle}",
            "यह रील उस इंसान के लिए है जो {topic} में अटका हुआ है।",
            "{angle}\n\nसेव करें, क्योंकि कल फिर यही बहाना मिलेगा।",
        ],
    },
    "en": {
        "titles": [
            "{short} — the full truth",
            "{short}: what you need to know",
            "The hidden truth about {topic}",
            "This one change fixes {topic}",
            "What 30 days of {topic} actually changes",
            "The biggest {topic} mistake",
            "What nobody tells you about {topic}",
            "{topic}: watch this before you start",
            "One small step, one big {topic} shift",
            "The {topic} lesson everyone learns too late",
        ],
        "hooks": [
            "{angle} — and almost everyone misses this.",
            "{angle}. The reason will surprise you.",
            "If you are stuck with {topic}, this next 20 seconds is for you.",
            "{angle}. But the real game starts here.",
            "One uncomfortable truth about {topic} nobody tells you.",
            "{angle} — easy to hear, hard to do.",
            "Stop. What you think you know about {topic} is incomplete.",
            "{angle}. And you can prove it in the next 7 days.",
            "If you think {topic} is only about hard work, listen to this.",
            "{angle}. This is the part that changes the result.",
        ],
        "context": [
            "Most people treat {topic} as a big, difficult project, so they never start.",
            "The real difference in {topic} comes from small daily decisions, not giant leaps.",
            "We treat {topic} like a task when it is actually a habit.",
            "The biggest reason people get stuck in {topic} is a missing, simple plan.",
            "People spend hours thinking about {topic} and ten minutes doing it.",
            "The pressure around {topic} grows when you watch everyone else's results.",
            "{topic} feels slow at the start, so most people quit too early.",
            "People who win at {topic} do not do different work; they repeat the same work.",
        ],
        "mechanism": [
            "The trick is to make the task so small that your brain cannot find an excuse.",
            "The first two minutes matter most; once you start, resistance drops.",
            "Change the room, not just your willpower. Environment beats intention.",
            "One task at a time. Multitasking makes {topic} slower, not faster.",
            "Create one small piece of proof every day that you are changing.",
            "What gets measured gets better, and {topic} is no exception.",
            "Give {topic} your strongest 30 minutes, not your leftover energy.",
            "Use a timer for {topic}, not a burst of motivation.",
        ],
        "proof": [
            "In one week the only difference you need is that you started.",
            "After 30 days your identity changes, and the results follow.",
            "Ten minutes daily beats two hours occasionally within six months.",
            "A 1% daily improvement compounds to about 37x in a year.",
            "What you repeat today becomes your default in six months.",
            "The strongest proof is the day you did it even when you did not feel like it.",
        ],
        "action": [
            "Set a two-minute timer today and start before you feel ready.",
            "Put one reminder in your phone and decide the time and place.",
            "Do one small step now, not tomorrow.",
            "Move the thing that distracts you twenty seconds farther away.",
            "Finish one tiny task today, even if it takes five minutes.",
            "Create one piece of evidence today: a note, a photo, a tick mark.",
            "Focus on one thing this week, not five.",
            "At the end of the day ask: what changed because of me?",
        ],
        "payoff": [
            "When you do this, confidence builds without you chasing it.",
            "You stop waiting for motivation to arrive.",
            "This is the habit that separates you from the person who only plans.",
            "Slowly, your whole day starts to change.",
            "The result shows up in your work and in how you carry yourself.",
            "And the best part: it does not need anyone's permission.",
        ],
        "cta": [
            "Save this and send it to someone who needs it today.",
            "Follow for the next step in this series.",
            "Comment one action you will take today.",
            "Save it and come back tomorrow when the excuse returns.",
            "Tag the friend who always starts tomorrow.",
            "Follow for one small change and one big result every day.",
            "Save this before the algorithm hides it.",
            "Comment START and begin today.",
            "Send this to the friend who is quietly losing hope.",
            "Watch this again the next time you feel like quitting.",
        ],
        "captions": [
            "{title}\n\n{angle}\n\nSave this and share it with someone who needs it.",
            "{angle}\n\nWhat has worked for you? Comment below.",
            "{title}\n\n{angle}\n\nFollow for one useful idea a day.",
            "Small step, big shift. {angle}",
            "This one is for anyone stuck with {topic}.",
            "{angle}\n\nSave it now, because tomorrow the excuse will be louder.",
        ],
    },
    "hinglish": {
        "titles": [
            "{short} — poora sach",
            "{short}: jo aapko pata hona chahiye",
            "{topic} ka chhipa hua sach",
            "Is ek baat se {topic} badal jayega",
            "30 din mein {topic} badalne ka tarika",
            "{topic} mein sabse badi galti",
            "Jo koi {topic} ke baare mein nahi batata",
            "{topic}: shuru karne se pehle yeh dekhiye",
            "Ek chhota kadam, {topic} mein bada badlav",
            "{topic} ka woh sabak jo der se samajh aata hai",
        ],
        "hooks": [
            "{angle} — aur yahi baat log miss kar dete hain.",
            "{angle}. Iske peeche ki wajah aapko chauka degi.",
            "Agar aap {topic} mein atke ho, toh yeh 20 second aapke liye hai.",
            "{angle}. Lekin asli game yahin se shuru hota hai.",
            "{topic} par ek kadwa sach, jo koi nahi batata.",
            "{angle} — sunne mein easy, karne mein mushkil.",
            "Rukiye. {topic} ke baare mein aapka knowledge adhura hai.",
            "{angle}. Aur iska proof aapko agle 7 din mein milega.",
            "Agar lagta hai {topic} mein sirf mehnat chahiye, toh yeh suniye.",
            "{angle}. Yahi woh baat hai jo result badal deti hai.",
        ],
        "context": [
            "Zyadatar log {topic} ko bada aur mushkil samajhte hain, isliye shuru hi nahi karte.",
            "{topic} mein asli difference bade kadmon se nahi, roz ke chhote decisions se aata hai.",
            "Hum {topic} ko ek task samajhte hain, jabki yeh ek habit hai.",
            "{topic} mein atakne ki sabse badi wajah clear plan ka na hona hai.",
            "Log {topic} par ghante sochte hain, lekin 10 minute karte nahi.",
            "{topic} ka pressure tab badhta hai jab hum doosron ke results dekhte hain.",
            "Shuruaat mein {topic} slow lagta hai, isliye log jaldi chhod dete hain.",
            "{topic} mein jeetne wale alag kaam nahi karte, wahi kaam repeat karte hain.",
        ],
        "mechanism": [
            "Asli trick hai: task ko itna chhota kar do ki bahana na mile.",
            "Pehle 2 minute sabse important hain; shuru hote hi dimaag resist karna band kar deta hai.",
            "Room badlo, sirf willpower par bharosa mat karo. Environment intention se strong hai.",
            "Ek time par ek kaam. Multitasking {topic} ko slow kar deti hai.",
            "Roz ek chhota proof banao ki aap badal rahe ho.",
            "Jo measure hota hai wahi improve hota hai — {topic} bhi.",
            "Din ke sabse strong 30 minute {topic} ko do, leftover energy nahi.",
            "{topic} ko motivation se nahi, timer se chalao.",
        ],
        "proof": [
            "Ek hafte mein farq sirf is baat se dikhega ki aapne shuru kiya.",
            "30 din baad identity badalti hai, results apne aap peeche aate hain.",
            "Roz 10 minute, kabhi-kabhi 2 ghante se 6 mahine mein aage nikal jata hai.",
            "Roz ka 1% improvement saal mein lagbhag 37x ban jata hai.",
            "Jo aaj repeat karte ho, wahi 6 mahine baad default ban jata hai.",
            "Sabse bada proof woh din hai jab mann nahi tha, phir bhi kiya.",
        ],
        "action": [
            "Aaj bas 2 minute ka timer lagao aur shuru kar do.",
            "Phone mein reminder banao — time aur jagah fix karo.",
            "Kal se nahi, abhi ek chhota kadam lo.",
            "Jo cheez rok rahi hai, use 20 second door rakh do.",
            "Aaj ek kaam poora karo, chahe 5 minute ka hi ho.",
            "Apne kaam ka proof banao — note, photo ya tick mark.",
            "Is hafte sirf ek cheez par focus karo.",
            "Din ke end mein khud se poochho: aaj kya badla?",
        ],
        "payoff": [
            "Jab aap aisa karte ho, confidence apne aap banta hai.",
            "Phir motivation ka intezaar nahi karna padta.",
            "Yahi habit aapko us insaan se alag banati hai jo sirf sochta hai.",
            "Dheere-dheere poora din badalne lagta hai.",
            "Yahi chhota badlav bade decisions aasaan bana deta hai.",
            "Aur best part — yeh kisi ki permission par nahi rukta.",
        ],
        "cta": [
            "Ise save karo aur us insaan ko bhejo jise yeh sunna zaroori hai.",
            "Follow karo, agli reel mein iska next step milega.",
            "Comment mein likho: aaj kaunsa ek kadam loge?",
            "Save kar lo, warna kal wahi bahana milega.",
            "Us dost ko tag karo jo hamesha kal se shuru karta hai.",
            "Follow for one small change, one big result.",
            "Save karo, warna algorithm ise chhupa dega.",
            "Comment START aur aaj shuru karo.",
            "Ise us dost ko bhejo jo is waqt himmat dhoondh raha hai.",
            "Agli baar mann hare toh yeh reel phir dekhna.",
        ],
        "captions": [
            "{title}\n\n{angle}\n\nSave karo aur aage bhejo.",
            "{angle}\n\nAapka experience kya hai? Comment mein batao.",
            "{title}\n\n{angle}\n\nFollow karo — roz ek kaam ki baat.",
            "Chhota kadam, bada badlav. {angle}",
            "Yeh reel us insaan ke liye hai jo {topic} mein atka hai.",
            "{angle}\n\nSave karo, kyunki kal phir wahi bahana milega.",
        ],
    },
}


_PILLAR_TAGS = {
    "motivation": ["motivation", "selfgrowth", "inspiration", "mindset"],
    "discipline": ["discipline", "consistency", "selfgrowth", "habits"],
    "finance": ["finance", "moneytips", "savings", "personalfinance"],
    "health": ["health", "fitness", "wellness", "healthtips"],
    "relationships": ["relationships", "love", "dating", "rishta"],
    "career": ["career", "jobs", "success", "careergrowth"],
    "confidence": ["confidence", "selfworth", "mindset", "boundaries"],
    "habits": ["habits", "productivity", "routine", "focus"],
    "facts": ["facts", "didyouknow", "psychology", "science"],
    "custom": ["reels", "viral", "selfgrowth"],
}


def _short(text: str, limit: int = 72) -> str:
    text = _tidy(text)
    if len(text) <= limit:
        return text
    cut = text[:limit].rsplit(" ", 1)[0].strip()
    return (cut or text[:limit]).rstrip(".,;:!?")


def _hashtags(pillar: str, topic: str, niche: str,
              key: str) -> list[str]:
    tags = list(_PILLAR_TAGS.get(pillar, _PILLAR_TAGS["custom"]))
    tags += ["reels", "viral", "shorts"]
    if key == "hi":
        tags.append("hindireels")
    elif key == "hinglish":
        tags.append("hinglish")
    for word in re.findall(r"[a-zA-Z]{4,}", topic or niche or ""):
        low = word.lower()
        if low not in tags:
            tags.append(low)
    out: list[str] = []
    for tag in tags:
        tag = re.sub(r"[^a-z0-9]", "", tag.lower())
        if tag and tag not in out:
            out.append(tag)
    return out[:8]


def _scene_beats(scenes: int, hook: str, pools: dict[str, list[str]],
                 rng: random.Random) -> list[str]:
    def pick(group: str) -> str:
        return rng.choice(pools[group])

    if scenes <= 3:
        core = [hook, pick("mechanism"), pick("cta")]
    elif scenes == 4:
        core = [hook, pick("context"), pick("action"), pick("cta")]
    elif scenes == 5:
        core = [hook, pick("context"), pick("mechanism"),
                pick("action"), pick("cta")]
    elif scenes == 6:
        core = [hook, pick("context"), pick("mechanism"),
                pick("proof"), pick("action"), pick("cta")]
    elif scenes == 7:
        core = [hook, pick("context"), pick("mechanism"),
                pick("proof"), pick("action"), pick("payoff"), pick("cta")]
    else:
        core = [hook, pick("context"), pick("mechanism"),
                pick("proof"), pick("action"), pick("payoff"), pick("cta")]
        extra_groups = ["context", "mechanism", "proof", "action", "payoff"]
        while len(core) < scenes:
            core.insert(-1, pick(rng.choice(extra_groups)))
    while len(core) < scenes:
        core.insert(-1, pick("mechanism"))
    return core[:scenes]


_MONEY_TOPIC_RE = re.compile(
    r"(?:₹|rs\.?\s*|inr\s*)?(\d[\d,]*(?:\.\d+)?)\s*"
    r"(k|lakh|lakhs|crore|crores|million|mn)?\s*"
    r"(rupees?|rupaye|rs\.?|inr|dollars?|usd)\b", re.I)
_MONEY_MULT = {"k": 1000, "lakh": 100000, "lakhs": 100000,
               "crore": 10000000, "crores": 10000000,
               "million": 1000000, "mn": 1000000}


def _money_amount(value: float) -> str:
    if abs(value - round(value)) < 0.01:
        return f"{int(round(value)):,}"
    return f"{value:,.2f}".rstrip("0").rstrip(".")


def _money_template(topic: str, niche: str, scenes: int,
                    language: str) -> dict | None:
    """Exact arithmetic fallback for English money topics with a stated rate.

    This keeps the pipeline useful when every LLM draft fails numeric lint.
    The topic figure remains authoritative and all other values are derived
    with the same daily x 30 x 12 convention required by the prompt.
    """
    if language_key(language) != "en":
        return None
    text = str(topic or "")
    match = _MONEY_TOPIC_RE.search(text)
    if not match:
        return None
    value = float(match.group(1).replace(",", ""))
    value *= _MONEY_MULT.get((match.group(2) or "").lower(), 1)
    low = text.lower()
    if re.search(r"\b(year|yearly|annual|annum)\b", low):
        annual, monthly = value, value / 12
        daily = monthly / 30
    elif re.search(r"\b(month|monthly)\b", low):
        monthly, daily = value, value / 30
        annual = monthly * 12
    elif re.search(r"\b(day|daily)\b", low):
        daily, monthly = value, value * 30
        annual = monthly * 12
    else:
        return None

    annual_s, monthly_s, daily_s = map(
        _money_amount, (annual, monthly, daily))
    hook = f"₹{annual_s} a year is what daily chai can cost."
    beats = [
        hook,
        f"That is ₹{monthly_s} a month.",
        f"The base cost is about ₹{daily_s} a day.",
        (f"₹{daily_s} a day becomes ₹{monthly_s} a month, then "
         f"₹{annual_s} a year."),
        "Brew tea at home and move the difference to savings.",
        f"Save this chai tip and keep ₹{annual_s} a year.",
    ]
    extras = [
        "Track the expense for one week before changing the habit.",
        "Automate the same amount into a separate savings account.",
        "Small repeated costs matter because they recur every day.",
        "Review the total at the end of each month.",
    ]
    count = max(3, min(10, int(scenes)))
    if count == 3:
        beats = [beats[0], beats[3], beats[-1]]
    elif count == 4:
        beats = [beats[0], beats[2], beats[3], beats[-1]]
    elif count == 5:
        beats = [beats[0], beats[1], beats[2], beats[3], beats[-1]]
    elif count > 6:
        beats = beats[:-1] + extras[:count - 6] + [beats[-1]]
    beats = beats[:count]
    prompts = [
        "steaming Indian chai cup on a wooden table, warm natural light",
        "Indian rupee notes beside a monthly budget notebook",
        "single chai cup beside Indian rupee coins, close-up",
        "calculator and calendar beside Indian rupee notes",
        "homemade tea brewing in a clean Indian kitchen",
        "hand moving Indian rupee notes into a glass savings jar",
    ]
    while len(prompts) < count:
        prompts.insert(-1, "simple household budget notebook and calculator")
    return {
        "title": f"The ₹{annual_s} Daily Chai Mistake",
        "hook": hook,
        "scenes": [{
            "narration": beat,
            "image_prompt": (f"vertical 9:16 photo of {prompts[i]}, safe for "
                             "work, modest, no text, no logos"),
            "on_screen": " ".join(beat.upper().split()[:6]),
        } for i, beat in enumerate(beats)],
        "caption": (f"Daily chai can add up to ₹{annual_s} a year. "
                    "Save this reel and track your total."),
        "hashtags": _hashtags("money", topic, niche, "en"),
        "provider": "template",
        "similarity": 0.0,
    }


def _template(topic: str, niche: str, scenes: int,
              language: str = "English", angle: dict | str | None = None,
              avoid: list[str] | None = None,
              rng: random.Random | None = None) -> dict:
    money = _money_template(topic, niche, scenes, language)
    if money is not None:
        return money
    key = language_key(language)
    pools = _POOLS.get(key) or _POOLS["en"]
    rng = rng or random.SystemRandom()
    if isinstance(angle, dict):
        angle_text = (angle.get("text") or angle.get("angle")
                      or topic or niche or "this")
        pillar = angle.get("pillar") or "custom"
    else:
        angle_text = str(angle or topic or niche or "this")
        pillar = "custom"
    subject = (topic or angle_text or niche or "this").strip()
    short = _short(angle_text, 72)
    avoid_list = [str(x) for x in (avoid or []) if str(x).strip()]
    avoid_low = {x.strip().lower() for x in avoid_list}
    titles = [t.format(short=short, topic=subject, angle=angle_text)
              for t in pools["titles"]]
    hooks = [h.format(angle=angle_text, topic=subject)
             for h in pools["hooks"]]
    # Prefer a title and hook that were never used.  This is what guarantees
    # distinct titles/hooks for the first N reels even when every LLM is down;
    # once the pools are exhausted exact repeats are allowed again.
    fresh_titles = [t for t in titles if t.strip().lower() not in avoid_low]
    fresh_hooks = [h for h in hooks if h.strip().lower() not in avoid_low]
    title_pool = fresh_titles or titles
    hook_pool = fresh_hooks or hooks
    best: dict | None = None
    best_sim = 2.0
    for _ in range(40):
        title = rng.choice(title_pool)
        hook = rng.choice(hook_pool)
        beats = _scene_beats(max(3, min(10, int(scenes))), hook, pools, rng)
        # Fill placeholders in the beat pools.
        beats = [b.format(topic=subject, angle=angle_text) for b in beats]
        narration = " ".join(beats)
        sim = max_similarity(f"{title} {hook}", avoid_list)
        if title.strip().lower() in avoid_low or hook.strip().lower() in avoid_low:
            sim = 1.0
        if sim < best_sim:
            best_sim = sim
            picked = {
                "title": title[:120],
                "hook": hook[:200],
                "scenes": [
                    {
                        "narration": b[:600],
                        "image_prompt": (
                            f"cinematic vertical 9:16 photo illustrating "
                            f"{_short(angle_text, 120)}, Indian setting, "
                            f"dramatic natural light, realistic, no text, "
                            f"no logos")[:500],
                        "on_screen": " ".join(b.split()[:6])[:80],
                    }
                    for b in beats
                ],
                "caption": rng.choice(pools["captions"]).format(
                    title=title, angle=angle_text, topic=subject)[:600],
                "hashtags": _hashtags(pillar, subject, niche, key),
                "provider": "template",
                "similarity": round(sim, 3),
            }
            best = picked
        if sim <= 0.45:
            break
    best = best or {
        "title": short[:120] or "A fresh reel",
        "hook": angle_text[:200],
        "scenes": [{"narration": angle_text, "image_prompt": angle_text,
                    "on_screen": _short(angle_text, 60)}] * max(3, scenes),
        "caption": angle_text[:600],
        "hashtags": _hashtags(pillar, subject, niche, key),
        "provider": "template",
        "similarity": best_sim if best_sim < 2 else 0.0,
    }
    return best


# ---------------------------------------------------------------------------
# Normalisation and public entrypoint
# ---------------------------------------------------------------------------

def _normalize(data: dict, topic: str, niche: str, scenes: int,
               seconds: int) -> dict:
    title = _tidy(data.get("title") or topic or niche)[:120]
    hook = _tidy(data.get("hook") or "")
    raw_scenes = data.get("scenes")
    if not isinstance(raw_scenes, list):
        raise ValueError("scenes missing")
    out_scenes: list[dict] = []
    for s in raw_scenes[:12]:
        if not isinstance(s, dict):
            continue
        narration = _tidy(s.get("narration") or "")
        if not narration:
            continue
        on_screen = _tidy(s.get("on_screen") or "")
        if not on_screen:
            on_screen = " ".join(narration.split()[:6])
        out_scenes.append({
            "narration": narration[:600],
            "image_prompt": _tidy(s.get("image_prompt") or
                                  f"cinematic vertical photo about {topic or niche}")[:500],
            "on_screen": on_screen[:80],
        })
    if len(out_scenes) < 3:
        raise ValueError("too few usable scenes")
    if not hook:
        hook = out_scenes[0]["narration"].split(".")[0][:120]
    # Deterministic repair: scene 1 must open with the exact hook line. Models
    # sometimes write a better scene 1 than the hook field; copy the hook in
    # rather than letting the video open on a line the hook never promised.
    first = out_scenes[0]["narration"]
    if hook and not first.lower().startswith(hook.lower()[:48]):
        out_scenes[0]["narration"] = f"{hook} {first}"[:600]
    tags = data.get("hashtags")
    if isinstance(tags, str):
        tags = re.split(r"[,\s]+", tags)
    if not isinstance(tags, list):
        tags = []
    tags = [_tidy(t).lstrip("#").strip().lower() for t in tags
            if str(t).strip()][:8]
    if not tags:
        tags = ["facts", "didyouknow", "shorts", "reels", "viral"]
    return {
        "title": title,
        "hook": hook[:200],
        "scenes": out_scenes[:max(3, min(10, scenes))],
        "caption": _tidy(data.get("caption") or "")[:600],
        "hashtags": tags,
        "provider": "",
    }


def _angle_fields(got: dict, angle: dict, candidate: dict,
                  angle_text: str) -> None:
    got["angle_id"] = str(angle.get("id") or "")[:128]
    got["angle_pillar"] = str(angle.get("pillar") or "")[:32]
    got["angle"] = str(candidate.get("angle") or angle_text or "")[:240]
    got["angle_text"] = str(angle_text or "")[:240]
    got["angle_archetype"] = str(candidate.get("archetype")
                                  or angle.get("archetype") or "")[:32]
    got["angle_emotion"] = str(candidate.get("emotion")
                               or angle.get("emotion") or "")[:32]
    got["angle_audience"] = str(candidate.get("audience")
                                or angle.get("audience") or "")[:64]
    got["hook_formula"] = str(candidate.get("formula") or "")[:64]


def _clean_rubric(raw: dict | None) -> dict:
    out: dict[str, float] = {}
    for key in ("hook", "curiosity", "pacing", "specificity", "payoff",
                "accuracy"):
        try:
            value = float((raw or {}).get(key, 0))
        except (TypeError, ValueError):
            value = 0.0
        out[key] = round(max(0.0, min(10.0, value)), 1)
    return out


async def _grade_with_doctor(script: dict, topic: str, language: str,
                             scenes: int, seconds: int, settings, *,
                             allow_rewrite: bool) -> tuple[dict, str, str]:
    issues = lint_script(script, seconds, scenes, language, topic=topic)
    prompt = _doctor_prompt(script, topic, language, scenes, seconds, issues,
                            allow_rewrite=allow_rewrite)
    required = {"hook", "curiosity", "pacing", "specificity", "payoff",
                "accuracy"}

    def _check(text: str) -> None:
        data = _parse(text)
        raw_rubric = data.get("rubric") if isinstance(data, dict) else None
        if not isinstance(raw_rubric, dict) or not required.issubset(raw_rubric):
            raise ValueError("doctor rubric missing")

    text, provider, err = await _run_chain(
        prompt, settings,
        temperature=_float_setting(
            settings, "FACELESS_SCRIPT_DOCTOR_TEMPERATURE", 0.2),
        max_tokens=3200 if allow_rewrite else 900, json_mode=True,
        validator=_check)
    if not text:
        return {}, provider, err
    try:
        data = _parse(text)
    except Exception as exc:
        return {}, provider, f"{provider}: bad doctor JSON: {str(exc)[:160]}"
    raw_rubric = data.get("rubric") if isinstance(data, dict) else None
    if not isinstance(raw_rubric, dict) or not required.issubset(raw_rubric):
        return {}, provider, f"{provider}: doctor rubric missing"
    data["rubric"] = _clean_rubric(raw_rubric)
    return data, provider, ""


async def _review_script(script: dict, topic: str, language: str, scenes: int,
                         seconds: int, settings) -> dict:
    """Grade one draft and accept only a valid, non-worse rewrite."""
    baseline = deterministic_rubric(
        script, seconds, scenes, language, topic=topic)
    script.update(baseline)
    script["doctor_provider"] = ""
    script["doctor_issues"] = []
    script["rewritten"] = False
    if not bool(getattr(settings, "FACELESS_SCRIPT_DOCTOR_ENABLED", False)):
        return script

    review, provider, err = await _grade_with_doctor(
        script, topic, language, scenes, seconds, settings,
        allow_rewrite=True)
    script["doctor_provider"] = provider
    if err:
        script["doctor_error"] = err[:300]
        return script
    original_rubric = review["rubric"]
    original_score = rubric_score(original_rubric)
    script["rubric"] = original_rubric
    script["quality_score"] = original_score
    script["doctor_issues"] = [str(x)[:240] for x in (
        review.get("issues") or []) if str(x).strip()][:10]

    rewrite = review.get("rewritten_script")
    if not isinstance(rewrite, dict):
        return script
    try:
        candidate = _normalize(rewrite, topic, "", scenes, seconds)
    except Exception as exc:
        script["rewrite_rejected"] = f"invalid JSON structure: {str(exc)[:160]}"
        return script
    for key in ("provider", "ideation_provider", "angle_id", "angle_pillar",
                "angle", "angle_text", "angle_archetype", "angle_emotion",
                "angle_audience", "hook_formula", "similarity", "attempts"):
        if key in script:
            candidate[key] = script[key]
    rewrite_baseline = deterministic_rubric(
        candidate, seconds, scenes, language, topic=topic)
    candidate.update(rewrite_baseline)
    if candidate["lint_issues"]:
        script["rewrite_rejected"] = "; ".join(
            candidate["lint_issues"][:4])[:400]
        return script

    regrade, regrade_provider, regrade_err = await _grade_with_doctor(
        candidate, topic, language, scenes, seconds, settings,
        allow_rewrite=False)
    if not regrade or regrade_err:
        script["rewrite_rejected"] = (
            "rewrite could not be independently re-graded: "
            f"{regrade_err or 'rubric missing'}")[:400]
        return script
    candidate["rubric"] = regrade["rubric"]
    candidate["quality_score"] = rubric_score(regrade["rubric"])
    candidate["doctor_provider"] = regrade_provider or provider
    if float(candidate["quality_score"]) < float(original_score):
        script["rewrite_rejected"] = (
            f"score decreased {original_score:.1f} -> "
            f"{float(candidate['quality_score']):.1f}")
        return script
    candidate["rewritten"] = True
    candidate["doctor_issues"] = script["doctor_issues"]
    return candidate


async def _write_one(topic: str = "", niche: str = "",
                     language: str = "English", scenes: int = 6,
                     seconds: int = 35,
                     seeds: list[str] | None = None,
                     feedback: str = "", settings=None,
                     angle: dict | str | None = None,
                     avoid: list[str] | None = None) -> dict:
    s = settings or get_settings()
    scenes = max(3, min(10, int(scenes or s.FACELESS_SCENES)))
    seconds = max(15, min(90, int(seconds or s.FACELESS_TARGET_SECONDS)))
    key = language_key(language)
    angle_dict = angle if isinstance(angle, dict) else {}
    angle_text = (angle_dict.get("text")
                  or (angle if isinstance(angle, str) else "")
                  or topic or niche or "")
    avoid_list = [str(x).strip()[:240] for x in (avoid or [])
                  if str(x).strip()][:40]
    avoid_low = {x.strip().lower() for x in avoid_list}
    rng = random.SystemRandom()

    # Step A: ideate 8 specific executions of the chosen angle.  If the LLM
    # chain is down we still have the bank angle, so this is optional.
    candidate: dict | None = None
    ideation_provider = ""
    last_err = ""
    if bool(getattr(s, "FACELESS_IDEATION_ENABLED", True)):
        candidate, ideation_provider, last_err = await _ideate(
            topic, niche or s.FACELESS_DEFAULT_NICHE, language, angle_text,
            avoid_list, s, rng=rng)
    if candidate is None:
        candidate = {"angle": angle_text, "title": "", "hook": "",
                     "archetype": angle_dict.get("archetype", ""),
                     "emotion": angle_dict.get("emotion", ""),
                     "audience": angle_dict.get("audience", ""),
                     "scores": {}, "total": 0.0}

    threshold = max(0.3, min(0.95, _float_setting(
        s, "FACELESS_DEDUPE_THRESHOLD", 0.55)))
    retries = max(0, min(3, int(_float_setting(
        s, "FACELESS_DEDUPE_RETRIES", 2))))
    best: dict | None = None
    best_sim = 2.0
    best_rank: tuple[int, float] = (99, 2.0)
    attempts = 0
    attempt_feedback = feedback
    for _ in range(1 + retries):
        prompt = _script_prompt(
            topic, niche or s.FACELESS_DEFAULT_NICHE, language, scenes,
            seconds, seeds, attempt_feedback, angle_text, candidate, avoid_list)

        def _check(text: str) -> None:
            _normalize(_parse(text), topic, niche, scenes, seconds)

        text, provider, err = await _run_chain(
            prompt, s,
            temperature=_float_setting(s, "FACELESS_SCRIPT_TEMPERATURE", 0.75),
            max_tokens=2800, json_mode=True, validator=_check)
        attempts += 1
        if not text:
            last_err = err or last_err
            break
        try:
            got = _normalize(_parse(text), topic, niche, scenes, seconds)
        except Exception as exc:
            last_err = f"{provider}: bad script JSON: {str(exc)[:160]}"
            continue
        got["provider"] = provider
        _angle_fields(got, angle_dict, candidate, angle_text)
        probe = f"{got['title']} {got['hook']} {got['scenes'][0]['narration'][:140]}"
        sim = max_similarity(probe, avoid_list)
        if (got["title"].strip().lower() in avoid_low
                or got["hook"].strip().lower() in avoid_low):
            sim = 1.0
        got["similarity"] = round(sim, 3)
        got["attempts"] = attempts
        issues = lint_script(got, seconds, scenes, language, topic=topic)
        got["hook_score"] = hook_score(got.get("hook") or "", language)["score"]
        got["lint_issues"] = issues
        rank = (len(issues), sim)
        if rank < best_rank:
            best, best_rank, best_sim = got, rank, sim
        if sim <= threshold and not issues:
            best, best_rank, best_sim = got, rank, sim
            break
        if issues:
            # Feed the concrete lint failures into the next attempt's brief.
            attempt_feedback = (
                (feedback.strip() + "\n") if feedback.strip() else "")
            attempt_feedback += (
                "Fix these script issues and return the whole JSON again:\n- "
                + "\n- ".join(issues[:8]))

    # Never return a numerically or structurally invalid LLM draft merely
    # because it is novel. Before this guard, the least-similar bad draft
    # could win after the retry budget was exhausted.
    if (best is not None and best_sim <= threshold
            and not (best.get("lint_issues") or [])):
        best["ideation_provider"] = ideation_provider
        best["fallback_reason"] = last_err if last_err else "; ".join(
            best.get("lint_issues") or [])[:300]
        return best

    # Step C: randomized local template.  Compare it with the least-similar
    # LLM attempt so a repeated hook never wins just because it is prettier.
    template = _template(topic, niche or s.FACELESS_DEFAULT_NICHE, scenes,
                         language, angle=angle_dict or angle_text,
                         avoid=avoid_list, rng=rng)
    template["provider"] = "template"
    template["ideation_provider"] = ideation_provider
    template["attempts"] = attempts
    template["similarity"] = round(float(template.get("similarity") or 0), 3)
    _angle_fields(template, angle_dict, candidate, angle_text)
    if (best is not None and not (best.get("lint_issues") or [])
            and best_sim <= float(template["similarity"])):
        best["ideation_provider"] = ideation_provider
        best["fallback_reason"] = last_err or (
            f"similarity {best_sim:.2f}")
        return best
    template["fallback_reason"] = last_err or "local template"
    return template


def _candidate_summary(script: dict, rank: int, selected: bool = False) -> dict:
    return {
        "rank": rank,
        "selected": bool(selected),
        "title": str(script.get("title") or "")[:120],
        "hook": str(script.get("hook") or "")[:200],
        "quality_score": round(float(script.get("quality_score") or 0), 1),
        "hook_score": int(script.get("hook_score") or 0),
        "rubric": dict(script.get("rubric") or {}),
        "lint_issues": list(script.get("lint_issues") or [])[:10],
        "similarity": round(float(script.get("similarity") or 0), 3),
        "provider": str(script.get("provider") or "")[:32],
        "doctor_provider": str(script.get("doctor_provider") or "")[:32],
        "hook_formula": str(script.get("hook_formula") or "")[:64],
        "archetype": str(script.get("angle_archetype") or "")[:32],
        "rewritten": bool(script.get("rewritten")),
        "attempts": int(script.get("attempts") or 0),
    }


def _winner_key(script: dict) -> tuple:
    issues = script.get("lint_issues") or []
    return (
        not bool(issues),
        float(script.get("quality_score") or 0),
        int(script.get("hook_score") or 0),
        -float(script.get("similarity") or 0),
        -int(script.get("attempts") or 0),
    )


async def write_script(topic: str = "", niche: str = "",
                       language: str = "English", scenes: int = 6,
                       seconds: int = 35,
                       seeds: list[str] | None = None,
                       feedback: str = "", settings=None,
                       angle: dict | str | None = None,
                       avoid: list[str] | None = None) -> dict:
    """Generate complete scripts, review them, and return the winner.

    Production defaults to two complete candidates. Lightweight callers that
    provide a minimal settings stub keep the legacy single-candidate behavior
    unless they explicitly define ``FACELESS_SCRIPT_CANDIDATES``.
    """
    s = settings or get_settings()
    count = max(1, min(4, int(getattr(
        s, "FACELESS_SCRIPT_CANDIDATES", 1))))
    prompt_version = str(getattr(
        s, "FACELESS_PROMPT_VERSION", "script-doctor-v1"))[:64]
    candidates: list[dict] = []
    candidate_avoid = list(avoid or [])
    for index in range(count):
        extra_feedback = feedback
        if index:
            extra_feedback = ((feedback.strip() + "\n") if feedback.strip()
                              else "")
            extra_feedback += (
                "Create a genuinely different execution from the prior "
                "candidates: use another hook formula, framing, first visual "
                "and story structure while preserving the factual topic.")
        draft = await _write_one(
            topic=topic, niche=niche, language=language, scenes=scenes,
            seconds=seconds, seeds=seeds, feedback=extra_feedback,
            settings=s, angle=angle, avoid=candidate_avoid)
        reviewed = await _review_script(
            draft, topic or niche, language, scenes, seconds, s)
        reviewed["prompt_version"] = prompt_version
        reviewed["candidate_number"] = index + 1
        candidates.append(reviewed)
        candidate_avoid.extend([
            str(reviewed.get("title") or ""),
            str(reviewed.get("hook") or ""),
        ])

    ranked = sorted(candidates, key=_winner_key, reverse=True)
    winner = ranked[0]
    summaries = []
    for rank, candidate in enumerate(ranked, 1):
        summaries.append(_candidate_summary(
            candidate, rank, selected=candidate is winner))
    winner["candidate_rank"] = 1
    winner["candidate_count"] = len(candidates)
    winner["candidate_scores"] = summaries
    return winner


async def agent_chat(prompt: str, settings=None, *, system: str = "",
                     max_tokens: int = 300, temperature: float = 0.4
                     ) -> tuple[str, str, str]:
    """One-shot text chat through SCRIPT_PROVIDERS (NVIDIA/Nova/Groq/...).

    Used by the Telegram assistant and other agent commands that need a plain
    reply rather than the JSON script schema.
    """
    s = settings or get_settings()
    full = (f"{system.strip()}\n\n{prompt.strip()}" if system.strip()
            else (prompt or "").strip())
    err = ""
    for name in _providers(s):
        try:
            text = await _call_provider(
                name, full, s, temperature=temperature,
                max_tokens=max_tokens, json_mode=False)
            if text and text.strip():
                return text.strip(), name, ""
            err = f"{name}: empty response"
        except Exception as exc:
            err = f"{name}: {str(exc)[:220]}"
    return "", "", err


# Keep these helpers importable for tests and other modules.
__all__ = ["write_script", "pick_angle", "agent_chat"]
