"""Cache with graceful fallback.

Primary: Upstash Redis via REST (free 10k req/day) — used for trending cache
so YouTube/TMDB quotas are never exhausted.
Fallback: in-process memory dict with TTL — core flows keep working even if
Upstash is unconfigured or down.
"""

import json
import time
from urllib.parse import quote

import httpx


class Cache:
    def __init__(self, rest_url: str = "", rest_token: str = "") -> None:
        self._url = rest_url.rstrip("/")
        self._token = rest_token
        self._mem: dict[str, tuple[float, str]] = {}

    @property
    def backend(self) -> str:
        return "upstash" if (self._url and self._token) else "memory"

    # -- memory fallback --
    def _mem_get(self, key: str) -> str | None:
        hit = self._mem.get(key)
        if not hit:
            return None
        expires, value = hit
        if expires < time.time():
            self._mem.pop(key, None)
            return None
        return value

    def _mem_set(self, key: str, value: str, ex: int) -> None:
        self._mem[key] = (time.time() + ex, value)

    # -- public API --
    async def get(self, key: str) -> str | None:
        if self.backend == "memory":
            return self._mem_get(key)
        try:
            async with httpx.AsyncClient(timeout=8) as c:
                r = await c.get(
                    f"{self._url}/get/{quote(key, safe='')}",
                    headers={"Authorization": f"Bearer {self._token}"},
                )
                r.raise_for_status()
                result = r.json().get("result")
                if result is None:
                    return None
                # Keep memory in sync so a later Upstash outage still serves.
                self._mem_set(key, result, 300)
                return result
        except Exception:
            return self._mem_get(key)

    async def set(self, key: str, value: str, ex: int = 1800) -> None:
        self._mem_set(key, value, ex)
        if self.backend == "memory":
            return
        try:
            async with httpx.AsyncClient(timeout=8) as c:
                await c.get(
                    f"{self._url}/set/{quote(key, safe='')}/{quote(value, safe='')}?EX={ex}",
                    headers={"Authorization": f"Bearer {self._token}"},
                )
        except Exception:
            pass  # memory copy already stored; stay flawless

    async def get_json(self, key: str):
        raw = await self.get(key)
        return json.loads(raw) if raw else None

    async def set_json(self, key: str, obj, ex: int = 1800) -> None:
        await self.set(key, json.dumps(obj), ex)

    async def delete(self, key: str) -> None:
        self._mem.pop(key, None)
        if self.backend == "memory":
            return
        try:
            async with httpx.AsyncClient(timeout=8) as c:
                await c.get(
                    f"{self._url}/del/{quote(key, safe='')}",
                    headers={"Authorization": f"Bearer {self._token}"},
                )
        except Exception:
            pass


def build_cache() -> Cache:
    from app.core.config import get_settings

    s = get_settings()
    return Cache(s.UPSTASH_REDIS_REST_URL, s.UPSTASH_REDIS_REST_TOKEN)
