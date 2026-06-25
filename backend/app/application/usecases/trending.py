"""SearchTrendingUseCase: TMDB + YouTube in parallel, cache 30 min.

Free-tier guards (myidea.md §5 Module 2):
- Cache first (Upstash, else memory, else Postgres trends_cache table).
- Providers that are unconfigured return [] (no crash, no quota burn).
- Partial failure still returns the working provider's items.
"""

import json
import time
from datetime import datetime

from sqlalchemy import select

from app.core.cache import Cache
from app.domain.entities import TrendItem
from app.infrastructure.movies.tmdb import TmdbAdapter
from app.infrastructure.movies.youtube_trend import YoutubeAdapter

CACHE_TTL = 1800


def _key(region: str, limit: int) -> str:
    return f"trending:{region.upper()}:{limit}"


def _to_dict(t: TrendItem) -> dict:
    return {
        "id": t.id, "source": t.source, "kind": t.kind, "title": t.title,
        "overview": t.overview, "poster": t.poster, "year": t.year,
        "url": t.url, "score": t.score, "raw": t.raw,
    }


def _from_dict(d: dict) -> TrendItem:
    return TrendItem(
        id=d.get("id", ""), source=d.get("source", ""), kind=d.get("kind", ""),
        title=d.get("title", ""), overview=d.get("overview", ""),
        poster=d.get("poster", ""), year=d.get("year", ""), url=d.get("url", ""),
        score=int(d.get("score", 0) or 0), raw=d.get("raw", {}),
    )


class SearchTrendingUseCase:
    def __init__(self, tmdb: TmdbAdapter, youtube: YoutubeAdapter, cache: Cache) -> None:
        self._tmdb = tmdb
        self._youtube = youtube
        self._cache = cache

    async def execute(self, region: str = "IN", limit: int = 20) -> tuple[list[TrendItem], str]:
        """Returns (items, origin) where origin is cache|live|fallback."""
        key = _key(region, limit)
        cached = await self._cache.get_json(key)
        if cached:
            try:
                return [_from_dict(d) for d in cached], "cache"
            except Exception:
                pass

        live: list[TrendItem] = []
        try:
            tmdb_items = await self._tmdb.fetch_trending(region, limit)
        except Exception:
            tmdb_items = []
        try:
            yt_items = await self._youtube.fetch_trending(region, limit)
        except Exception:
            yt_items = []
        live = sorted([*tmdb_items, *yt_items], key=lambda t: t.score, reverse=True)[:limit]

        if live:
            try:
                await self._cache.set_json(key, [_to_dict(t) for t in live], CACHE_TTL)
                await self._persist_fallback(live)
            except Exception:
                pass
            return live, "live"

        # No live items (no keys or outage) -> Postgres fallback so UI never breaks.
        fb = await self._load_fallback(limit)
        return fb, "fallback"

    async def _persist_fallback(self, items: list[TrendItem]) -> None:
        from app.core.db import get_session_factory
        from app.infrastructure.db_models import TrendCache

        async with get_session_factory()() as db:
            for t in items[:20]:
                db.add(TrendCache(source=t.source, title=t.title,
                                  metadata_json=_to_dict(t), score=t.score,
                                  fetched_at=datetime.utcnow()))
            await db.commit()

    async def _load_fallback(self, limit: int) -> list[TrendItem]:
        try:
            from app.core.db import get_session_factory
            from app.infrastructure.db_models import TrendCache

            async with get_session_factory()() as db:
                rows = (await db.execute(
                    select(TrendCache).order_by(TrendCache.fetched_at.desc()).limit(limit)
                )).scalars().all()
                return [_from_dict(r.metadata_json) for r in rows if r.metadata_json]
        except Exception:
            return []


class SearchCatalogUseCase:
    """Search across TMDB + YouTube (YouTube gated by quota flag)."""

    def __init__(self, tmdb: TmdbAdapter, youtube: YoutubeAdapter) -> None:
        self._tmdb = tmdb
        self._youtube = youtube

    async def execute(self, query: str, region: str = "IN", limit: int = 10) -> list[TrendItem]:
        if not query.strip():
            return []
        tmdb_items, yt_items = [], []
        try:
            tmdb_items = await self._tmdb.search(query, region, limit)
        except Exception:
            pass
        try:
            yt_items = await self._youtube.search(query, region, limit)
        except Exception:
            pass
        return sorted([*tmdb_items, *yt_items], key=lambda t: t.score, reverse=True)[:limit]
