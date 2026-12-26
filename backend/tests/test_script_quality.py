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


def test_prompts_include_formula_bank_and_lint_rules():
    script_prompt = sw._script_prompt(
        "saving money", "money", "Hindi", 5, 30, None, "",
        "cutting chai saves 14400 a year", {"hook": "hook here", "title": "t"},
        ["old reel"])
    assert "Hook formula bank" in script_prompt
    assert "Cost Confession" in script_prompt
    assert "image_prompt is the exception: ALWAYS English" in script_prompt
    assert "5-12 spoken words" in script_prompt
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
    assert "hook scored" in prompts[1]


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
