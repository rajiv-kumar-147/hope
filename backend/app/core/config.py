"""Central settings. FREE-first: every external service is optional.

Local dev works with zero keys (SQLite + local disk + in-memory cache).
Prod (Render free) is enabled purely via env vars — see /.env.example.
"""

from functools import lru_cache
from pathlib import Path

from pydantic import field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Hope/ project root:
# In repo: backend/app/core/config.py -> parents[3] is Hope/
# In Docker: /app/app/core/config.py -> parents[2] is /app
_parents = Path(__file__).resolve().parents
if len(_parents) >= 4 and (_parents[3] / "backend").is_dir():
    PROJECT_ROOT = _parents[3]
elif len(_parents) >= 3 and (_parents[2] / "app").is_dir():
    PROJECT_ROOT = _parents[2]
else:
    PROJECT_ROOT = _parents[3] if len(_parents) >= 4 else _parents[2]


def _abs_data_path(raw: str) -> str:
    p = Path(raw)
    if p.is_absolute():
        return str(p)
    # Strip leading ./ or .\ so PROJECT_ROOT / "data/..." is clean on Win+Posix.
    cleaned = raw.lstrip("./").lstrip(".\\").lstrip("/\\")
    return str((PROJECT_ROOT / cleaned).resolve())


def _resolve_sqlite_url(url: str) -> str:
    prefix, _, rest = url.partition("sqlite+aiosqlite:///")
    if not rest or rest.startswith(":memory:"):
        return url
    path, sep, query = rest.partition("?")
    if Path(path).is_absolute():
        return url
    abs_path = Path(_abs_data_path(path)).as_posix()
    return f"{prefix}sqlite+aiosqlite:///{abs_path}{sep + query if sep else ''}"


def _resolve_db_url(url: str) -> str:
    if not isinstance(url, str):
        return url
    if url.startswith("sqlite"):
        return _resolve_sqlite_url(url)
    if url.startswith("postgres://") or url.startswith("postgresql://"):
        _, _, rest = url.partition("://")
        url = f"postgresql+asyncpg://{rest}"
    return (
        url.replace("sslmode=", "ssl=")
        .replace("&channel_binding=require", "")
        .replace("channel_binding=require&", "")
        .replace("channel_binding=require", "")
    )
