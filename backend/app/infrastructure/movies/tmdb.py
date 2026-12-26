"""TMDB trending adapter (free key, 1000 req/day).

Docs: https://developer.themoviedb.org/reference/trending
Graceful: no key -> returns [] so caller falls back to cache.
"""

import httpx

from app.domain.entities import TrendItem
from app.infrastructure.credentials.runtime import api_key as pool_key

BASE = "https://api.themoviedb.org/3"
IMG = "https://image.tmdb.org/t/p/w500"


class TmdbAdapter:
    def __init__(self, api_key: str = "", language: str = "en-US", region: str = "IN") -> None:
        self._key = api_key
        self._lang = language
        self._region = region

    @property
    def configured(self) -> bool:
        return bool(self._key)

    def _score(self, item: dict) -> int:
        # myidea.md §2 virality simplified for movies: popularity + votes.
        pop = float(item.get("popularity") or 0)
        votes = float(item.get("vote_average") or 0) * 10
        count = float(item.get("vote_count") or 0)
        raw = 0.5 * min(pop, 100) + 0.3 * votes + 0.2 * min(count / 100, 100)
        return max(0, min(100, int(raw)))

    def _map(self, item: dict, kind: str) -> TrendItem:
        title = item.get("title") or item.get("name") or "Untitled"
        poster = item.get("poster_path") or ""
        date = item.get("release_date") or item.get("first_air_date") or ""
        return TrendItem(
            id=f"tmdb-{item.get('id')}",
            source="tmdb",
            kind="tv" if kind == "tv" else "movie",
            title=title,
            overview=item.get("overview") or "",
            poster=f"{IMG}{poster}" if poster else "",
            year=str(date)[:4],
            url="",
            score=self._score(item),
            raw={"tmdb_id": item.get("id")},
        )

    async def fetch_trending(self, region: str = "", limit: int = 20) -> list[TrendItem]:
        if not self.configured:
            return []
        region = region or self._region
        out: list[TrendItem] = []
        async with httpx.AsyncClient(timeout=12) as c:
            for kind in ("movie", "tv"):
                try:
                    r = await c.get(
                        f"{BASE}/trending/{kind}/week",
                        params={"api_key": self._key, "language": self._lang, "region": region},
                    )
                    r.raise_for_status()
                    for it in r.json().get("results", [])[:limit]:
                        out.append(self._map(it, kind))
                except Exception:
                    continue  # one kind failing must not kill the other
        out.sort(key=lambda t: t.score, reverse=True)
        return out[:limit]

    async def search(self, query: str, region: str = "", limit: int = 10) -> list[TrendItem]:
        if not self.configured or not query.strip():
            return []
        region = region or self._region
        async with httpx.AsyncClient(timeout=12) as c:
            try:
                r = await c.get(
                    f"{BASE}/search/multi",
                    params={
                        "api_key": self._key,
                        "language": self._lang,
                        "region": region,
                        "query": query,
                        "page": 1,
                    },
                )
                r.raise_for_status()
            except Exception:
                return []
            items = []
            for it in r.json().get("results", [])[:limit]:
                media = it.get("media_type", "movie")
                if media not in ("movie", "tv"):
                    continue
                items.append(self._map(it, media))
            return items


def build_tmdb() -> TmdbAdapter:
    from app.core.config import get_settings

    s = get_settings()
    return TmdbAdapter(pool_key("tmdb", s.TMDB_API_KEY),
                       s.TMDB_LANGUAGE, s.TMDB_REGION)
