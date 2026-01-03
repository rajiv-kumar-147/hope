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


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=(".env", "../.env"), extra="ignore")

    APP_NAME: str = "Hope"
    ENV: str = "dev"  # dev | prod
    SECRET_KEY: str = "dev-only-change-me"
    SKIP_SCHEDULER: bool = False  # set True in tests

    # --- Database: SQLite locally, Neon Postgres in prod ---
    DATABASE_URL: str = "sqlite+aiosqlite:///./data/hope_dev.db"
    DEFAULT_USER_ID: str = "local"

    # --- Trending (all have free tiers) ---
    TMDB_API_KEY: str = ""
    TMDB_LANGUAGE: str = "en-US"
    TMDB_REGION: str = "IN"
    YOUTUBE_API_KEY: str = ""
    YOUTUBE_REGION: str = "IN"
    YT_SEARCH_ENABLED: bool = True  # search.list costs 100 quota units; disable if quota is tight

    # --- Cache (Upstash Redis free, else in-memory fallback) ---
    UPSTASH_REDIS_REST_URL: str = ""
    UPSTASH_REDIS_REST_TOKEN: str = ""

    # --- Storage (Cloudflare R2 free 10GB, else local disk) ---
    R2_ENDPOINT: str = ""
    R2_ACCESS_KEY: str = ""
    R2_SECRET_KEY: str = ""
    R2_BUCKET: str = "hope"
    R2_PUBLIC_BASE_URL: str = ""  # e.g. https://pub-xxx.r2.dev
    LOCAL_STORAGE_DIR: str = "./data/media"

    @field_validator("DATABASE_URL", mode="before")
    @classmethod
    def _anchor_db(cls, v: str) -> str:
        return _resolve_db_url(v) if isinstance(v, str) else v

    @field_validator("LOCAL_STORAGE_DIR", mode="before")
    @classmethod
    def _anchor_storage(cls, v: str) -> str:
        return _abs_data_path(v) if isinstance(v, str) else v

    # --- Telegram: own bot/channel (Bot API, free) ---
    TELEGRAM_BOT_TOKEN: str = ""
    TG_MOVIE_CHANNEL: str = ""  # @yourchannel or numeric id; files forwarded here

    # --- LLM (FREE tiers, enhance prompts/captions; template fallback if blank) ---
    GEMINI_API_KEY: str = ""
    GROQ_API_KEY: str = ""
    # --- Stock video (Pexels free; skipped if blank) ---
    PEXELS_API_KEY: str = ""

    # --- Publisher tokens (all optional; no tokens = clean not_configured) ---
    FACEBOOK_PAGE_ID: str = ""
    FACEBOOK_PAGE_TOKEN: str = ""
    INSTAGRAM_USER_ID: str = ""
    INSTAGRAM_ACCESS_TOKEN: str = ""
    YOUTUBE_ACCESS_TOKEN: str = ""
    TIKTOK_ACCESS_TOKEN: str = ""
    # --- Telegram: user session for friend's bot (Telethon, free) ---
    TG_API_ID: int = 0  # from https://my.telegram.org
    TG_API_HASH: str = ""
    TELEGRAM_SESSION_STRING: str = ""  # from: python -m app.infrastructure.movies.login_session
    FRIEND_BOT_USERNAME: str = ""  # e.g. @FriendsMovieBot (default target)
    FRIEND_REPLY_TIMEOUT: int = 25  # <= Render free 30s request timeout
    FRIEND_FILE_TIMEOUT: int = 180
    FRIEND_IDLE_GAP: int = 6  # seconds of silence = end of bot's reply burst


@lru_cache
def get_settings() -> Settings:
    return Settings()
