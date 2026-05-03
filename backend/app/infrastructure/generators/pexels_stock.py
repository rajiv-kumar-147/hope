"""PexelsStockGenerator — free stock clips (optional, key-gated).

Docs: https://www.pexels.com/api/  No key -> returns None so the
factory falls back to the offline slideshow generator.
"""

import tempfile
from pathlib import Path

import httpx


async def fetch_clip(query: str, api_key: str = "", dest: str = "") -> str | None:
    if not api_key or not (query or "").strip():
        return None
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(
                "https://api.pexels.com/videos/search",
                headers={"Authorization": api_key},
                params={"query": query[:100], "per_page": 1, "orientation": "portrait"},
            )
            r.raise_for_status()
            videos = r.json().get("videos", [])
            if not videos:
                return None
            files = videos[0].get("video_files", [])
            mp4s = [f for f in files if (f.get("file_type") or "").endswith("mp4")]
            mp4s.sort(key=lambda f: abs((f.get("height") or 720) - 720))
            link = (mp4s[0].get("link") if mp4s else None) if mp4s else None
            if not link:
                return None
            dest = dest or str(Path(tempfile.mkdtemp(prefix="hope_pex_")) / "stock.mp4")
            async with c.stream("GET", link, timeout=25) as dl:
                dl.raise_for_status()
                with open(dest, "wb") as f:
                    async for chunk in dl.aiter_bytes(512 * 1024):
                        f.write(chunk)
            return dest if Path(dest).stat().st_size > 10_1024 else None
    except Exception:
        return None
