"""Script quality gates, prompt upgrade and NVIDIA/Nova provider wiring."""

import asyncio
from types import SimpleNamespace

import httpx

from app.infrastructure.ai import script_writer as sw
from app.infrastructure.ai.script_quality import (
    HOOK_FORMULAS, formula_bank, hook_score, lint_script)
from app.infrastructure.credentials.store import (
    CredentialPool, _canonical_provider, _normalize_provider)
from app.infrastructure.credentials.validation import (
    PROBES, _INVALID, _VALID, probe_nova, probe_nvidia)
from app.infrastructure.credentials.runtime import _provider_map


def test_hook_bank_has_26_formulas_and_scores_hooks():
    assert len(HOOK_FORMULAS) == 26
    bank = formula_bank()
    assert "Cost Confession" in bank and "The Superlative" in bank

    strong = hook_score("Stop saving 10% of your salary. Do this instead.")
    assert strong["score"] >= 50, strong
    assert strong["specificity"] >= 45
    assert strong["frontload"] >= 90

    weak = hook_score("Hey guys, in this video I will tell you how to succeed.")
    assert weak["dealbreaker"] is True
    assert weak["score"] <= 20


def _good_script():
    return {
        "title": "Why cutting chai beats cutting rent",
        "hook": "Stop wasting 500 rupees on chai. Save it instead.",
        "scenes": [
            {"narration": ("Stop wasting 500 rupees on chai. Save it instead. "
                           "Most students spend 3000 rupees a month on tea."),
             "image_prompt": "Indian student holding a teacup at a chai stall",
             "on_screen": "500 RUPEES ON CHAI"},
            {"narration": "One 40 rupee cutting chai a day is 1200 rupees a month.",
             "image_prompt": "close-up of a glass cup of chai on a wooden table",
             "on_screen": "40 RUPEES A DAY"},
            {"narration": "That 1200 becomes 14400 rupees a year you never see.",
             "image_prompt": "coins stacked beside a notebook with a calculator",
             "on_screen": "14400 RUPEES A YEAR"},
            {"narration": "Save this reel. Stop wasting 500 rupees today.",
             "image_prompt": "student smiling while putting coins in a jar",
             "on_screen": "SAVE THIS REEL"},
        ],
        "caption": "How much chai money are you burning every month? Save this reel.",
        "hashtags": ["reels", "money", "students", "india", "savings"],
    }


def test_lint_script_passes_good_and_flags_bad():
    good = lint_script(_good_script(), 20, 4, "English")
    assert good == [], good

    bad = {
        "title": "Random",
        "hook": "Hey guys watch this",
        "scenes": [
            {"narration": "Something random happens today.",
             "image_prompt": "कुछ भी", "on_screen": "WATCH"},
            {"narration": "Then more things happen one after another slowly.",
             "image_prompt": "random street", "on_screen": "THEN MORE HAPPENS"},
            {"narration": "Okay bye.",
             "image_prompt": "random street", "on_screen": "BYE"},
        ],
        "caption": "x",
        "hashtags": ["x"],
    }
    issues = " | ".join(lint_script(bad, 20, 3, "English"))
    assert "hook scored" in issues
    assert "scene 1 narration must open" in issues
    assert "image_prompt must be English" in issues
    assert "concrete" in issues
    assert "last scene needs one clear ask" in issues


def test_lint_catches_bad_math_caption_drift_and_ignored_topic():
    live = {
        "title": "t", "hook": "I tracked for 60 days. Real numbers.",
        "scenes": [
            {"narration": "I tracked for 60 days. Real numbers.",
             "image_prompt": "a", "on_screen": "A"},
            {"narration": "Daily chai costs ₹25.",
             "image_prompt": "a", "on_screen": "B"},
            {"narration": "That’s ₹1,825 a month.",
             "image_prompt": "a", "on_screen": "C"},
            {"narration": "Yearly? It hits ₹21,900.",
             "image_prompt": "a", "on_screen": "D"},
            {"narration": "But skip one daily.",
             "image_prompt": "a", "on_screen": "E"},
            {"narration": "Save. Tracked.",
             "image_prompt": "a", "on_screen": "F"},
        ],
        "caption": ("One small change saved me ₹14,400 in a year. "
                    "What daily habit could you adjust to save?"),
        "hashtags": ["x"],
    }
    issues = " | ".join(lint_script(
        live, 35, 6, "English",
        topic="why cutting daily chai saves you 14400 rupees a year"))
    assert "arithmetic does not add up" in issues
    assert "750 a month" in issues
    assert "caption says 14,400" in issues
    assert "topic's figure 14,400" in issues


def test_lint_accepts_consistent_math_and_caption():
    good = {
        "title": "Chai math",
        "hook": "Stop wasting 14400 rupees on daily chai.",
        "scenes": [
            {"narration": "Stop wasting 14400 rupees on daily chai.",
             "image_prompt": "chai glass", "on_screen": "STOP WASTING"},
            {"narration": "At ₹40 a day that is ₹1,200 a month.",
             "image_prompt": "chai glass", "on_screen": "₹1,200 A MONTH"},
            {"narration": "Yearly it drains ₹14,400 from your pocket.",
             "image_prompt": "coins in jar", "on_screen": "₹14,400 A YEAR"},
            {"narration": "Save this chai reel and track 14400.",
             "image_prompt": "coins in jar", "on_screen": "SAVE THIS"},
        ],
        "caption": "That chai habit drains ₹14,400 a year. Save this reel.",
        "hashtags": ["money"],
    }
    issues = lint_script(good, 25, 4, "English",
                         topic="cutting daily chai saves 14400 rupees a year")
    assert not [i for i in issues if "arithmetic" in i], issues
    assert not [i for i in issues if "caption" in i], issues
    assert not [i for i in issues if "topic's figure" in i], issues


def test_stock_query_slims_prompts_and_keeps_rupee_hint():
    from app.infrastructure.ai.image_gen import _stock_query
    q = _stock_query(
        "Stack of Indian rupee notes beside a calculator, overhead view, "
        "clean lighting, vertical 9:16 composition, safe for work")
    assert "Indian" in q and "rupee" in q and "calculator" in q
    assert "lighting" not in q and "overhead" not in q and "composition" not in q
    assert len(q.split()) <= 6
    q2 = _stock_query("Close-up of a steaming cup of chai on a saucer, "
                      "natural lighting, vertical frame")
    assert q2 == "steaming cup chai saucer", q2
    q3 = _stock_query("A hand placing ₹ coin into a glass jar, soft focus")
    assert "rupee" in q3.lower()


def test_default_image_providers_are_safe_stock_only():
    from app.core.config import Settings
    providers = [p.strip() for p in Settings().IMAGE_PROVIDERS.split(",")]
    assert "pollinations" not in providers
    assert providers == ["unsplash", "pexels"]


def test_prompts_include_formula_bank_and_lint_rules():
    script_prompt = sw._script_prompt(
        "saving money", "money", "Hindi", 5, 30, None, "",
        "cutting chai saves 14400 a year", {"hook": "hook here", "title": "t"},
        ["old reel"])
    assert "Hook formula bank" in script_prompt
    assert "Cost Confession" in script_prompt
    assert "image_prompt is the exception: ALWAYS English" in script_prompt
    assert "5-12 spoken words" in script_prompt
    assert "Numbers must add up exactly" in script_prompt
    assert "caption may only repeat a figure" in script_prompt
    assert '"scenes"' in script_prompt
    ideation = sw._ideation_prompt(
        "saving", "money", "Hindi", "angle", [], 8)
    assert "Hook formula bank" in ideation
    assert "Catches" not in ideation


def test_provider_aliases_and_catalog_codes():
    assert _normalize_provider("catalogNvidia") == "catalognvidia"
    assert _canonical_provider("catalognvidia", {}) == "nvidia"
    assert _canonical_provider("catalogNova", {}) == "nova"
    merged = _provider_map('{"100": "groq"}')
    assert merged["100"] == "groq"
    assert merged["777934"] == "nvidia"
    assert merged["962735"] == "nova"
    assert _canonical_provider("777934", merged) == "nvidia"
    assert _canonical_provider("962735", merged) == "nova"


def test_full_catalog_map_and_probes_cover_wired_providers():
    # The whole APIKeys DB is addressable: every ApiType Hope can use maps
    # to the canonical provider name its adapter/pool expects.
    merged = _provider_map("")
    expected = {
        "130": "gemini", "140": "cohere", "160": "stability",
        "180": "replicate", "199": "elevenlabs", "210": "kling",
        "240": "piapi", "250": "groq", "260": "mistral",
        "360": "assemblyai", "370": "deepgram", "400": "upstage",
        "405": "leonardo", "424": "sarvam", "426": "unsplash",
        "777934": "nvidia", "962735": "nova",
    }
    for code, name in expected.items():
        assert merged[code] == name, (code, merged.get(code))
    # .env JSON overrides win without dropping the rest of the defaults.
    custom = _provider_map('{"100": "groq"}')
    assert custom["100"] == "groq"
    assert custom["370"] == "deepgram"
    from app.infrastructure.credentials.validation import (
        probe_deepgram, probe_mistral)
    assert PROBES["deepgram"] is probe_deepgram
    assert PROBES["mistral"] is probe_mistral


def test_default_provider_lists_include_deepgram_mistral_upstage():
    from app.core.config import Settings
    s = Settings()
    assert "deepgram" in [p.strip() for p in s.TTS_PROVIDERS.split(",")]
    script = [p.strip() for p in s.SCRIPT_PROVIDERS.split(",")]
    assert "mistral" in script and "upstage" in script
    allow = Settings.model_fields[
        "CREDENTIALS_PROVIDER_ALLOWLIST"].default
    allow = [p.strip() for p in allow.split(",")]
    assert "deepgram" in allow and "mistral" in allow

    async def dispatch():
        seen = []

        async def fake_with_credential(provider, fallback, op):
            seen.append(provider)
            return await op("test-key")

        async def fake_llm(prompt, key, model, **kw):
            return "OK"

        orig = (sw.with_credential, sw._mistral, sw._upstage)
        sw.with_credential, sw._mistral, sw._upstage = (
            fake_with_credential, fake_llm, fake_llm)
        try:
            for name in ("mistral", "upstage"):
                got = await sw._call_provider(
                    name, "hi", SimpleNamespace(
                        FACELESS_TOP_P=0.95,
                        FACELESS_PRESENCE_PENALTY=0.3,
                        MISTRAL_API_KEY="", UPSTAGE_API_KEY="",
                        MISTRAL_SCRIPT_MODEL="mistral-small-latest",
                        UPSTAGE_SCRIPT_MODEL="solar-mini4"),
                    temperature=0.1, max_tokens=8, json_mode=False)
                assert got == "OK"
        finally:
            (sw.with_credential, sw._mistral, sw._upstage) = orig
        assert seen == ["mistral", "upstage"]

    asyncio.run(dispatch())


def test_catalog_keys_load_into_pool(tmp_path):
    import sqlite3

    db = tmp_path / "catalog.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE api_credentials ("
        "provider TEXT, api_key TEXT, priority INTEGER, status TEXT)")
    con.executemany(
        "INSERT INTO api_credentials (provider, api_key, priority, status) "
        "VALUES (?, ?, ?, ?)",
        [("catalognvidia", "nvapi-key", 5, "active"),
         ("catalognova", "nova-key", 5, "active"),
         ("garbage", "junk", 1, "active")])
    con.commit()
    con.close()

    async def run():
        pool = CredentialPool(
            database_url=f"sqlite+aiosqlite:///{db.as_posix()}",
            table="api_credentials", cache_seconds=0,
            provider_allowlist="nvidia,nova,gemini,groq,cohere,cerebras")
        await pool.start()
        assert set(pool.cached_counts()) == {"nvidia", "nova"}
        assert await pool.key_for("nvidia") == "nvapi-key"
        assert await pool.key_for("nova") == "nova-key"
        await pool.close()

    asyncio.run(run())


def test_nvidia_and_nova_probes_registered_and_classified():
    assert PROBES["nvidia"] is probe_nvidia
    assert PROBES["nova"] is probe_nova
    seen = []

    def handler(request: httpx.Request) -> httpx.Response:
        seen.append((str(request.url), request.headers.get("authorization")))
        if "nvidia" in str(request.url):
            return httpx.Response(200, json={"choices": [
                {"message": {"content": "OK"}}]})
        return httpx.Response(403, text="")

    async def run():
        async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)) as client:
            nv = await probe_nvidia(client, "nvapi-test")
            no = await probe_nova(client, "nova-test")
        assert nv.status == _VALID and nv.valid
        assert no.status == _INVALID or no.status == "blocked"
        assert no.valid is False
        assert any("integrate.api.nvidia.com/v1/chat/completions" in u
                   for u, _ in seen)
        assert any("api.nova.amazon.com/v1/chat/completions" in u
                   for u, _ in seen)
        assert all(h == "Bearer nvapi-test" or h == "Bearer nova-test"
                   for _, h in seen)

    asyncio.run(run())


def test_script_chain_uses_nvidia_nova_and_lint_feedback(monkeypatch):
    settings = SimpleNamespace(
        FACELESS_DEFAULT_NICHE="facts", FACELESS_SCENES=4,
        FACELESS_TARGET_SECONDS=20, FACELESS_IDEATION_ENABLED=False,
        SCRIPT_PROVIDERS="nvidia,nova,groq,cohere,gemini",
        NVIDIA_API_KEY="nvapi-k", NOVA_API_KEY="nova-k",
        GROQ_API_KEY="", COHERE_API_KEY="", CEREBRAS_API_KEY="",
        NVIDIA_SCRIPT_MODEL="qwen/qwen4-35b-a3b",
        NVIDIA_SCRIPT_MODEL_FALLBACKS="", NOVA_SCRIPT_MODEL="nova-2-lite-v1",
        NOVA_SCRIPT_MODEL_FALLBACKS="", FACELESS_DEDUPE_RETRIES=1,
        FACELESS_DEDUPE_THRESHOLD=0.55, FACELESS_SCRIPT_TEMPERATURE=0.7)
    prompts: list[str] = []
    bad = {
        "title": "Bad draft", "hook": "Hey guys watch this",
        "scenes": [{"narration": "Something random happens.",
                    "image_prompt": "street", "on_screen": "WATCH"},
                   {"narration": "Then more things happen slowly today.",
                    "image_prompt": "street", "on_screen": "MORE"},
                   {"narration": "Okay bye now.",
                    "image_prompt": "street", "on_screen": "BYE"}],
        "caption": "x", "hashtags": ["x"],
    }
    import json

    calls = {"n": 0}

    async def fake_chain(prompt, s, **kw):
        prompts.append(prompt)
        calls["n"] += 1
        if calls["n"] == 1:
            return json.dumps(bad), "nvidia", ""
        return json.dumps(_good_script()), "nvidia", ""

    monkeypatch.setattr(sw, "_run_chain", fake_chain)
    got = asyncio.run(sw.write_script(
        topic="saving money", niche="money", language="English",
        scenes=4, seconds=20, settings=settings))
    assert got["provider"] == "nvidia"
    assert got["hook_score"] >= 50
    assert got["lint_issues"] == []
    assert len(prompts) == 2
    assert "Fix these script issues" in prompts[1]


def test_two_complete_candidates_are_reviewed_and_best_wins(monkeypatch):
    settings = SimpleNamespace(
        FACELESS_SCRIPT_CANDIDATES=2,
        FACELESS_PROMPT_VERSION="test-v1")
    drafts = [_good_script(), _good_script()]
    drafts[0]["title"] = "Candidate one"
    drafts[1]["title"] = "Candidate two"
    calls = {"write": 0, "review": 0}

    async def fake_write(**kwargs):
        index = calls["write"]
        calls["write"] += 1
        return dict(drafts[index])

    async def fake_review(script, *args, **kwargs):
        calls["review"] += 1
        script = dict(script)
        score = 71.0 if script["title"] == "Candidate one" else 89.0
        script.update({
            "quality_score": score, "hook_score": 80,
            "rubric": {"hook": 8, "curiosity": 8, "pacing": 8,
                       "specificity": 8, "payoff": 8, "accuracy": 8},
            "lint_issues": [], "similarity": 0.1, "attempts": 1,
            "provider": "fake", "rewritten": False,
        })
        return script

    monkeypatch.setattr(sw, "_write_one", fake_write)
    monkeypatch.setattr(sw, "_review_script", fake_review)
    got = asyncio.run(sw.write_script(
        topic="saving", niche="money", language="English", scenes=4,
        seconds=20, settings=settings))
    assert calls == {"write": 2, "review": 2}
    assert got["title"] == "Candidate two"
    assert got["quality_score"] == 89.0
    assert got["candidate_count"] == 2
    assert [row["quality_score"] for row in got["candidate_scores"]] == [89.0, 71.0]
    assert sum(bool(row["selected"]) for row in got["candidate_scores"]) == 1


def test_script_doctor_rejects_lower_scoring_rewrite(monkeypatch):
    settings = SimpleNamespace(
        FACELESS_SCRIPT_DOCTOR_ENABLED=True,
        FACELESS_SCRIPT_DOCTOR_TEMPERATURE=0.2)
    original = _good_script()
    rewrite = _good_script()
    rewrite["title"] = "Lower scoring rewrite"
    calls = {"n": 0}

    async def fake_grade(*args, **kwargs):
        calls["n"] += 1
        if kwargs["allow_rewrite"]:
            return ({"rubric": {"hook": 9, "curiosity": 9, "pacing": 9,
                                 "specificity": 9, "payoff": 9, "accuracy": 9},
                     "issues": [], "rewritten_script": rewrite}, "fake", "")
        return ({"rubric": {"hook": 6, "curiosity": 6, "pacing": 6,
                             "specificity": 6, "payoff": 6, "accuracy": 6}},
                "fake", "")

    monkeypatch.setattr(sw, "_grade_with_doctor", fake_grade)
    got = asyncio.run(sw._review_script(
        original, "saving money", "English", 4, 20, settings))
    assert calls["n"] == 2
    assert got["title"] == original["title"]
    assert got["quality_score"] == 90.0
    assert got["rewritten"] is False
    assert "score decreased" in got["rewrite_rejected"]


def test_invalid_llm_draft_never_wins_after_retry_budget(monkeypatch):
    settings = SimpleNamespace(
        FACELESS_DEFAULT_NICHE="money", FACELESS_SCENES=4,
        FACELESS_TARGET_SECONDS=20, FACELESS_IDEATION_ENABLED=False,
        SCRIPT_PROVIDERS="nova", NOVA_API_KEY="nova-k",
        NOVA_SCRIPT_MODEL="nova-2-lite-v1", NOVA_SCRIPT_MODEL_FALLBACKS="",
        FACELESS_DEDUPE_RETRIES=1, FACELESS_DEDUPE_THRESHOLD=0.55,
        FACELESS_SCRIPT_TEMPERATURE=0.7)
    invalid = _good_script()
    invalid["scenes"][1]["narration"] = (
        "At 150 rupees daily that is 4,500 rupees a month.")
    invalid["scenes"][2]["narration"] = (
        "Yearly it somehow becomes 14,400 rupees.")
    prompts: list[str] = []

    async def fake_chain(prompt, s, **kw):
        import json
        prompts.append(prompt)
        return json.dumps(invalid), "nova", ""

    monkeypatch.setattr(sw, "_run_chain", fake_chain)
    got = asyncio.run(sw.write_script(
        topic="daily chai saves 14400 rupees a year", niche="money",
        language="English", scenes=4, seconds=20, settings=settings))
    assert got["provider"] == "template"
    assert lint_script(
        got, 20, 4, "English",
        topic="daily chai saves 14400 rupees a year") == []
    narration = " ".join(s["narration"] for s in got["scenes"])
    assert "₹40" in narration
    assert "₹1,200" in narration
    assert "₹14,400" in narration
    assert len(prompts) == 2
    assert "Fix these script issues" in prompts[1]
    assert "arithmetic does not add up" in prompts[1]


def test_run_chain_skips_provider_with_invalid_json(monkeypatch):
    calls: list[str] = []
    replies = {"groq": "this is not json", "cohere": '{"ok": true}'}

    async def fake_call(name, prompt, s, **kw):
        calls.append(name)
        return replies[name]

    settings = SimpleNamespace(SCRIPT_PROVIDERS="groq,cohere")
    monkeypatch.setattr(sw, "_call_provider", fake_call)

    def validate(text):
        sw._parse(text)

    text, provider, err = asyncio.run(sw._run_chain(
        "prompt", settings, temperature=0.2, max_tokens=100,
        validator=validate))
    assert provider == "cohere"
    assert text == '{"ok": true}'
    assert err == ""
    assert calls == ["groq", "cohere"]


def test_agent_chat_falls_through_providers(monkeypatch):
    settings = SimpleNamespace(
        SCRIPT_PROVIDERS="nvidia,nova,groq",
        NVIDIA_API_KEY="", NOVA_API_KEY="nova-k", GROQ_API_KEY="")
    calls: list[str] = []

    async def fake_call(name, prompt, s, **kw):
        calls.append(name)
        assert kw.get("json_mode") is False
        if name == "nvidia":
            raise RuntimeError("no key")
        return "Here is your answer"

    monkeypatch.setattr(sw, "_call_provider", fake_call)
    text, provider, err = asyncio.run(
        sw.agent_chat("hello", settings, system="be brief", max_tokens=64))
    assert text == "Here is your answer"
    assert provider == "nova" and err == ""
    assert calls == ["nvidia", "nova"]
