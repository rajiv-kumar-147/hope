"""External credential pool: loading, priority, cooldown, fallback."""

import asyncio
import sqlite3
from datetime import datetime, timedelta, timezone
from types import SimpleNamespace

from app.infrastructure.credentials.store import CredentialPool


class AuthError(Exception):
    response = SimpleNamespace(status_code=401)


class CreditError(Exception):
    status_code = 402
    retry_after = 6 * 3600


def _make_db(path, rows):
    con = sqlite3.connect(path)
    con.execute(
        "CREATE TABLE api_credentials ("
        "provider TEXT, api_key TEXT, priority INTEGER, "
        "status TEXT, expires_at TEXT, label TEXT)")
    con.executemany(
        "INSERT INTO api_credentials "
        "(provider, api_key, priority, status, expires_at, label) "
        "VALUES (?, ?, ?, ?, ?, ?)", rows)
    con.commit()
    con.close()


def test_pool_priority_rotation_and_no_secret_in_status(tmp_path):
    db = tmp_path / "creds.db"
    _make_db(db, [
        ("groq", "sk-high", 10, "active", None, "one"),
        ("groq", "sk-low", 5, "active", None, "two"),
        ("groq", "sk-dead", 99, "disabled", None, "off"),
    ])

    async def run():
        pool = CredentialPool(
            database_url=f"sqlite+aiosqlite:///{db.as_posix()}",
            table="api_credentials", cache_seconds=0, cooldown_seconds=60)
        await pool.start()
        assert await pool.key_for("groq") == "sk-high"

        seen = []

        async def operation(key):
            seen.append(key)
            if key == "sk-high":
                raise AuthError("unauthorized")
            return f"ok:{key}"

        result = await pool.call("groq", "", operation)
        assert result == "ok:sk-low"
        assert seen == ["sk-high", "sk-low"]
        assert await pool.key_for("groq") == "sk-low"

        status = pool.status()
        assert status["providers"]["groq"] == 1
        assert status["cooldowns"] == 1
        assert "sk-high" not in str(status)
        assert "sk-low" not in str(status)
        await pool.close()

    asyncio.run(run())


def test_credit_error_cools_key_for_its_retry_after(tmp_path):
    db = tmp_path / "credits.db"
    _make_db(db, [
        ("groq", "sk-empty", 10, "active", None, "one"),
        ("groq", "sk-live", 5, "active", None, "two"),
    ])

    async def run():
        pool = CredentialPool(
            database_url=f"sqlite+aiosqlite:///{db.as_posix()}",
            table="api_credentials", cache_seconds=0, cooldown_seconds=60)
        await pool.start()
        seen = []

        async def operation(key):
            seen.append(key)
            if key == "sk-empty":
                raise CreditError("insufficient credit")
            return f"ok:{key}"

        result = await pool.call("groq", "", operation)
        assert result == "ok:sk-live"
        assert seen == ["sk-empty", "sk-live"]
        until = pool._cooldowns[("groq", "sk-empty")]
        remaining = (until - datetime.now(timezone.utc)).total_seconds()
        assert 5 * 3600 < remaining <= 6 * 3600
        await pool.close()

    asyncio.run(run())


def test_pool_auto_detects_table_and_provider_map(tmp_path):
    db = tmp_path / "creds2.db"
    con = sqlite3.connect(db)
    con.execute(
        "CREATE TABLE credential_store ("
        "service TEXT, token TEXT, priority INTEGER, is_valid INTEGER)")
    con.execute(
        "INSERT INTO credential_store VALUES ('100', 'sk-db', 7, 1)")
    con.commit()
    con.close()

    async def run():
        pool = CredentialPool(
            database_url=f"sqlite+aiosqlite:///{db.as_posix()}",
            provider_map={"100": "groq"}, cache_seconds=0)
        await pool.start()
        assert await pool.key_for("groq", "env-fallback") == "sk-db"
        assert pool.status()["table"] == "credential_store"
        await pool.close()

    asyncio.run(run())


def test_pool_disabled_uses_env_fallback():
    async def run():
        pool = CredentialPool()
        await pool.start()
        assert await pool.key_for("groq", "env-key") == "env-key"
        assert pool.status()["enabled"] is False
        await pool.close()

    asyncio.run(run())


def test_apihunter_api_keys_status_cooldown_and_autodetect(tmp_path):
    db = tmp_path / "apihunter.db"
    future = (datetime.now(timezone.utc) + timedelta(hours=1)).isoformat()
    con = sqlite3.connect(db)
    con.execute(
        'CREATE TABLE "APIKeys" ('
        '"Id" INTEGER PRIMARY KEY, "ApiKey" TEXT, "Status" INTEGER, '
        '"ApiType" INTEGER, "CooldownUntilUtc" TEXT)')
    con.executemany(
        'INSERT INTO "APIKeys" ("ApiKey", "Status", "ApiType", '
        '"CooldownUntilUtc") VALUES (?, ?, ?, ?)',
        [
            ("sk-valid-a", 1, 250, None),
            ("sk-valid-b", 1, 250, None),
            ("sk-invalid", 0, 250, None),
            ("sk-unverified", -99, 250, None),
            ("sk-no-credits", 7, 250, None),
            ("sk-cooling", 1, 250, future),
        ])
    con.commit()
    con.close()

    async def run():
        pool = CredentialPool(
            database_url=f"sqlite+aiosqlite:///{db.as_posix()}",
            key_column="ApiKey", provider_column="ApiType",
            status_column="Status", active_statuses="1",
            inactive_statuses="-99,0,6,7",
            cooldown_column="CooldownUntilUtc",
            provider_map={"250": "groq"}, cache_seconds=0)
        await pool.start()
        keys = await pool.keys_for("groq", "")
        assert set(keys) == {"sk-valid-a", "sk-valid-b"}
        assert pool.status()["table"] == "APIKeys"
        assert pool.status()["columns"]["status"] == "Status"
        assert pool.status()["providers"]["groq"] == 2
        assert "sk-valid-a" not in str(pool.status())
        await pool.close()

    asyncio.run(run())


def test_refresh_skips_pull_when_fingerprint_unchanged(tmp_path, monkeypatch):
    db = tmp_path / "fingerprint.db"
    _make_db(db, [("groq", "sk-a", 1, "active", None, "one")])

    async def run():
        pool = CredentialPool(
            database_url=f"sqlite+aiosqlite:///{db.as_posix()}",
            table="api_credentials", cache_seconds=0)
        await pool.start()

        calls = {"n": 0}
        original = pool._read_sync

        def counting(conn):
            calls["n"] += 1
            return original(conn)

        monkeypatch.setattr(pool, "_read_sync", counting)

        await pool.refresh()
        assert calls["n"] == 0

        con = sqlite3.connect(db)
        con.execute(
            "INSERT INTO api_credentials VALUES "
            "('groq', 'sk-b', 1, 'active', NULL, 'two')")
        con.commit()
        con.close()

        await pool.refresh()
        assert calls["n"] == 1
        assert set(await pool.keys_for("groq")) == {"sk-a", "sk-b"}
        await pool.close()

    asyncio.run(run())


def test_call_refreshes_pool_on_exhaustion(tmp_path):
    db = tmp_path / "exhaustion.db"
    _make_db(db, [("groq", "sk-dead", 10, "active", None, "one")])

    async def run():
        pool = CredentialPool(
            database_url=f"sqlite+aiosqlite:///{db.as_posix()}",
            table="api_credentials", cache_seconds=3600,
            cooldown_seconds=60)
        await pool.start()

        con = sqlite3.connect(db)
        con.execute(
            "INSERT INTO api_credentials VALUES "
            "('groq', 'sk-new', 5, 'active', NULL, 'two')")
        con.commit()
        con.close()

        seen = []

        async def operation(key):
            seen.append(key)
            if key == "sk-dead":
                raise AuthError("unauthorized")
            return f"ok:{key}"

        result = await pool.call("groq", "", operation)
        assert result == "ok:sk-new"
        assert seen == ["sk-dead", "sk-new"]
        await pool.close()

    asyncio.run(run())


def test_generation_refresh_bypasses_cache_and_finds_new_key(
        tmp_path, monkeypatch):
    """A reel-time check sees fresh keys without provider API probes."""
    db = tmp_path / "generation-refresh.db"
    _make_db(db, [("groq", "sk-old", 1, "active", None, "one")])

    async def run():
        pool = CredentialPool(
            database_url=f"sqlite+aiosqlite:///{db.as_posix()}",
            table="api_credentials", cache_seconds=3600)
        await pool.start()

        reads = {"n": 0}
        original = pool._read_sync

        def counting(conn):
            reads["n"] += 1
            return original(conn)

        monkeypatch.setattr(pool, "_read_sync", counting)

        # The immediate check bypasses the one-hour cache, but unchanged
        # membership only runs the cheap fingerprint query.
        await pool.refresh(bypass_cache=True)
        assert reads["n"] == 0

        con = sqlite3.connect(db)
        con.execute(
            "INSERT INTO api_credentials VALUES "
            "('groq', 'sk-premium', 99, 'active', NULL, 'premium')")
        con.commit()
        con.close()

        await pool.refresh(bypass_cache=True)
        assert reads["n"] == 1
        assert await pool.key_for("groq") == "sk-premium"
        assert set(await pool.keys_for("groq")) == {"sk-old", "sk-premium"}
        await pool.close()

    asyncio.run(run())
