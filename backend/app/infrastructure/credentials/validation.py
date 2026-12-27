"""Provider-aware, read-only validation of pooled credentials.

The external credential database is owned by the scanner application. Hope
must never write validation state back to it. Instead this module keeps a
small JSON snapshot on the persistent media volume:

* one entry per (provider, key) fingerprint, never the raw key;
* ``valid`` / ``invalid`` / ``blocked`` / ``restricted`` / ``transient`` /
  ``limited`` / ``unknown`` state;
* the provider's own error reason, so a quarantine can be explained;
* last check time and failure count so batches rotate oldest-first;
* keys that cannot possibly work (auth rejection, permission/API block,
  zero credits) are quarantined in the in-process pool. Rate limits,
  timeouts and 5xx never quarantine, and missing *scope* never quarantines
  because such a key may still work on other endpoints.

Validation is deliberately conservative: only a definitive unusable verdict
quarantines a key. Rate limiting, a timeout, or a 5xx never does.
"""

from __future__ import annotations

import asyncio
import base64
import hashlib
import hmac
import json
import time
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Awaitable, Callable, TYPE_CHECKING

import anyio
import httpx

from app.infrastructure.credentials.store import (
    credential_fingerprint, mask_secret_text)

if TYPE_CHECKING:  # pragma: no cover - typing only
    from app.infrastructure.credentials.store import Credential, CredentialPool

_STATE_VERSION = 1
_VALID = "valid"
_INVALID = "invalid"
_BLOCKED = "blocked"
_RESTRICTED = "restricted"
_TRANSIENT = "transient"
_LIMITED = "limited"
_UNKNOWN = "unknown"
_STATUSES = (_VALID, _INVALID, _BLOCKED, _RESTRICTED, _TRANSIENT,
             _LIMITED, _UNKNOWN)

# Unusable verdicts are retried sooner than healthy keys: a disabled API or
# an empty balance can be fixed out-of-band, and a transient failure should
# never wait the full recheck window.
_RECHECK_OVERRIDES = {
    _TRANSIENT: 15 * 60,
    _BLOCKED: 60 * 60,
    _LIMITED: 60 * 60,
    _UNKNOWN: 60 * 60,
}

_AUTH_REASONS = (
    "invalid api key", "invalid_api_key", "incorrect api key",
    "api key not valid", "api_key_invalid", "access token is invalid",
    "invalid token", "unauthorized", "authentication_error",
    "authentication failed", "oauth error", "invalid authentication",
)
_SCOPE_REASONS = (
    "missing_permissions", "missing permissions", "insufficient_scope",
    "insufficient permissions",
)
_RATE_REASONS = ("rate limit", "rate_limit", "ratelimit", "too many requests")
_QUOTA_REASONS = (
    "quota", "insufficient credit", "insufficient_quota",
    "no available credits", "not enough credit", "credit balance",
)


def _utcnow() -> datetime:
    return datetime.now(timezone.utc)


def _iso(value: datetime | None = None) -> str:
    return (value or _utcnow()).isoformat().replace("+00:00", "Z")


def _json_payload(response: httpx.Response) -> Any:
    try:
        return response.json()
    except Exception:
        return None


def _short(value: Any, limit: int = 120) -> str:
    text = mask_secret_text(str(value or "")).replace("\n", " ").strip()
    return text[:limit]


def _find_value(payload: Any, names: tuple[str, ...], depth: int = 3) -> Any:
    """Case-insensitive shallow search for a key in a JSON payload."""
    if depth <= 0 or not isinstance(payload, (dict, list)):
        return None
    items = payload.items() if isinstance(payload, dict) else ()
    for key, value in items:
        if str(key).lower() in names:
            return value
    if isinstance(payload, list):
        for value in payload[:5]:
            found = _find_value(value, names, depth - 1)
            if found is not None:
                return found
        return None
    for value in payload.values():
        if isinstance(value, (dict, list)):
            found = _find_value(value, names, depth - 1)
            if found is not None:
                return found
    return None


def _metadata(payload: Any) -> tuple[str, str]:
    tier = _find_value(payload, (
        "tier", "plan", "subscription_tier", "account_tier", "plantype"))
    balance = _find_value(payload, (
        "credits", "credit_balance", "balance", "remaining_credits",
        "remainingcredits", "quota"))
    return (_short(tier, 60), _short(balance, 60))


@dataclass(frozen=True)
class ProbeResult:
    status: str
    code: int = 0
    detail: str = ""
    tier: str = ""
    balance: str = ""

    @property
    def valid(self) -> bool:
        return self.status == _VALID


def _error_text(payload: Any, depth: int = 4) -> str:
    """Flatten a provider error payload into one human-readable reason."""
    if isinstance(payload, str):
        return payload.strip()
    if depth <= 0:
        return ""
    if isinstance(payload, list):
        return " ".join(filter(None, (
            _error_text(item, depth - 1) for item in payload[:5])))
    if isinstance(payload, dict):
        ordered = ("message", "detail", "reason", "status", "name", "type",
                   "error", "errors", "details", "code")
        parts = [_error_text(payload[name], depth - 1)
                 for name in ordered if name in payload]
        text = " ".join(filter(None, parts))
        if text:
            return text
        return " ".join(filter(None, (
            _error_text(value, depth - 1)
            for value in list(payload.values())[:5])))
    return ""


def _has(text: str, hints: tuple[str, ...]) -> bool:
    return any(hint in text for hint in hints)


def _classify(response: httpx.Response,
              payload: Any = None) -> ProbeResult:
    """Map an HTTP response to a conservative, explainable status.

    The provider's own reason is stored in ``detail`` so the validation
    report shows *why* a key was rejected instead of a bare status code.
    """
    code = int(response.status_code)
    if payload is None:
        payload = _json_payload(response)
    if 200 <= code < 300:
        tier, balance = _metadata(payload)
        return ProbeResult(_VALID, code, "", tier, balance)

    reason = _short(_error_text(payload), 96)
    suffix = f": {reason}" if reason else ""
    lowered = reason.lower()

    if code in (400, 401, 403):
        # A 403 that is really throttling must never quarantine a good key.
        if code == 403 and _has(lowered, _RATE_REASONS):
            return ProbeResult(_TRANSIENT, code, f"rate limited{suffix}")
        if _has(lowered, _QUOTA_REASONS):
            return ProbeResult(_LIMITED, code, f"quota/plan{suffix}")
        # A scoped key can still serve Hope's actual calls (e.g. TTS), so a
        # missing permission is reported but not quarantined.
        if (code == 401 and _has(lowered, _SCOPE_REASONS)
                and not _has(lowered, _AUTH_REASONS)):
            return ProbeResult(_RESTRICTED, code, f"scope limited{suffix}")
        if _has(lowered, _AUTH_REASONS):
            return ProbeResult(_INVALID, code, f"auth rejected{suffix}")
        if code == 400:
            return ProbeResult(_UNKNOWN, code, f"bad request ({code}){suffix}")
        if code == 403:
            # Gemini answers "Permission denied on the service." for a key
            # whose project cannot use the API. The secret is real, but it
            # is unusable for us until the restriction is lifted.
            return ProbeResult(_BLOCKED, code, f"access denied{suffix}")
        return ProbeResult(_INVALID, code, f"auth rejected ({code}){suffix}")
    if code == 402:
        return ProbeResult(_LIMITED, code, f"payment/plan required{suffix}")
    if code == 429:
        return ProbeResult(_TRANSIENT, code, f"rate limited{suffix}")
    if 500 <= code < 600:
        return ProbeResult(_TRANSIENT, code, f"provider error ({code}){suffix}")
    return ProbeResult(_UNKNOWN, code, f"unexpected status ({code}){suffix}")


async def _get(client: httpx.AsyncClient, url: str, *,
               headers: dict[str, str] | None = None,
               params: dict[str, Any] | None = None) -> httpx.Response:
    return await client.get(url, headers=headers, params=params)


async def _post(client: httpx.AsyncClient, url: str, *,
                headers: dict[str, str] | None = None,
                json_body: Any = None) -> httpx.Response:
    return await client.post(url, headers=headers, json=json_body)


async def _simple_get(client: httpx.AsyncClient, url: str, key: str,
                      *, header: str = "Authorization",
                      prefix: str = "Bearer ",
                      params: dict[str, Any] | None = None,
                      use_param: str = "") -> ProbeResult:
    if use_param:
        params = dict(params or {})
        params[use_param] = key
        response = await _get(client, url, params=params)
    else:
        response = await _get(
            client, url, headers={header: f"{prefix}{key}"}, params=params)
    return _classify(response, _json_payload(response))


async def probe_gemini(client: httpx.AsyncClient, key: str) -> ProbeResult:
    return await _simple_get(
        client, "https://generativelanguage.googleapis.com/v1beta/models",
        key, use_param="key")


async def probe_groq(client: httpx.AsyncClient, key: str) -> ProbeResult:
    return await _simple_get(
        client, "https://api.groq.com/openai/v1/models", key)


async def probe_cerebras(client: httpx.AsyncClient, key: str) -> ProbeResult:
    return await _simple_get(
        client, "https://api.cerebras.ai/v1/models", key)


async def probe_cohere(client: httpx.AsyncClient, key: str) -> ProbeResult:
    response = await _post(
        client, "https://api.cohere.com/v1/check-api-key",
        headers={"Authorization": f"Bearer {key}"})
    payload = _json_payload(response)
    result = _classify(response, payload)
    # Cohere answers 200 {"valid": false} for a revoked key, so a 2xx alone
    # would mark every dead Cohere key as healthy.
    if (result.valid and isinstance(payload, dict)
            and payload.get("valid") is False):
        return ProbeResult(_INVALID, result.code,
                           "auth rejected: valid=false")
    return result


async def probe_stability(client: httpx.AsyncClient, key: str) -> ProbeResult:
    response = await _get(
        client, "https://api.stability.ai/v1/user/balance",
        headers={"Authorization": f"Bearer {key}"})
    payload = _json_payload(response)
    result = _classify(response, payload)
    if result.valid:
        credits = _find_value(payload, ("credits", "balance"))
        if credits is not None:
            try:
                if float(credits) <= 0:
                    return ProbeResult(
                        _LIMITED, result.code, "zero credits",
                        result.tier, _short(credits, 60))
            except (TypeError, ValueError):
                pass
            return ProbeResult(_VALID, result.code, "",
                               result.tier, _short(credits, 60))
    return result


async def probe_elevenlabs(client: httpx.AsyncClient,
                           key: str) -> ProbeResult:
    response = await _get(
        client, "https://api.elevenlabs.io/v1/user/subscription",
        headers={"xi-api-key": key})
    payload = _json_payload(response)
    result = _classify(response, payload)
    if not result.valid or not isinstance(payload, dict):
        return result
    tier = _short(payload.get("tier") or result.tier, 60)
    used = payload.get("character_count")
    limit = payload.get("character_limit")
    balance = result.balance
    try:
        remaining = int(limit) - int(used)
        balance = f"{max(0, remaining)} chars"
        if remaining <= 0:
            # The key is genuine but cannot synthesize a single character.
            return ProbeResult(_LIMITED, result.code,
                               "no characters remaining", tier, balance)
    except (TypeError, ValueError):
        pass
    return ProbeResult(_VALID, result.code, "", tier, balance)


async def probe_sarvam(client: httpx.AsyncClient, key: str) -> ProbeResult:
    response = await _post(
        client, "https://api.sarvam.ai/translate",
        headers={"api-subscription-key": key},
        json_body={"input": "Hi", "source_language_code": "en-IN",
                   "target_language_code": "hi-IN"})
    return _classify(response, _json_payload(response))


async def probe_voyage(client: httpx.AsyncClient, key: str) -> ProbeResult:
    response = await _post(
        client, "https://api.voyageai.com/v1/embeddings",
        headers={"Authorization": f"Bearer {key}"},
        json_body={"input": ["Hope credential health check"],
                   "model": "voyage-3-lite"})
    return _classify(response, _json_payload(response))


async def probe_upstage(client: httpx.AsyncClient, key: str) -> ProbeResult:
    return await _simple_get(
        client, "https://api.upstage.ai/v1/models", key)


async def probe_assemblyai(client: httpx.AsyncClient,
                           key: str) -> ProbeResult:
    response = await _get(
        client, "https://api.assemblyai.com/v2/transcript",
        headers={"authorization": key}, params={"limit": 1})
    return _classify(response, _json_payload(response))


async def probe_piapi(client: httpx.AsyncClient, key: str) -> ProbeResult:
    response = await _get(
        client, "https://api.piapi.ai/account/info",
        headers={"x-api-key": key})
    payload = _json_payload(response)
    result = _classify(response, payload)
    if not result.valid:
        return result
    # A 200 only proves the key exists. PiAPI hands out keys whose credits
    # are all expired; those fail every paid task, so report the real balance
    # and hide the key until it is topped up.
    info = _find_value(payload, ("credit_pack_info",))
    available = (_find_value(info, ("available_credits",))
                 if isinstance(info, dict) else None)
    if available is None:
        return result
    try:
        if float(available) <= 0:
            return ProbeResult(_LIMITED, result.code, "no available credits",
                               result.tier, _short(available, 60))
    except (TypeError, ValueError):
        pass
    return ProbeResult(_VALID, result.code, "", result.tier,
                       _short(available, 60))


async def probe_leonardo(client: httpx.AsyncClient, key: str) -> ProbeResult:
    response = await _get(
        client, "https://cloud.leonardo.ai/api/rest/v1/me",
        headers={"Authorization": f"Bearer {key}"})
    return _classify(response, _json_payload(response))


async def probe_replicate(client: httpx.AsyncClient, key: str) -> ProbeResult:
    return await _simple_get(
        client, "https://api.replicate.com/v1/account", key)


async def probe_unsplash(client: httpx.AsyncClient, key: str) -> ProbeResult:
    # /me only works for keys tied to a user account. Demo/app access keys
    # return 401 there while /photos succeeds, which used to quarantine 79
    # perfectly usable keys. /photos does a real authenticated read.
    response = await _get(
        client, "https://api.unsplash.com/photos?per_page=1",
        headers={"Authorization": f"Client-ID {key}"})
    return _classify(response, _json_payload(response))


async def probe_pexels(client: httpx.AsyncClient, key: str) -> ProbeResult:
    response = await _get(
        client, "https://api.pexels.com/v1/search",
        headers={"Authorization": key},
        params={"query": "nature", "per_page": 1})
    return _classify(response, _json_payload(response))


async def probe_tmdb(client: httpx.AsyncClient, key: str) -> ProbeResult:
    return await _simple_get(
        client, "https://api.themoviedb.org/3/configuration", key,
        use_param="api_key")


async def probe_weatherapi(client: httpx.AsyncClient,
                           key: str) -> ProbeResult:
    return await _simple_get(
        client, "https://api.weatherapi.com/v1/current.json", key,
        params={"q": "London"}, use_param="key")


async def probe_openrouter(client: httpx.AsyncClient,
                           key: str) -> ProbeResult:
    return await _simple_get(
        client, "https://openrouter.ai/api/v1/auth/key", key)


async def probe_nvidia(client: httpx.AsyncClient, key: str) -> ProbeResult:
    # NVIDIA's /v1/models listing is public, so an unauthenticated 200 proves
    # nothing. A cheap chat completion is the real auth + inference proof.
    response = await _post(
        client, "https://integrate.api.nvidia.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json_body={"model": "qwen/qwen4-35b-a3b",
                   "messages": [{"role": "user", "content": "Reply OK"}],
                   "max_tokens": 16, "temperature": 0})
    return _classify(response, _json_payload(response))


async def probe_nova(client: httpx.AsyncClient, key: str) -> ProbeResult:
    # Amazon Nova /v1/models is authenticated, but a chat completion proves
    # the key can actually generate text for scripts and agents.
    response = await _post(
        client, "https://api.nova.amazon.com/v1/chat/completions",
        headers={"Authorization": f"Bearer {key}"},
        json_body={"model": "nova-2-lite-v1",
                   "messages": [{"role": "user", "content": "Reply OK"}],
                   "max_tokens": 8, "temperature": 0})
    return _classify(response, _json_payload(response))


async def probe_deepgram(client: httpx.AsyncClient,
                         key: str) -> ProbeResult:
    return await _simple_get(
        client, "https://api.deepgram.com/v1/models", key,
        header="Authorization", prefix="Token ")


async def probe_mistral(client: httpx.AsyncClient, key: str) -> ProbeResult:
    return await _simple_get(
        client, "https://api.mistral.ai/v1/models", key)


def _kling_token(key: str) -> str:
    """Build the HS256 JWT Kling expects from an ``AK:SK`` pair."""
    access_key, separator, secret_key = str(key or "").partition(":")
    if not separator or not access_key or not secret_key:
        return ""
    now = int(time.time())
    header = {"alg": "HS256", "typ": "JWT"}
    payload = {"iss": access_key, "exp": now + 1800, "nbf": now - 5}

    def _b64(data: dict) -> str:
        raw = json.dumps(data, separators=(",", ":")).encode("utf-8")
        return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")

    signing_input = f"{_b64(header)}.{_b64(payload)}".encode("ascii")
    signature = hmac.new(secret_key.encode("utf-8"), signing_input,
                         hashlib.sha256).digest()
    return (signing_input.decode("ascii") + "."
            + base64.urlsafe_b64encode(signature).rstrip(b"=").decode("ascii"))


async def probe_kling(client: httpx.AsyncClient, key: str) -> ProbeResult:
    token = _kling_token(key)
    if not token:
        return ProbeResult(_INVALID, 0, "malformed AK:SK pair")
    # The costs endpoint was removed; the task list is authenticated, free,
    # and returns 200 for any valid AK:SK pair (even with a zero balance).
    response = await _get(
        client, "https://api.klingai.com/v1/videos/text2video",
        headers={"Authorization": f"Bearer {token}"},
        params={"pageNum": 1, "pageSize": 1})
    return _classify(response, _json_payload(response))


PROBES: dict[str, Callable[[httpx.AsyncClient, str],
                           Awaitable[ProbeResult]]] = {
    "gemini": probe_gemini,
    "groq": probe_groq,
    "cerebras": probe_cerebras,
    "cohere": probe_cohere,
    "stability": probe_stability,
    "elevenlabs": probe_elevenlabs,
    "sarvam": probe_sarvam,
    "voyage": probe_voyage,
    "upstage": probe_upstage,
    "assemblyai": probe_assemblyai,
    "piapi": probe_piapi,
    "leonardo": probe_leonardo,
    "replicate": probe_replicate,
    "unsplash": probe_unsplash,
    "pexels": probe_pexels,
    "tmdb": probe_tmdb,
    "weatherapi": probe_weatherapi,
    "openrouter": probe_openrouter,
    "nvidia": probe_nvidia,
    "nova": probe_nova,
    "kling": probe_kling,
    "deepgram": probe_deepgram,
    "mistral": probe_mistral,
}


def _empty_state() -> dict:
    return {"version": _STATE_VERSION, "updated_at": "", "providers": {}}


def load_state(path: Path) -> dict:
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return _empty_state()
    if not isinstance(data, dict):
        return _empty_state()
    providers = data.get("providers")
    if not isinstance(providers, dict):
        data["providers"] = {}
    data["version"] = _STATE_VERSION
    return data


def _write_state(path: Path, state: dict) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(json.dumps(state, indent=1, sort_keys=True),
                   encoding="utf-8")
    tmp.replace(path)


class CredentialValidator:
    """Rotating, bounded-concurrency validation batches."""

    def __init__(
        self,
        pool: "CredentialPool",
        *,
        enabled: bool = True,
        state_path: str | Path = "",
        batch_size: int = 40,
        concurrency: int = 6,
        timeout_seconds: int = 20,
        recheck_hours: int = 6,
        probes: dict[str, Callable[[httpx.AsyncClient, str],
                                   Awaitable[ProbeResult]]] | None = None,
    ) -> None:
        self._pool = pool
        self._enabled = bool(enabled)
        self._path = Path(state_path) if state_path else Path(
            "./data/media/.state/credential_validation.json")
        self._batch_size = max(1, int(batch_size or 40))
        self._concurrency = max(1, int(concurrency or 6))
        self._timeout = max(3, int(timeout_seconds or 20))
        self._recheck_seconds = max(60, int(recheck_hours or 6) * 3600)
        self._probes = dict(probes or PROBES)
        self._state = load_state(self._path)
        self._lock = asyncio.Lock()
        self._restored = False
        self._running = False
        self._last_run: dict[str, Any] = {}

    @property
    def enabled(self) -> bool:
        return self._enabled and self._pool.enabled

    def restore(self) -> int:
        """Apply persisted auth quarantines to the pool after a restart."""
        applied = 0
        for provider, bucket in (self._state.get("providers") or {}).items():
            for fingerprint, entry in (bucket.get("keys") or {}).items():
                if not isinstance(entry, dict):
                    continue
                if entry.get("status") in (_INVALID, _BLOCKED, _LIMITED):
                    self._pool.quarantine_many({
                        fingerprint: entry.get("detail") or "invalid"})
                    applied += 1
        self._restored = True
        return applied

    def _state_provider(self, provider: str) -> dict:
        providers = self._state.setdefault("providers", {})
        return providers.setdefault(provider, {"keys": {}})

    def _entry(self, provider: str, fingerprint: str) -> dict:
        keys = self._state_provider(provider).setdefault("keys", {})
        entry = keys.get(fingerprint)
        return entry if isinstance(entry, dict) else {}

    @staticmethod
    def _checked_epoch(entry: dict) -> float:
        raw = str(entry.get("checked_at") or "")
        if not raw:
            return 0.0
        try:
            return datetime.fromisoformat(
                raw.replace("Z", "+00:00")).timestamp()
        except ValueError:
            return 0.0

    def _due(self, provider: str, cred: "Credential",
             force: bool) -> bool:
        if force:
            return True
        entry = self._entry(provider, cred.fingerprint)
        if not entry:
            return True
        elapsed = _utcnow().timestamp() - self._checked_epoch(entry)
        interval = _RECHECK_OVERRIDES.get(
            str(entry.get("status") or ""), self._recheck_seconds)
        return elapsed >= interval

    async def _check_one(
            self, client: httpx.AsyncClient, provider: str,
            cred: "Credential",
            semaphore: asyncio.Semaphore) -> tuple[str, str, ProbeResult]:
        probe = self._probes.get(provider)
        if probe is None:
            return provider, cred.fingerprint, ProbeResult(
                _UNKNOWN, 0, "no probe configured")
        async with semaphore:
            try:
                result = await asyncio.wait_for(
                    probe(client, cred.key), timeout=self._timeout)
            except asyncio.TimeoutError:
                result = ProbeResult(_TRANSIENT, 0, "timeout")
            except httpx.HTTPError as exc:
                result = ProbeResult(_TRANSIENT, 0, type(exc).__name__)
            except Exception as exc:  # never let one key stop the batch
                result = ProbeResult(_TRANSIENT, 0, type(exc).__name__)
        return provider, cred.fingerprint, result

    def _save(self) -> None:
        self._state["version"] = _STATE_VERSION
        self._state["updated_at"] = _iso()
        _write_state(self._path, self._state)

    def _fair_batch(self, candidates: list[tuple[str, "Credential", dict]]
                    ) -> list[tuple[str, "Credential", dict]]:
        """Take the oldest keys round-robin across providers.

        ElevenLabs alone has 267 keys. Without this, the alphabetical
        oldest-first batch is 200 ElevenLabs keys in a row: one provider's
        rate limit gets hammered while every smaller provider stays stale.
        """
        if len(candidates) <= self._batch_size:
            return list(candidates)
        buckets: dict[str, list[tuple[str, "Credential", dict]]] = {}
        for item in candidates:
            buckets.setdefault(item[0], []).append(item)
        ordered = sorted(buckets)
        batch: list[tuple[str, "Credential", dict]] = []
        while len(batch) < self._batch_size:
            progressed = False
            for provider in ordered:
                bucket = buckets[provider]
                if bucket and len(batch) < self._batch_size:
                    batch.append(bucket.pop(0))
                    progressed = True
            if not progressed:
                break
        return batch

    async def run_once(self, *, force: bool = False,
                       providers: list[str] | None = None) -> dict:
        if not self.enabled:
            return {"enabled": False, "checked": 0,
                    "reason": "validation disabled or pool disabled"}
        if self._running:
            return {"enabled": True, "checked": 0,
                    "reason": "validation already running"}
        async with self._lock:
            self._running = True
            try:
                if not self._restored:
                    self.restore()
                await self._pool.refresh()
                wanted = {p for p in (providers or []) if p}
                candidates: list[tuple[str, "Credential", dict]] = []
                for provider, creds in self._pool.snapshot().items():
                    if provider not in self._probes:
                        continue
                    if wanted and provider not in wanted:
                        continue
                    for cred in creds:
                        if self._due(provider, cred, force):
                            candidates.append(
                                (provider, cred,
                                 self._entry(provider, cred.fingerprint)))
                candidates.sort(key=lambda item: (
                    self._checked_epoch(item[2]), item[0], item[1].fingerprint))
                batch = self._fair_batch(candidates)
                if not batch:
                    summary = {"enabled": True, "checked": 0,
                               "due": 0, "valid": 0, "invalid": 0,
                               "transient": 0, "limited": 0, "unknown": 0}
                    self._last_run = {**summary, "finished_at": _iso()}
                    return summary

                semaphore = asyncio.Semaphore(self._concurrency)
                counts = {status: 0 for status in _STATUSES}
                async with httpx.AsyncClient(
                        timeout=httpx.Timeout(self._timeout),
                        follow_redirects=True) as client:
                    outcomes = await asyncio.gather(*[
                        self._check_one(client, provider, cred, semaphore)
                        for provider, cred, _ in batch])
                now = _iso()
                for provider, fingerprint, result in outcomes:
                    bucket = self._state_provider(provider)
                    keys = bucket.setdefault("keys", {})
                    previous = keys.get(fingerprint)
                    previous = previous if isinstance(previous, dict) else {}
                    failures = 0 if result.valid else int(
                        previous.get("failures") or 0) + 1
                    keys[fingerprint] = {
                        "status": result.status,
                        "code": result.code,
                        "checked_at": now,
                        "failures": failures,
                        "detail": _short(result.detail),
                        "tier": _short(result.tier or previous.get("tier")),
                        "balance": _short(
                            result.balance or previous.get("balance")),
                    }
                    bucket["last_checked_at"] = now
                    counts[result.status] = counts.get(result.status, 0) + 1
                    cred = next(c for p, c, _ in batch
                                if p == provider
                                and c.fingerprint == fingerprint)
                    if result.status in (_INVALID, _BLOCKED, _LIMITED):
                        self._pool.quarantine(
                            provider, cred.key, result.detail or "invalid")
                    elif result.valid or result.status == _RESTRICTED:
                        self._pool.release_quarantine(provider, cred.key)
                self._prune()
                await anyio.to_thread.run_sync(self._save)
                summary = {
                    "enabled": True,
                    "checked": len(outcomes),
                    "due": len(candidates),
                    "valid": counts.get(_VALID, 0),
                    "invalid": counts.get(_INVALID, 0),
                    "blocked": counts.get(_BLOCKED, 0),
                    "restricted": counts.get(_RESTRICTED, 0),
                    "transient": counts.get(_TRANSIENT, 0),
                    "limited": counts.get(_LIMITED, 0),
                    "unknown": counts.get(_UNKNOWN, 0),
                    "finished_at": now,
                }
                self._last_run = summary
                return summary
            finally:
                self._running = False

    def _prune(self, keep_per_provider: int = 5000) -> None:
        """Bound the state file if the external pool grows unbounded."""
        for bucket in (self._state.get("providers") or {}).values():
            keys = bucket.get("keys") if isinstance(bucket, dict) else None
            if not isinstance(keys, dict) or len(keys) <= keep_per_provider:
                continue
            ordered = sorted(
                keys.items(),
                key=lambda item: self._checked_epoch(
                    item[1] if isinstance(item[1], dict) else {}),
                reverse=True)
            bucket["keys"] = dict(ordered[:keep_per_provider])

    def report(self) -> dict:
        pool_status = self._pool.status()
        providers: dict[str, dict] = {}
        totals = {status: 0 for status in _STATUSES}
        totals.update({"known": 0, "usable": 0, "unchecked": 0,
                       "quarantined": 0, "paid": 0, "paid_verified": 0})
        for provider, creds in self._pool.snapshot().items():
            entries = (self._state.get("providers", {})
                       .get(provider, {}).get("keys", {}))
            local = {status: 0 for status in _STATUSES}
            unchecked = 0
            newest = ""
            reasons: dict[str, int] = {}
            for cred in creds:
                entry = entries.get(cred.fingerprint)
                if not isinstance(entry, dict) or not entry:
                    unchecked += 1
                    continue
                status = str(entry.get("status") or _UNKNOWN)
                if status not in local:
                    status = _UNKNOWN
                local[status] += 1
                newest = max(newest, str(entry.get("checked_at") or ""))
                if status != _VALID:
                    # Aggregate the provider's own words, never key material,
                    # so /ops/status explains every unusable verdict.
                    label = _short(
                        f"{entry.get('code') or ''} "
                        f"{entry.get('detail') or ''}".strip(), 80)
                    if label:
                        reasons[label] = reasons.get(label, 0) + 1
            usable = int(pool_status["providers"].get(provider, 0))
            quarantined = int(
                pool_status.get("quarantined", {}).get(provider, 0))
            paid = int(pool_status.get("paid_keys", {}).get(provider, 0))
            paid_verified = 0
            for cred in creds:
                entry = entries.get(cred.fingerprint)
                if (cred.tier_rank >= 2 and isinstance(entry, dict)
                        and entry.get("status") == _VALID):
                    paid_verified += 1
            item = {
                "known": len(creds),
                "usable": usable,
                "unchecked": unchecked,
                "quarantined": quarantined,
                "paid": paid,
                "paid_verified": paid_verified,
                "last_checked_at": newest,
                "failure_reasons": dict(sorted(
                    reasons.items(), key=lambda kv: (-kv[1], kv[0]))[:5]),
                **local,
            }
            providers[provider] = item
            totals["known"] += item["known"]
            totals["usable"] += usable
            totals["unchecked"] += unchecked
            totals["quarantined"] += quarantined
            totals["paid"] += paid
            totals["paid_verified"] += paid_verified
            for status in _STATUSES:
                totals[status] += local[status]
        return {
            "enabled": bool(self._enabled),
            "active": self.enabled,
            "running": self._running,
            "state_path": str(self._path),
            "updated_at": self._state.get("updated_at", ""),
            "last_run": dict(self._last_run),
            "providers": dict(sorted(providers.items())),
            "totals": totals,
            "allowlist": pool_status.get("allowlist", []),
            "pool": {
                "loaded": pool_status.get("loaded", False),
                "table": pool_status.get("table", ""),
                "last_error": pool_status.get("last_error", ""),
                "cached_total": sum(
                    int(v) for v in pool_status.get("cached", {}).values()),
            },
        }


def validation_state_path(default_dir: str) -> Path:
    return Path(default_dir) / ".state" / "credential_validation.json"
