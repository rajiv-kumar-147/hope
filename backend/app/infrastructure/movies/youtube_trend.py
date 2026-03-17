"""YouTube trending adapter (Data API v3, free 10k units/day).

Cost control (myidea.md §5 Module 2):
- mostPopular.list = 1 unit per call -> safe to call, cached 30 min.
- search.list = 100 units per call -> gated behind YT_SEARCH_ENABLED.
No key -> returns [] so caller falls back to cache.
"""

import httpx

from app.domain.entities import TrendItem

BASE = "https://www.googleapis.com/youtube/v3"


class YoutubeAdapter:
    def __init__(self, api_key: str = "", region: str = "IN", search_enabled: bool = True) -> None:
        self._key = api_key
        self._region = region
        self._search_enabled = search_enabled

    @property
    def configured(self) -> bool:
        return bool(self._key)

    @staticmethod
    def _score(item: dict) -> int:
        stats = item.get("statistics", {})
        try:
            views = int(stats.get("viewCount", 0))
        except (TypeError, ValueError):
            views = 0
        try:
            likes = int(stats.get("likeCount", 0))
        except (TypeError, ValueError):
            likes = 0
        # Velocity proxy on free tier: likes/views ratio + view magnitude.
        ratio = (likes / views * 100) if views else 0
        mag = min(views / 100_000, 100)  # 10M views -> 100
        return max(0, min(100, int(0.6 * mag + 0.4 * min(ratio * 10, 100))))

    def _map(self, item: dict) -> TrendItem:
        vid = item.get("id", "")
        snip = item.get("snippet", {})
        thumbs = (snip.get("thumbnails") or {}).get("medium", {})
        return TrendItem(
            id=f"yt-{vid}",
            source="youtube",
            kind="video",
            title=snip.get("title", "Untitled"),
            overview=snip.get("description", "")[:500],
            poster=thumbs.get("url", ""),
            year=str(snip.get("publishedAt", ""))[:4],
            url=f"https://www.youtube.com/watch?v={vid}",
            score=self._score(item),
            raw={"youtube_id": vid},
        )

    async def fetch_trending(self, region: str = "", limit: int = 20) -> list[TrendItem]:
        if not self.configured:
            return []
        region = region or self._region
        params = {
            "key": self._key,
            "part": "snippet,statistics",
            "chart": "mostPopular",
            "regionCode": region,
            "maxResults": max(1, min(50, limit)),
        }
        async with httpx.AsyncClient(timeout=12) as c:
            try:
                r = await c.get(f"{BASE}/videos", params=params)
                r.raise_for_status()
            except Exception:
                return []
            out = []
            for it in r.json().get("items", []):
                it = dict(it)
                it["id"] = it.get("id", "")
                out.append(self._map(it))
            return out

    async def search(self, query: str, region: str = "", limit: int = 10) -> list[TrendItem]:
        if not self.configured or not self._search_enabled or not query.strip():
            return []
        region = region or self._region
        async with httpx.AsyncClient(timeout=12) as c:
            try:
                r = await c.get(
                    f"{BASE}/search",
                    params={
                        "key": self._key,
                        "part": "snippet",
                        "q": query,
                        "type": "video",
                        "regionCode": region,
                        "maxResults": max(1, min(25, limit)),
                    },
                )
                r.raise_for_status()
            except Exception:
                return []
            out = []
            for it in r.json().get("items", []):
                vid = ((it.get("id") or {}).get("videoId")) or ""
                if not vid:
                    continue
                snip = it.get("snippet", {})
                thumbs = (snip.get("thumbnails") or {}).get("medium", {})
                out.append(
                    TrendItem(
                        id=f"yt-{vid}",
                        source="youtube",
                        kind="video",
                        title=snip.get("title", "Untitled"),
                        overview=snip.get("description", "")[:500],
                        poster=thumbs.get("url", ""),
                        year=str(snip.get("publishedAt", ""))[:4],
                        url=f"https://www.youtube.com/watch?v={vid}",
                        score=50,
                        raw={"youtube_id": vid},
                    )
                )
            return out


def build_youtube() -> YoutubeAdapter:
    from app.core.config import get_settings

    s = get_settings()
    return YoutubeAdapter(s.YOUTUBE_API_KEY, s.YOUTUBE_REGION, s.YT_SEARCH_ENABLED)
