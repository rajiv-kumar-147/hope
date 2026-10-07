"""Hope FastAPI — single Render-free service (API + worker in 1 process).

Run dev:  uvicorn app.main:app --reload --app-dir backend
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1 import analytics, clips, packaging, prompts, publish, sources, telegram, trending, videos
from app.core.config import PROJECT_ROOT, get_settings
from app.core.db import init_db
from app.core.storage import build_storage

FRONTEND_INDEX = PROJECT_ROOT / "frontend" / "index.html"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    s = get_settings()
    if not s.SKIP_SCHEDULER:
        try:
            from app.workers.jobs_runner import start_scheduler

            app.state.scheduler = start_scheduler()
        except Exception:
            app.state.scheduler = None
    yield
    sched = getattr(app.state, "scheduler", None)
    try:
        if sched is not None:
            sched.shutdown(wait=False)
    except Exception:
        pass


def create_app() -> FastAPI:
    app = FastAPI(title="Hope", version="0.1.0", lifespan=lifespan)
    # V1 open CORS so the static dashboard (Vercel/file://) can call the API.
    # Restrict allow_origins when you add user auth.
    app.add_middleware(
        CORSMiddleware, allow_origins=["*"], allow_methods=["*"],
        allow_headers=["*"])
    app.include_router(trending.router, prefix="/api")
    app.include_router(telegram.router, prefix="/api")
    app.include_router(sources.router, prefix="/api")
    app.include_router(prompts.router, prefix="/api")
    app.include_router(videos.router, prefix="/api")
    app.include_router(clips.router, prefix="/api")
    app.include_router(packaging.router, prefix="/api")
    app.include_router(publish.router, prefix="/api")
    app.include_router(analytics.router, prefix="/api")

    @app.get("/healthz", tags=["ops"])
    async def healthz():
        s = get_settings()
        store = build_storage()
        return {"ok": True, "env": s.ENV, "storage": store.backend,
                "tmdb": bool(s.TMDB_API_KEY), "youtube": bool(s.YOUTUBE_API_KEY),
                "telegram_bot": bool(s.TELEGRAM_BOT_TOKEN),
                "friend_bot": bool(s.FRIEND_BOT_USERNAME),
                "gemini": bool(s.GEMINI_API_KEY), "groq": bool(s.GROQ_API_KEY),
                "pexels": bool(s.PEXELS_API_KEY),
                "publishers": {"facebook": bool(s.FACEBOOK_PAGE_ID and s.FACEBOOK_PAGE_TOKEN),
                               "instagram": bool(s.INSTAGRAM_USER_ID and s.INSTAGRAM_ACCESS_TOKEN),
                               "youtube": bool(s.YOUTUBE_ACCESS_TOKEN),
                               "tiktok": bool(s.TIKTOK_ACCESS_TOKEN),
                               "telegram": bool(s.TELEGRAM_BOT_TOKEN and s.TG_MOVIE_CHANNEL)}}

    try:
        local = build_storage().local_dir
        local.mkdir(parents=True, exist_ok=True)
        app.mount("/media", StaticFiles(directory=str(local)), name="media")
    except Exception:
        pass

    @app.get("/", tags=["ops"], include_in_schema=False)
    async def dashboard():
        if FRONTEND_INDEX.is_file():
            return FileResponse(str(FRONTEND_INDEX), media_type="text/html")
        return {"ok": True, "hint": "API running; frontend not bundled"}

    return app


app = create_app()
