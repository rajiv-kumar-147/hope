"""Async engine + session. SQLite (aiosqlite) for dev, Postgres (asyncpg) for prod.

Same SQLAlchemy code runs on both — switch via DATABASE_URL only.
"""

from pathlib import Path

from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
from sqlalchemy.orm import DeclarativeBase


class Base(DeclarativeBase):
    pass


_engine = None
_engine_loop = None
_SessionFactory = None


def _is_sqlite(url: str) -> bool:
    return url.startswith("sqlite")


def get_engine():
    global _engine, _engine_loop, _SessionFactory
    try:
        import asyncio

        loop = asyncio.get_running_loop()
    except RuntimeError:
        loop = None

    if _engine is None or (_engine_loop is not None and loop is not _engine_loop):
        from app.core.config import get_settings

        url = get_settings().DATABASE_URL
        if _is_sqlite(url):
            # Ensure ./data exists so the sqlite file can be created.
            path = url.split("sqlite+aiosqlite:///", 1)[-1].split("?", 1)[0]
            parent = Path(path).parent
            if str(parent) not in ("", "."):
                parent.mkdir(parents=True, exist_ok=True)
            _engine = create_async_engine(
                url, connect_args={"check_same_thread": False}, future=True
            )
        else:
            # Neon / Postgres on free tier: tiny pool.
            _engine = create_async_engine(
                url, pool_size=3, max_overflow=2, pool_pre_ping=True, future=True
            )
        _engine_loop = loop
        _SessionFactory = None
    return _engine


def get_session_factory():
    global _SessionFactory
    engine = get_engine()
    if _SessionFactory is None:
        _SessionFactory = async_sessionmaker(
            engine, class_=AsyncSession, expire_on_commit=False
        )
    return _SessionFactory


async def init_db() -> None:
    # Import models so they register on Base.metadata before create_all.
    from app.infrastructure import db_models  # noqa: F401

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
