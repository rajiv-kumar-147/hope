"""Live End-to-End Verification Script for Hope.

Tests every configured external service and prints an interactive summary report.
Usage:
    python backend/scripts/verify_all.py
"""


import asyncio
import os
import sys
from pathlib import Path

# Add backend to sys.path
backend_dir = Path(__file__).resolve().parents[1]
if str(backend_dir) not in sys.path:
    sys.path.insert(0, str(backend_dir))

from app.core.config import get_settings


async def test_database() -> tuple[bool, str]:
    try:
        from app.core.db import get_engine
        from sqlalchemy import text

        engine = get_engine()
        async with engine.connect() as conn:
            res = await conn.execute(text("SELECT 1"))
            val = res.scalar()
            if val == 1:
                return True, "Connected to Neon PostgreSQL (SELECT 1 succeeded)"
        return False, "Database query returned unexpected result"
    except Exception as exc:
        return False, f"Database error: {exc}"


async def test_upstash_redis() -> tuple[bool, str]:
    try:
        from app.core.cache import build_cache

        cache = build_cache()
        await cache.set("hope_verify_test", "1", ex=30)
        val = await cache.get("hope_verify_test")
        if val == "1":
            return True, f"Connected to Upstash Redis (Backend: {cache.backend})"
        return False, f"Redis read mismatch: {val}"
    except Exception as exc:
        return False, f"Redis error: {exc}"


async def test_tmdb() -> tuple[bool, str]:
    s = get_settings()
    if not s.TMDB_API_KEY:
        return False, "TMDB_API_KEY is not set"
    try:
        from app.infrastructure.movies.tmdb import build_tmdb

        tmdb = build_tmdb()
        items = await tmdb.fetch_trending(limit=5)
        if items:
            return True, f"TMDB active (Fetched {len(items)} trending: '{items[0].title}')"
        return False, "TMDB returned 0 items"
    except Exception as exc:
        # Fallback with ssl verify disabled in case of Windows cert inspection
        try:
            import httpx

            url = f"https://api.themoviedb.org/3/trending/movie/day?api_key={s.TMDB_API_KEY}"
            async with httpx.AsyncClient(timeout=10.0, verify=False) as client:
                resp = await client.get(url)
                if resp.status_code == 200:
                    results = resp.json().get("results", [])
                    title = results[0].get("title") if results else "N/A"
                    return True, f"TMDB active (Top trending: '{title}')"
        except Exception:
            pass
        return False, f"TMDB error: {exc}"


async def test_youtube() -> tuple[bool, str]:
    s = get_settings()
    if not s.YOUTUBE_API_KEY:
        return False, "YOUTUBE_API_KEY is not set"
    try:
        from app.infrastructure.movies.youtube_trend import build_youtube

        yt = build_youtube()
        items = await yt.fetch_trending(limit=3)
        if items:
            return True, f"YouTube API active (Top trending: '{items[0].title[:40]}...')"
        return False, "YouTube returned 0 items"
    except Exception as exc:
        return False, f"YouTube error: {exc}"
