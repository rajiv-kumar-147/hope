"""Free daily Google Trends searches (RSS, no API key).

Used only as inspiration seeds for the faceless script writer; the LLM must
choose an original, non-copyrighted angle.
"""

import xml.etree.ElementTree as ET

import httpx

_URL = "https://trends.google.com/trending/rss"


async def daily_trends(region: str = "IN", limit: int = 10) -> list[str]:
    region = (region or "IN").upper()[:2]
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True,
                                     headers={"User-Agent": "Mozilla/5.0"}) as c:
            r = await c.get(_URL, params={"geo": region})
            r.raise_for_status()
            xml = r.text
        root = ET.fromstring(xml)
        out: list[str] = []
        seen: set[str] = set()
        for item in root.iter("item"):
            term = (item.findtext("title") or "").strip()
            key = term.lower()
            if term and key not in seen:
                seen.add(key)
                out.append(term[:160])
            if len(out) >= limit:
                break
        return out
    except Exception:
        return []
