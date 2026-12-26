"""Process-wide credential pool helpers."""

from __future__ import annotations

import json
from typing import Any, Awaitable, Callable

from app.core.config import get_settings
from app.infrastructure.credentials.store import (
    Credential, CredentialPool, credential_tier_rank)
from app.infrastructure.credentials.validation import (
    CredentialValidator, validation_state_path)

_pool: CredentialPool | None = None
_validator: CredentialValidator | None = None


# ApiType codes from the scanner catalog DB (ApiTypeEnum.CatalogNvidia /
# CatalogNova). Merged under any CREDENTIALS_PROVIDER_MAP from .env so the
# two keys load without editing every deployment's env file.
_API_TYPE_DEFAULTS = {"777934": "nvidia", "962735": "nova"}


def _provider_map(raw: str) -> dict[str, str]:
    merged = dict(_API_TYPE_DEFAULTS)
    try:
        data = json.loads(raw or "{}")
        if isinstance(data, dict):
            merged.update({str(k): str(v) for k, v in data.items()})
    except (TypeError, ValueError):
        pass
    return merged


def get_credential_pool() -> CredentialPool:
    global _pool
    if _pool is None:
        s = get_settings()
        _pool = CredentialPool(
            database_url=s.CREDENTIALS_DATABASE_URL,
            table=s.CREDENTIALS_TABLE,
            schema=s.CREDENTIALS_SCHEMA,
            provider_column=s.CREDENTIALS_PROVIDER_COLUMN,
            key_column=s.CREDENTIALS_KEY_COLUMN,
            priority_column=s.CREDENTIALS_PRIORITY_COLUMN,
            priority_desc=s.CREDENTIALS_PRIORITY_DESC,
            status_column=s.CREDENTIALS_STATUS_COLUMN,
            active_statuses=s.CREDENTIALS_ACTIVE_STATUSES,
            inactive_statuses=s.CREDENTIALS_INACTIVE_STATUSES,
            cooldown_column=s.CREDENTIALS_COOLDOWN_COLUMN,
            expires_column=s.CREDENTIALS_EXPIRES_COLUMN,
            label_column=s.CREDENTIALS_LABEL_COLUMN,
            tier_column=s.CREDENTIALS_TIER_COLUMN,
            balance_column=s.CREDENTIALS_BALANCE_COLUMN,
            cache_seconds=s.CREDENTIALS_CACHE_SECONDS,
            cooldown_seconds=s.CREDENTIALS_COOLDOWN_SECONDS,
            refresh_on_exhaustion=s.CREDENTIALS_REFRESH_ON_EXHAUSTION,
            force_refresh_seconds=s.CREDENTIALS_FORCE_REFRESH_SECONDS,
            provider_map=_provider_map(s.CREDENTIALS_PROVIDER_MAP),
            provider_allowlist=s.CREDENTIALS_PROVIDER_ALLOWLIST,
        )
    return _pool


def get_validator() -> CredentialValidator:
    global _validator
    if _validator is None:
        s = get_settings()
        state_path = (s.CREDENTIALS_VALIDATION_STATE_PATH
                      or validation_state_path(s.LOCAL_STORAGE_DIR))
        _validator = CredentialValidator(
            get_credential_pool(),
            enabled=s.CREDENTIALS_VALIDATION_ENABLED,
            state_path=state_path,
            batch_size=s.CREDENTIALS_VALIDATION_BATCH_SIZE,
            concurrency=s.CREDENTIALS_VALIDATION_CONCURRENCY,
            timeout_seconds=s.CREDENTIALS_VALIDATION_TIMEOUT_SECONDS,
            recheck_hours=s.CREDENTIALS_VALIDATION_RECHECK_HOURS,
        )
    return _validator


def reset_credentials() -> None:
    global _pool, _validator
    _pool = None
    _validator = None


async def start_credentials() -> None:
    await get_credential_pool().start()
    get_validator().restore()


async def stop_credentials() -> None:
    if _pool is not None:
        await _pool.close()


def api_key(provider: str, fallback: str = "") -> str:
    return get_credential_pool().get_sync(provider, fallback)


async def with_credential(provider: str, fallback: str,
                          operation: Callable[[str], Awaitable[Any]]) -> Any:
    return await get_credential_pool().call(provider, fallback, operation)


async def with_credential_meta(
        provider: str, fallback: str,
        operation: Callable[[str, Credential], Awaitable[Any]]) -> Any:
    """Run an operation with the key *and* its tier/balance metadata."""
    return await get_credential_pool().call_meta(provider, fallback, operation)


def credentials_status() -> dict:
    return get_credential_pool().status()


def credentials_validation_status() -> dict:
    return get_validator().report()


async def validate_credentials(*, force: bool = False,
                              providers: list[str] | None = None) -> dict:
    return await get_validator().run_once(force=force, providers=providers)
