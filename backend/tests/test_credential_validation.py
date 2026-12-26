"""Credential allowlist + local provider validation."""

import asyncio
import json
import sqlite3

import httpx

from app.infrastructure.credentials.store import CredentialPool
from app.infrastructure.credentials.validation import (
    CredentialValidator, ProbeResult, _BLOCKED, _INVALID, _LIMITED,
    _RESTRICTED, _TRANSIENT, _VALID, _classify, probe_elevenlabs, probe_piapi,
    probe_kling, probe_stability, probe_unsplash)


def _make_db(path, rows):
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE api_credentials ("
        "provider TEXT, api_key TEXT, priority INTEGER, status TEXT)")
    con.executemany(
        "INSERT INTO api_credentials (provider, api_key, priority, status) "
        "VALUES (?, ?, ?, ?)", rows)
    con.commit()
    con.close()


def _pool(db, **kwargs):
    return CredentialPool(
        database_url=f"sqlite+aiosqlite:///{db.as_posix()}",
        table="api_credentials", cache_seconds=0, **kwargs)


def test_provider_allowlist_drops_unrelated_tokens(tmp_path):
    db = tmp_path / "allow.db"
    _make_db(db, [
        ("groq", "sk-groq", 1, "active"),
        ("stripe", "sk_live_stripe", 1, "active"),
        ("facebook", "EAAB-token", 1, "active"),
        ("elevenlabs", "el-key", 1, "active"),
    ])

    async def run():
        pool = _pool(db, provider_allowlist="groq,elevenlabs")
        await pool.start()
        assert set(pool.cached_counts()) == {"groq", "elevenlabs"}
        assert await pool.keys_for("stripe") == []
        assert pool.status()["allowlist"] == ["elevenlabs", "groq"]
        await pool.close()

    asyncio.run(run())


def test_api_suffix_providers_keep_canonical_names(tmp_path):
    """piapi/weatherapi must not lose their ``api`` suffix (pi/weather).

    The pool is looked up by provider name by the PiAPI video generator and
    the weather providers, so a stripped name silently hides valid keys.
    """
    db = tmp_path / "api_suffix.db"
    _make_db(db, [
        ("piapi", "key-piapi", 1, "active"),
        ("weatherapi", "key-weather", 1, "active"),
        ("240", "key-mapped", 1, "active"),
    ])

    async def run():
        pool = _pool(
            db,
            provider_allowlist="piapi,weatherapi",
            provider_map={"240": "piapi"})
        await pool.start()
        assert set(pool.cached_counts()) == {"piapi", "weatherapi"}
        assert set(await pool.keys_for("piapi")) == {"key-piapi", "key-mapped"}
        assert await pool.keys_for("weatherapi") == ["key-weather"]
        # Legacy/aliased spellings resolve to the canonical provider.
        assert set(await pool.keys_for("pi")) == {"key-piapi", "key-mapped"}
        assert await pool.keys_for("weather") == ["key-weather"]
        await pool.close()

    asyncio.run(run())


def test_kling_probe_uses_authenticated_task_list():
    """The removed /account/costs endpoint must not hide valid Kling keys."""
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["url"] = str(request.url)
        seen["auth"] = request.headers.get("authorization", "")
        return httpx.Response(200, json={"code": 0, "message": "SUCCEED",
                                         "data": []})

    async def run():
        async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)) as client:
            result = await probe_kling(client, "access:secret")
        assert result.valid is True
        assert "/v1/videos/text2video" in seen["url"]
        assert "pageSize=1" in seen["url"]
        assert seen["auth"].startswith("Bearer ")

    asyncio.run(run())


def test_validator_persists_state_and_quarantines_auth_failures(tmp_path):
    db = tmp_path / "validate.db"
    state = tmp_path / "state" / "validation.json"
    _make_db(db, [
        ("groq", "sk-good", 3, "active"),
        ("groq", "sk-bad", 2, "active"),
        ("groq", "sk-flaky", 1, "active"),
    ])
    seen = []

    async def fake_probe(client, key):
        seen.append(key)
        if key == "sk-bad":
            return ProbeResult(_INVALID, 401, "auth rejected")
        if key == "sk-flaky":
            return ProbeResult(_TRANSIENT, 503, "provider error")
        return ProbeResult(_VALID, 200, "", "paid", "100 credits")

    async def run():
        pool = _pool(db)
        await pool.start()
        validator = CredentialValidator(
            pool, state_path=state, batch_size=10, concurrency=2,
            probes={"groq": fake_probe})
        out = await validator.run_once()
        assert out["checked"] == 3
        assert out["valid"] == 1 and out["invalid"] == 1
        assert out["transient"] == 1
        assert pool.is_quarantined("groq", "sk-bad")
        assert set(await pool.keys_for("groq")) == {"sk-good", "sk-flaky"}

        report = validator.report()
        assert report["totals"]["known"] == 3
        assert report["totals"]["valid"] == 1
        assert report["totals"]["invalid"] == 1
        assert report["totals"]["transient"] == 1
        assert report["totals"]["usable"] == 2
        assert report["totals"]["quarantined"] == 1

        raw = state.read_text(encoding="utf-8")
        assert "sk-good" not in raw and "sk-bad" not in raw
        payload = json.loads(raw)
        assert payload["version"] == 1
        assert len(payload["providers"]["groq"]["keys"]) == 3
        await pool.close()

        # A restart must restore quarantines from disk, before a new batch.
        restarted = _pool(db)
        await restarted.start()
        validator2 = CredentialValidator(
            restarted, state_path=state, probes={"groq": fake_probe})
        assert validator2.restore() == 1
        assert restarted.is_quarantined("groq", "sk-bad")
        assert set(await restarted.keys_for("groq")) == {"sk-good", "sk-flaky"}
        await restarted.close()

    asyncio.run(run())


def test_validator_rotates_oldest_checked_first(tmp_path):
    db = tmp_path / "rotate.db"
    state = tmp_path / "validation.json"
    _make_db(db, [
        ("groq", "sk-a", 3, "active"),
        ("groq", "sk-b", 2, "active"),
        ("groq", "sk-c", 1, "active"),
    ])
    checked = []

    async def fake_probe(client, key):
        checked.append(key)
        return ProbeResult(_VALID, 200)

    async def run():
        pool = _pool(db)
        await pool.start()
        validator = CredentialValidator(
            pool, state_path=state, batch_size=1, concurrency=1,
            probes={"groq": fake_probe})
        first = await validator.run_once()
        second = await validator.run_once()
        third = await validator.run_once()
        assert first["checked"] == second["checked"] == third["checked"] == 1
        assert set(checked) == {"sk-a", "sk-b", "sk-c"}
        await pool.close()

    asyncio.run(run())


def test_unsplash_probe_uses_photos_not_me():
    """Demo app keys 401 on /me but are fully usable on /photos.

    Probing /me quarantined 79 working Unsplash keys.
    """
    seen = {}

    def handler(request: httpx.Request) -> httpx.Response:
        seen["path"] = request.url.path
        seen["auth"] = request.headers.get("authorization", "")
        return httpx.Response(200, json=[{"id": "photo-1"}])

    async def run():
        async with httpx.AsyncClient(
                transport=httpx.MockTransport(handler)) as client:
            result = await probe_unsplash(client, "demo-key")
        assert result.valid is True
        assert seen["path"] == "/photos"
        assert seen["auth"] == "Client-ID demo-key"

    asyncio.run(run())


def test_classifier_reads_provider_reason_not_just_status_code():
    rate = _classify(httpx.Response(
        403, json={"errors": ["Rate Limit Exceeded"]}))
    assert rate.status == _TRANSIENT

    blocked = _classify(httpx.Response(403, json={"error": {
        "code": 403, "message": "Permission denied on the service.",
        "status": "PERMISSION_DENIED",
        "details": [{"reason": "ACCESS_DENIED"}]}}))
    assert blocked.status == _BLOCKED
    assert "permission denied" in blocked.detail.lower()
    assert "access_denied" in blocked.detail.lower()

    scoped = _classify(httpx.Response(401, json={"detail": {
        "message": "Missing permissions", "status": "missing_permissions"}}))
    assert scoped.status == _RESTRICTED

    revoked = _classify(httpx.Response(401, json={"detail": {
        "type": "authentication_error", "message": "Invalid API key",
        "status": "invalid_api_key"}}))
    assert revoked.status == _INVALID

    gemini_key = _classify(httpx.Response(400, json={"error": {
        "code": 400,
        "message": "API key not valid. Please pass a valid API key.",
        "status": "INVALID_ARGUMENT",
        "details": [{"reason": "API_KEY_INVALID"}]}}))
    assert gemini_key.status == _INVALID


def test_zero_balance_is_limited_not_valid():
    def client_for(payload):
        return httpx.AsyncClient(
            transport=httpx.MockTransport(
                lambda request: httpx.Response(200, json=payload)))

    async def run():
        async with client_for({"credits": 0}) as client:
            stability = await probe_stability(client, "sk-test")
        assert stability.status == _LIMITED
        async with client_for({"tier": "free", "character_count": 10000,
                               "character_limit": 10000}) as client:
            eleven = await probe_elevenlabs(client, "sk-test")
        assert eleven.status == _LIMITED
        async with client_for({"data": {
                "plan": "hobbyist",
                "credit_pack_info": {"available_credits": 0}}}) as client:
            piapi = await probe_piapi(client, "sk-test")
        assert piapi.status == _LIMITED
        async with client_for({"data": {
                "plan": "premium",
                "credit_pack_info": {"available_credits": 18900}}}) as client:
            funded = await probe_piapi(client, "sk-test")
        assert funded.valid is True
        assert funded.balance == "18900"

    asyncio.run(run())


def test_unusable_verdicts_are_quarantined_and_restored(tmp_path):
    db = tmp_path / "unusable.db"
    state = tmp_path / "validation.json"
    _make_db(db, [
        ("groq", "sk-blocked", 1, "active"),
        ("groq", "sk-zero", 1, "active"),
        ("groq", "sk-scoped", 1, "active"),
    ])

    async def fake_probe(client, key):
        if key == "sk-blocked":
            return ProbeResult(_BLOCKED, 403, "access denied: ACCESS_DENIED")
        if key == "sk-zero":
            return ProbeResult(_LIMITED, 200, "no available credits")
        return ProbeResult(_RESTRICTED, 401,
                           "scope limited: missing_permissions")

    async def run():
        pool = _pool(db)
        await pool.start()
        validator = CredentialValidator(
            pool, state_path=state, probes={"groq": fake_probe})
        out = await validator.run_once()
        assert out["checked"] == 3
        assert out["blocked"] == 1
        assert out["limited"] == 1
        assert out["restricted"] == 1
        assert pool.is_quarantined("groq", "sk-blocked")
        assert pool.is_quarantined("groq", "sk-zero")
        assert not pool.is_quarantined("groq", "sk-scoped")

        report = validator.report()
        assert report["totals"]["blocked"] == 1
        assert report["totals"]["limited"] == 1
        assert report["totals"]["restricted"] == 1
        reasons = report["providers"]["groq"]["failure_reasons"]
        assert any("access denied" in label for label in reasons)
        await pool.close()

        restarted = _pool(db)
        await restarted.start()
        validator2 = CredentialValidator(
            restarted, state_path=state, probes={"groq": fake_probe})
        assert validator2.restore() == 2
        assert restarted.is_quarantined("groq", "sk-blocked")
        assert restarted.is_quarantined("groq", "sk-zero")
        await restarted.close()

    asyncio.run(run())


def test_transient_keys_are_rechecked_sooner_than_healthy_ones(tmp_path):
    from datetime import datetime, timedelta, timezone
    from types import SimpleNamespace

    state = tmp_path / "recheck.json"
    checked = (datetime.now(timezone.utc) - timedelta(minutes=20))
    checked = checked.isoformat().replace("+00:00", "Z")
    state.write_text(json.dumps({
        "version": 1,
        "providers": {"groq": {"keys": {
            "fp-transient": {"status": "transient", "checked_at": checked},
            "fp-valid": {"status": "valid", "checked_at": checked},
        }}},
    }), encoding="utf-8")

    validator = CredentialValidator(None, state_path=state)
    assert validator._due(
        "groq", SimpleNamespace(fingerprint="fp-transient"), False) is True
    assert validator._due(
        "groq", SimpleNamespace(fingerprint="fp-valid"), False) is False