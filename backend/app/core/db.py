"""Async engine + session. SQLite (aiosqlite) for dev, Postgres (asyncpg) for prod.

Same SQLAlchemy code runs on both — switch via DATABASE_URL only.
"""

import asyncio
from pathlib import Path

from sqlalchemy import text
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
            # Neon / Postgres on free tier: tiny pool. Neon (and NAT gateways)
            # silently drop connections that stay idle for ~5 minutes, so
            # recycle pooled ones and fail fast instead of hanging forever on
            # a black-holed socket.
            _engine = create_async_engine(
                url, pool_size=3, max_overflow=2, pool_pre_ping=True,
                pool_recycle=240,
                connect_args={"command_timeout": 120},
                future=True,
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


async def run_with_db_keepalive(
    db: AsyncSession, awaitable, *, interval: float = 60.0
):
    """Await long non-DB work while keeping this session's connection alive.

    A 10-15 minute ffmpeg cut (or a paid video generation) holds one checked
    out connection with no traffic. Neon and NAT gateways drop TCP links that
    sit idle for ~5 minutes, so the next commit raises "connection was
    closed" and the whole job is lost. Run a trivial SELECT on the same
    session every ``interval`` seconds while the work runs; on a dead link,
    roll back so the next tick checks a fresh connection out of the pool.
    """
    task = asyncio.ensure_future(awaitable)
    loop = asyncio.get_running_loop()
    next_ping = loop.time() + interval
    try:
        while True:
            remaining = max(0.0, next_ping - loop.time())
            done, _ = await asyncio.wait({task}, timeout=remaining)
            if done:
                return task.result()
            try:
                await db.execute(
                    text("SELECT 1"), execution_options={"autoflush": False})
            except Exception:
                try:
                    await db.rollback()
                except Exception:
                    pass
            next_ping = loop.time() + interval
    finally:
        if not task.done():
            task.cancel()


async def init_db() -> None:
    # Import models so they register on Base.metadata before create_all.
    from app.infrastructure import db_models  # noqa: F401

    engine = get_engine()
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
