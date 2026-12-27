"""Read-only external API credential pool.

The credentials database is separate from the application database. It is
queried through a short-lived cache, and health/cooldown state is kept in
process memory so the external database can stay read-only.

No key value is ever logged or returned by ``status()``.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import re
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Any, Awaitable, Callable
from urllib.parse import parse_qsl, urlencode, urlsplit, urlunsplit

from sqlalchemy import (Integer, MetaData, Numeric, String, Table, cast, func,
                        inspect, or_, select)
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine

_ACTIVE = {"active", "valid", "ok", "ready", "enabled", "true", "1",
           "verified", "available", "healthy", "live"}
_INACTIVE = {"invalid", "revoked", "expired", "disabled", "false", "0",
             "dead", "blocked", "banned", "unhealthy", "error", "failed"}

_PROVIDER_ALIASES = {
    "nvidia": {"nvidia", "nim", "nvidiaintegrate", "catalognvidia"},
    "nova": {"nova", "novaai", "amazonnova", "catalognova"},
    "groq": {"groq", "groqai", "groqcloud"},
    "gemini": {"gemini", "googleai", "google"},
    "cohere": {"cohere"},
    "cerebras": {"cerebras"},
    "openai": {"openai"},
    "anthropic": {"anthropic", "claude"},
    "stability": {"stability", "stabilityai", "stableaudio",
                  "stablediffusion"},
    "elevenlabs": {"elevenlabs", "eleven"},
    "sarvam": {"sarvam", "sarvamai"},
    "tmdb": {"tmdb", "themoviedb"},
    "pexels": {"pexels"},
    "unsplash": {"unsplash"},
    "leonardo": {"leonardo", "leonardoai"},
    "piapi": {"piapi", "pi"},
    "replicate": {"replicate"},
    "assemblyai": {"assemblyai"},
    "voyage": {"voyage", "voyageai"},
    "upstage": {"upstage"},
    "weatherapi": {"weatherapi", "openweather", "weather"},
    "github": {"github"},
    "facebook": {"facebook", "meta"},
    "instagram": {"instagram", "ig"},
    "youtube": {"youtube", "googleyoutube"},
    "tiktok": {"tiktok"},
}

_PROVIDER_COLS = ("provider", "provider_name", "provider_kind",
                  "providerinstance", "api_type", "apitype", "service",
                  "service_name", "source", "name", "type")
_KEY_COLS = ("api_key", "apikey", "key", "token", "secret", "value",
             "credential", "credential_value", "access_token")
_PRIORITY_COLS = ("priority", "weight", "rank", "score", "order")
_STATUS_COLS = ("status", "is_valid", "isvalid", "valid", "enabled",
                "is_active", "active", "state")
_COOLDOWN_COLS = ("cooldown_until_utc", "cooldownuntilutc", "cooldown_until",
                  "cooldownuntil", "cooldown")
_EXPIRES_COLS = ("expires_at", "expiresat", "expiry", "expiration",
                 "expires_on", "valid_until")
_LABEL_COLS = ("label", "name", "title", "display_name")
_TIER_COLS = ("accounttier", "account_tier", "tier", "plan", "subscription",
              "plantype", "plan_type")
_BALANCE_COLS = ("balance", "credits", "remaining", "remainingcredits",
                 "creditbalance", "quota")
_ID_COLS = ("id", "apikeyid", "api_key_id", "stableid", "rowid", "uuid", "pk")
_UPDATED_COLS = ("lastcheckedutc", "lastchecked", "last_checked_utc",
                 "lastupdatedutc", "lastupdated", "updatedutc", "updated_at",
                 "updatedat", "lastseenutc", "lastseen")
_GENERIC_COLS = {"name", "type", "state", "value", "key", "token", "secret"}


class NoCredentialsError(RuntimeError):
    """Raised when no usable credential is available for a provider."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def credential_fingerprint(provider: str, key: str) -> str:
    """Stable, non-reversible id for a (provider, key) pair.

    Validation state is persisted by this value only, so the scanner's raw
    key never needs to be written to disk a second time.
    """
    raw = f"{str(provider or '').strip().lower()}\0{str(key or '')}"
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()[:24]


def _to_utc(value: Any) -> datetime | None:
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        return value.replace(tzinfo=timezone.utc) if value.tzinfo is None else value
    if isinstance(value, (int, float)):
        try:
            return datetime.fromtimestamp(float(value), tz=timezone.utc)
        except (ValueError, OSError):
            return None
    if isinstance(value, str):
        raw = value.strip().replace("Z", "+00:00")
        try:
            dt = datetime.fromisoformat(raw)
        except ValueError:
            try:
                return datetime.fromtimestamp(float(raw), tz=timezone.utc)
            except (ValueError, OSError):
                return None
        return dt.replace(tzinfo=timezone.utc) if dt.tzinfo is None else dt
    return None


def _normalize_provider(value: Any) -> str:
    text = str(value or "").strip().lower()
    text = re.sub(r"[^a-z0-9]+", "", text)
    for suffix in ("apikey", "api", "token", "secret", "key"):
        if text.endswith(suffix) and len(text) > len(suffix):
            text = text[: -len(suffix)]
    return text


def _canonical_provider(value: Any, provider_map: dict[str, str]) -> str:
    raw = str(value or "").strip()
    mapped = provider_map.get(raw) or provider_map.get(raw.lower())
    key = _normalize_provider(mapped if mapped is not None else raw)
    for canonical, aliases in _PROVIDER_ALIASES.items():
        if key in aliases:
            return canonical
    return key


def _status_set(raw: str) -> set[str]:
    return {v.strip().lower() for v in str(raw or "").split(",") if v.strip()}


_SECRET_RE = re.compile(r"(?i)\b(sk-[a-z0-9]{2})[a-z0-9._-]{4,}")


def mask_secret_text(text: str) -> str:
    """Mask key fragments that provider metadata sometimes embeds.

    OpenRouter's AccountTier label can literally read
    ``paid tier (label: sk-or-v1-708...abd)``; that tier string is exposed on
    the public /healthz endpoint, so it must never carry key material.
    """
    return _SECRET_RE.sub(r"\1***", str(text or ""))


def credential_tier_rank(tier: str) -> int:
    """Rank a provider plan tag.

    5 = enterprise/scale, 4 = creator/pro, 3 = starter, 2 = paid/payg,
    1 = free/trial, 0 = unknown. Sorting by this makes paid keys first so a
    free-tier voice restriction never blocks a paid key's better voice.
    """
    text = str(tier or "").strip().lower()
    if any(word in text for word in (
            "growing", "business", "enterprise", "scale", "unlimited",
            "team", "organization")):
        return 5
    if any(word in text for word in ("creator", "professional")):
        return 4
    # ``\bpro\b`` avoids matching "production" (which is a plan *name* on
    # Unsplash, not a paid tier), "product", etc.
    if re.search(r"\bpro\b", text):
        return 4
    if "starter" in text:
        return 3
    if any(word in text for word in (
            "payg", "pay-as", "pay as", "paid", "premium", "standard",
            "developer", "growth")):
        return 2
    if any(word in text for word in ("free", "trial", "basic", "hobby")):
        return 1
    return 0


def balance_value(text: str) -> int:
    """Extract the first integer from a provider balance string.

    Examples: ``9,999 chars`` -> 9999, ``$12.50`` -> 12, ``0`` -> 0.
    Returns -1 when the balance is blank/unparseable (treated as unknown, not
    exhausted, so the key is still usable).
    """
    match = re.search(r"(\d[\d,]*)", str(text or ""))
    if not match:
        return -1
    try:
        return int(match.group(1).replace(",", ""))
    except (TypeError, ValueError):
        return -1


def _balance_order(text: str) -> tuple[int, int]:
    """Positive balances first, unknown next, explicit zero last."""
    value = balance_value(text)
    if value > 0:
        return (0, -value)
    if value < 0:
        return (1, 0)
    return (2, 0)


def _is_active(value: Any, active: set[str] | None = None,
               inactive: set[str] | None = None) -> bool:
    if value is None:
        return True
    if active or inactive:
        text = str(value).strip().lower()
        if text in (active or set()):
            return True
        if text in (inactive or set()):
            return False
        return False
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return value != 0
    text = str(value).strip().lower()
    if text in _INACTIVE:
        return False
    return True


def _normalize_url(url: str) -> str:
    url = (url or "").strip()
    if not url:
        return ""
    if url.startswith("postgres://"):
        url = "postgresql+asyncpg://" + url[len("postgres://"):]
    elif url.startswith("postgresql://"):
        url = "postgresql+asyncpg://" + url[len("postgresql://"):]
    elif url.startswith("mysql://"):
        url = "mysql+aiomysql://" + url[len("mysql://"):]
    parts = urlsplit(url)
    if parts.query:
        pairs = []
        for key, value in parse_qsl(parts.query, keep_blank_values=True):
            if key == "sslmode":
                key = "ssl"
            if key in ("channel_binding",):
                continue
            pairs.append((key, value))
        url = urlunsplit((parts.scheme, parts.netloc, parts.path,
                          urlencode(pairs), parts.fragment))
    return url


@dataclass
class Credential:
    id: str
    provider: str
    key: str = field(repr=False)
    priority: int = 0
    status: str = "active"
    label: str = ""
    expires_at: datetime | None = None
    tier: str = ""
    balance: str = ""

    @property
    def tier_rank(self) -> int:
        return credential_tier_rank(self.tier)

    @property
    def fingerprint(self) -> str:
        return credential_fingerprint(self.provider, self.key)


class CredentialPool:
    def __init__(self, *, database_url: str = "", table: str = "",
                 schema: str = "", provider_column: str = "",
                 key_column: str = "", priority_column: str = "",
                 priority_desc: bool = True, status_column: str = "",
                 active_statuses: str = "", inactive_statuses: str = "",
                 cooldown_column: str = "", expires_column: str = "",
                 label_column: str = "", tier_column: str = "",
                 balance_column: str = "", cache_seconds: int = 60,
                 cooldown_seconds: int = 300,
                 refresh_on_exhaustion: bool = True,
                 force_refresh_seconds: int = 600,
                 provider_map: dict[str, str] | None = None,
                 provider_allowlist: str = "") -> None:
        self._database_url = _normalize_url(database_url)
        self._table = table.strip()
        self._schema = schema.strip()
        self._provider_column = provider_column.strip()
        self._key_column = key_column.strip()
        self._priority_column = priority_column.strip()
        self._priority_desc = bool(priority_desc)
        self._status_column = status_column.strip()
        self._active_statuses = _status_set(active_statuses)
        self._inactive_statuses = _status_set(inactive_statuses)
        self._cooldown_column = cooldown_column.strip()
        self._expires_column = expires_column.strip()
        self._label_column = label_column.strip()
        self._tier_column = tier_column.strip()
        self._balance_column = balance_column.strip()
        self._cache_seconds = max(0, int(cache_seconds or 0))
        self._cooldown_seconds = max(1, int(cooldown_seconds or 300))
        self._refresh_on_exhaustion = bool(refresh_on_exhaustion)
        self._force_refresh_seconds = max(
            0, int(force_refresh_seconds or 0))
        self._last_forced_refresh = float("-inf")
        self._provider_map = {
            str(k): str(v) for k, v in (provider_map or {}).items()}
        self._provider_allowlist = {
            _canonical_provider(v, self._provider_map)
            for v in re.split(r"[,\s]+", str(provider_allowlist or ""))
            if v.strip()
        }
        self._provider_allowlist.discard("")
        self._engine: AsyncEngine | None = None
        self._cache: dict[str, list[Credential]] = {}
        self._cooldowns: dict[tuple[str, str], datetime] = {}
        # Invalid keys (401/403) quarantined by the local validator. Kept by
        # fingerprint, not by raw key, so status() and logs stay secret-free.
        self._quarantined: dict[str, str] = {}
        self._loaded_at: datetime | None = None
        self._last_refresh_attempt: datetime | None = None
        self._fingerprint: tuple | None = None
        self._last_error = ""
        self._table_used = ""
        self._columns_used: dict[str, str] = {}
        self._reflected_table = None
        self._reflected_key: tuple[str, str | None] | None = None
        self._lock = asyncio.Lock()

    @property
    def enabled(self) -> bool:
        return bool(self._database_url)

    async def start(self) -> None:
        if not self.enabled:
            return
        await self.refresh(force=True)

    async def close(self) -> None:
        if self._engine is not None:
            await self._engine.dispose()
            self._engine = None

    async def refresh(self, force: bool = False, *,
                      bypass_cache: bool = False) -> None:
        """Refresh credentials from the read-only external database.

        ``bypass_cache`` checks the database immediately but retains cheap
        fingerprint change detection. ``force`` additionally forces a full
        row reload. Generation should use ``bypass_cache``; administrative
        recovery and startup may use ``force``.
        """
        if not self.enabled:
            return
        now = _utcnow()
        if (not force and not bypass_cache
                and self._last_refresh_attempt is not None
                and (now - self._last_refresh_attempt).total_seconds()
                < self._cache_seconds):
            return
        async with self._lock:
            now = _utcnow()
            if (not force and not bypass_cache
                    and self._last_refresh_attempt is not None
                    and (now - self._last_refresh_attempt).total_seconds()
                    < self._cache_seconds):
                return
            self._last_refresh_attempt = now
            try:
                if self._engine is None:
                    self._engine = create_async_engine(
                        self._database_url, pool_pre_ping=True,
                        pool_recycle=300)
                async with self._engine.connect() as conn:
                    fingerprint = await conn.run_sync(
                        self._fingerprint_sync)
                    # Cheap change detection: when the active set is
                    # unchanged, skip the full row pull. Polling a remote,
                    # high-latency credential DB is then nearly free.
                    if (not force and self._fingerprint is not None
                            and fingerprint == self._fingerprint):
                        self._loaded_at = now
                        self._last_error = ""
                        return
                    rows, table_used, cols = await conn.run_sync(
                        self._read_sync)
                cache: dict[str, list[Credential]] = {}
                for row in rows:
                    key = str(row.get("key") or "").strip()
                    if not key:
                        continue
                    if not _is_active(row.get("status"),
                                      self._active_statuses,
                                      self._inactive_statuses):
                        continue
                    expires = _to_utc(row.get("expires_at"))
                    if expires is not None and expires <= now:
                        continue
                    provider = _canonical_provider(
                        row.get("provider"), self._provider_map)
                    if not provider:
                        continue
                    if (self._provider_allowlist
                            and provider not in self._provider_allowlist):
                        continue
                    cooldown_until = _to_utc(row.get("cooldown_until"))
                    if cooldown_until is not None and cooldown_until > now:
                        self._cooldowns[(provider, key)] = cooldown_until
                    cred_id = hashlib.sha256(
                        key.encode("utf-8")).hexdigest()[:16]
                    try:
                        priority = int(row.get("priority") or 0)
                    except (TypeError, ValueError):
                        priority = 0
                    cache.setdefault(provider, []).append(Credential(
                        id=cred_id, provider=provider, key=key,
                        priority=priority,
                        status=str(row.get("status") or "active"),
                        label=str(row.get("label") or ""),
                        expires_at=expires,
                        tier=str(row.get("tier") or "").strip(),
                        balance=str(row.get("balance") or "").strip()))
                for values in cache.values():
                    # Best plan first, then the key with the most remaining
                    # credits, then the configured priority. This is what
                    # keeps free keys from blocking paid Creator/Pro voices.
                    values.sort(key=lambda c: (
                        -c.tier_rank,
                        *_balance_order(c.balance),
                        -c.priority if self._priority_desc else c.priority,
                        c.id))
                self._cache = cache
                self._fingerprint = fingerprint
                self._loaded_at = now
                self._last_error = ""
                self._table_used = table_used
                self._columns_used = cols
            except Exception as exc:
                # Do not store exception text: driver errors can contain the URL.
                self._last_error = type(exc).__name__

    def _table_for(self, conn):
        schema = self._schema or None
        table_name = self._table
        if not table_name:
            table_name = self._detect_table(inspect(conn), schema)
        if not table_name:
            raise RuntimeError("credentials table not found")
        reflected_key = (table_name, schema)
        if (self._reflected_table is not None
                and self._reflected_key == reflected_key):
            return self._reflected_table
        table = Table(table_name, MetaData(), autoload_with=conn,
                      schema=schema)
        self._reflected_table = table
        self._reflected_key = reflected_key
        return table

    @staticmethod
    def _pick(names: dict, configured: str, aliases: tuple[str, ...]):
        if configured:
            for name, col in names.items():
                if name == configured.lower():
                    return col
            return None
        for alias in aliases:
            if alias in names:
                return names[alias]
        meaningful = [a for a in aliases
                      if a not in _GENERIC_COLS and len(a) >= 4]
        for name, col in names.items():
            if any(alias in name for alias in meaningful):
                return col
        for alias in aliases:
            if alias in _GENERIC_COLS and alias in names:
                return names[alias]
        return None

    def _status_filter(self, status_col):
        if status_col is None:
            return None
        active, inactive = self._active_statuses, self._inactive_statuses
        if not active and not inactive:
            return None
        # Numeric columns: compare directly so the DB can use the status
        # index. Casting to text turns an index lookup into a full scan
        # (seconds on a million-row credential table).
        if isinstance(status_col.type, (Integer, Numeric)):
            try:
                if active:
                    values = [int(v) for v in active]
                    return or_(status_col.in_(values),
                               status_col.is_(None))
                values = [int(v) for v in inactive]
                return or_(status_col.notin_(values),
                           status_col.is_(None))
            except (TypeError, ValueError):
                pass
        status_text = func.lower(cast(status_col, String))
        if active:
            return or_(status_text.in_(sorted(active)),
                       status_col.is_(None))
        return or_(status_text.notin_(sorted(inactive)),
                   status_col.is_(None))

    def _fingerprint_sync(self, conn):
        """Return a tiny summary of the active credential set.

        One aggregate query. ``SUM(id)`` (when the id is numeric) changes
        whenever the active membership changes; ``MAX(updated)`` catches
        in-place updates. When this tuple is unchanged, ``refresh`` skips the
        full row pull.
        """
        table = self._table_for(conn)
        names = {c.name.lower(): c for c in table.columns}
        status_col = self._pick(names, self._status_column, _STATUS_COLS)
        id_col = self._pick(names, "", _ID_COLS)
        updated_col = self._pick(names, "", _UPDATED_COLS)
        exprs = [func.count()]
        if id_col is not None:
            exprs.append(func.max(id_col))
            if isinstance(id_col.type, (Integer, Numeric)):
                exprs.append(func.sum(id_col))
        if updated_col is not None:
            exprs.append(func.max(updated_col))
        stmt = select(*exprs).select_from(table)
        condition = self._status_filter(status_col)
        if condition is not None:
            stmt = stmt.where(condition)
        row = conn.execute(stmt).first()
        return tuple(row) if row is not None else None

    def _read_sync(self, conn):
        table = self._table_for(conn)
        names = {c.name.lower(): c for c in table.columns}
        provider_col = self._pick(names, self._provider_column, _PROVIDER_COLS)
        key_col = self._pick(names, self._key_column, _KEY_COLS)
        if provider_col is None or key_col is None:
            raise RuntimeError("credentials table columns not recognized")
        priority_col = self._pick(names, self._priority_column, _PRIORITY_COLS)
        status_col = self._pick(names, self._status_column, _STATUS_COLS)
        cooldown_col = self._pick(names, self._cooldown_column, _COOLDOWN_COLS)
        expires_col = self._pick(names, self._expires_column, _EXPIRES_COLS)
        label_col = self._pick(names, self._label_column, _LABEL_COLS)
        tier_col = self._pick(names, self._tier_column, _TIER_COLS)
        balance_col = self._pick(names, self._balance_column, _BALANCE_COLS)

        wanted = [provider_col, key_col]
        for col in (priority_col, status_col, cooldown_col, expires_col,
                    label_col, tier_col, balance_col):
            if col is not None and col not in wanted:
                wanted.append(col)

        stmt = select(*wanted)
        # Push the status filter into SQL. Credential tables can be large
        # (e.g. a scanner DB with >1M rows); fetching everything just to
        # discard inactive rows is slow enough to blow startup timeouts.
        condition = self._status_filter(status_col)
        if condition is not None:
            stmt = stmt.where(condition)
        result = conn.execute(stmt).all()
        rows = []
        for row in result:
            mapping = row._mapping
            rows.append({
                "provider": mapping[provider_col],
                "key": mapping[key_col],
                "priority": mapping[priority_col] if priority_col is not None else 0,
                "status": mapping[status_col] if status_col is not None else True,
                "cooldown_until": mapping[cooldown_col] if cooldown_col is not None else None,
                "expires_at": mapping[expires_col] if expires_col is not None else None,
                "label": mapping[label_col] if label_col is not None else "",
                "tier": mapping[tier_col] if tier_col is not None else "",
                "balance": mapping[balance_col] if balance_col is not None else "",
            })
        cols = {"provider": provider_col.name, "key": key_col.name}
        for name, col in (("priority", priority_col), ("status", status_col),
                          ("cooldown_until", cooldown_col),
                          ("expires_at", expires_col), ("label", label_col),
                          ("tier", tier_col), ("balance", balance_col)):
            if col is not None:
                cols[name] = col.name
        return rows, table.name, cols

    @staticmethod
    def _detect_table(inspector, schema: str | None) -> str:
        names = inspector.get_table_names(schema=schema)
        preferred = ("apikeys", "api_keys", "searchprovidertokens")
        for wanted in preferred:
            for name in names:
                if name.lower() != wanted:
                    continue
                cols = {c["name"].lower() for c in
                        inspector.get_columns(name, schema=schema)}
                if (any(any(a in c for a in _KEY_COLS) for c in cols)
                        and any(any(a in c for a in _PROVIDER_COLS)
                                for c in cols)):
                    return name
        candidates = []
        for name in names:
            lower = name.lower()
            if any(t in lower for t in ("credential", "api_key", "apikey",
                                        "api_keys", "token", "secret")):
                candidates.append(name)
        if len(candidates) == 1:
            return candidates[0]
        for name in candidates or names:
            cols = {c["name"].lower() for c in
                    inspector.get_columns(name, schema=schema)}
            has_key = any(any(a in c for a in _KEY_COLS) for c in cols)
            has_provider = any(any(a in c for a in _PROVIDER_COLS)
                               for c in cols)
            if has_key and has_provider:
                return name
        return candidates[0] if candidates else ""

    def _usable(self, provider: str, now: datetime) -> list[Credential]:
        canonical = _canonical_provider(provider, self._provider_map)
        out = []
        for cred in self._cache.get(canonical, []):
            if cred.fingerprint in self._quarantined:
                continue
            until = self._cooldowns.get((canonical, cred.key))
            if until is not None and until > now:
                continue
            if cred.expires_at is not None and cred.expires_at <= now:
                continue
            out.append(cred)
        return out

    def snapshot(self) -> dict[str, list[Credential]]:
        """All loaded credentials by provider, including cooling/quarantined.

        Validation needs to re-check quarantined keys periodically so a key
        that later regains access can be recovered.
        """
        return {provider: list(creds)
                for provider, creds in self._cache.items()}

    def cached_counts(self) -> dict[str, int]:
        return {provider: len(creds)
                for provider, creds in self._cache.items()}

    def quarantine(self, provider: str, key: str,
                   reason: str = "invalid") -> None:
        self._quarantined[credential_fingerprint(provider, key)] = str(
            reason or "invalid")[:120]

    def quarantine_many(self, entries: dict[str, str]) -> None:
        for fingerprint, reason in entries.items():
            self._quarantined[str(fingerprint)] = str(reason or "invalid")[:120]

    def release_quarantine(self, provider: str, key: str) -> None:
        self._quarantined.pop(credential_fingerprint(provider, key), None)

    def is_quarantined(self, provider: str, key: str) -> bool:
        return credential_fingerprint(provider, key) in self._quarantined

    def has(self, provider: str) -> bool:
        if not self._loaded_at:
            return False
        return bool(self._usable(provider, _utcnow()))

    def get_sync(self, provider: str, fallback: str = "") -> str:
        if not self._loaded_at:
            return fallback
        usable = self._usable(provider, _utcnow())
        return usable[0].key if usable else fallback

    async def key_for(self, provider: str, fallback: str = "") -> str:
        if not self.enabled:
            return fallback
        await self.refresh()
        return self.get_sync(provider, fallback)

    async def credentials_for(self, provider: str,
                              fallback: str = "") -> list[Credential]:
        """Usable credentials in best-first order (tier, balance, priority).

        A configured env key is appended as a last-resort credential so the
        existing fallback behavior is preserved.
        """
        canonical = _canonical_provider(provider, self._provider_map)
        if not self.enabled:
            if not fallback:
                return []
            return [Credential(
                id=hashlib.sha256(fallback.encode("utf-8")).hexdigest()[:16],
                provider=canonical, key=fallback, status="fallback")]
        await self.refresh()
        creds = list(self._usable(provider, _utcnow()))
        if fallback and all(c.key != fallback for c in creds):
            creds.append(Credential(
                id=hashlib.sha256(fallback.encode("utf-8")).hexdigest()[:16],
                provider=canonical, key=fallback, status="fallback"))
        return creds

    async def keys_for(self, provider: str, fallback: str = "") -> list[str]:
        return [c.key for c in await self.credentials_for(provider, fallback)]

    def mark_failure(self, provider: str, key: str,
                     retry_after: float | None = None) -> None:
        canonical = _canonical_provider(provider, self._provider_map)
        seconds = float(retry_after) if retry_after else self._cooldown_seconds
        seconds = max(1.0, min(86400.0, seconds))
        self._cooldowns[(canonical, key)] = _utcnow() + timedelta(
            seconds=seconds)

    def mark_success(self, provider: str, key: str) -> None:
        canonical = _canonical_provider(provider, self._provider_map)
        self._cooldowns.pop((canonical, key), None)

    @staticmethod
    def _retryable(exc: Exception) -> bool:
        status = getattr(exc, "status_code", None)
        if status is None:
            response = getattr(exc, "response", None)
            status = getattr(response, "status_code", None)
        if status in (401, 402, 403, 408, 409, 425, 429,
                      500, 502, 503, 504):
            return True
        text = str(exc).lower()
        return any(part in text for part in (
            "rate limit", "quota", "too many requests", "unauthorized",
            "invalid api key", "forbidden", "expired token",
            "insufficient credit", "balance not enough"))

    async def call(self, provider: str, fallback: str,
                   operation: Callable[[str], Awaitable[Any]],
                   *, refresh_on_exhaustion: bool | None = None) -> Any:
        async def _op(key: str, _cred: Credential) -> Any:
            return await operation(key)

        return await self.call_meta(
            provider, fallback, _op,
            refresh_on_exhaustion=refresh_on_exhaustion)

    async def call_meta(
            self, provider: str, fallback: str,
            operation: Callable[[str, Credential], Awaitable[Any]],
            *, refresh_on_exhaustion: bool | None = None) -> Any:
        """Like ``call`` but passes the Credential (tier/balance) to the op."""
        retry = (self._refresh_on_exhaustion
                 if refresh_on_exhaustion is None else refresh_on_exhaustion)
        try:
            return await self._call_credentials(provider, fallback, operation)
        except Exception as exc:
            if not retry or not self.enabled:
                raise
            # Only a retryable failure (or an empty pool) can be helped by
            # pulling fresh keys. Non-retryable errors pass straight through.
            if (not isinstance(exc, NoCredentialsError)
                    and not self._retryable(exc)):
                raise
            now = time.monotonic()
            if (self._force_refresh_seconds > 0
                    and now - self._last_forced_refresh
                    < self._force_refresh_seconds):
                raise
            self._last_forced_refresh = now
            await self.refresh(force=True)
            try:
                return await self._call_credentials(
                    provider, fallback, operation)
            except NoCredentialsError:
                raise exc

    async def _call_credentials(
            self, provider: str, fallback: str,
            operation: Callable[[str, Credential], Awaitable[Any]]) -> Any:
        creds = await self.credentials_for(provider, fallback)
        if not creds:
            raise NoCredentialsError(
                f"no credentials available for {provider}")
        last_exc: Exception | None = None
        for cred in creds:
            try:
                result = await operation(cred.key, cred)
                self.mark_success(provider, cred.key)
                return result
            except Exception as exc:
                if not self._retryable(exc):
                    raise
                self.mark_failure(provider, cred.key,
                                  getattr(exc, "retry_after", None))
                last_exc = exc
        if last_exc is not None:
            raise last_exc
        raise NoCredentialsError(f"no credentials available for {provider}")

    def status(self) -> dict:
        now = _utcnow()
        counts = {provider: sum(
            1 for c in creds
            if (c.fingerprint not in self._quarantined
                and (self._cooldowns.get((provider, c.key)) is None
                     or self._cooldowns[(provider, c.key)] <= now)
                and (c.expires_at is None or c.expires_at > now)))
            for provider, creds in self._cache.items()}
        quarantined = {provider: sum(
            1 for c in creds if c.fingerprint in self._quarantined)
            for provider, creds in self._cache.items()}
        tiers: dict[str, dict[str, int]] = {}
        paid_totals: dict[str, int] = {}
        for provider, creds in self._cache.items():
            bucket: dict[str, int] = {}
            paid = 0
            for cred in creds:
                label = mask_secret_text(cred.tier or "unknown").lower()
                bucket[label] = bucket.get(label, 0) + 1
                if cred.tier_rank >= 2:
                    paid += 1
            tiers[provider] = bucket
            paid_totals[provider] = paid
        return {
            "enabled": self.enabled,
            "loaded": bool(self._loaded_at),
            "last_refresh_attempt": (
                self._last_refresh_attempt.isoformat()
                if self._last_refresh_attempt else ""),
            "table": self._table_used,
            "columns": dict(self._columns_used),
            "providers": counts,
            "cached": self.cached_counts(),
            "quarantined": quarantined,
            "quarantined_total": len(self._quarantined),
            "allowlist": sorted(self._provider_allowlist),
            "tiers": tiers,
            "paid_keys": paid_totals,
            "cooldowns": sum(1 for until in self._cooldowns.values()
                             if until > now),
            "fingerprint": (None if self._fingerprint is None
                            else str(self._fingerprint)),
            "last_error": self._last_error,
        }
