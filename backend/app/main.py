"""Hope FastAPI — single Render-free service (API + worker in 1 process).

Run dev:  uvicorn app.main:app --reload --app-dir backend
"""

import asyncio
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles

from app.api.v1 import (analytics, approvals, clips, faceless, ops, packaging,
                        prompts, publish, series, sources, storage, telegram,
                        trending, videos)
from app.core.config import PROJECT_ROOT, get_settings
from app.core.db import init_db
from app.core.storage import build_storage
from app.infrastructure.credentials.runtime import (
    api_key, credentials_status, credentials_validation_status,
    start_credentials, stop_credentials)

FRONTEND_INDEX = PROJECT_ROOT / "frontend" / "index.html"
FRONTEND_ASSETS = PROJECT_ROOT / "frontend" / "assets"


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    try:
        await asyncio.wait_for(start_credentials(), timeout=30)
    except Exception:
        pass
    s = get_settings()
    if not s.SKIP_SCHEDULER:
        try:
            from app.workers.jobs_runner import start_scheduler

            app.state.scheduler = start_scheduler()
        except Exception:
            app.state.scheduler = None
    app.state.telegram_task = None
    if not s.SKIP_SCHEDULER:
        try:
            from app.workers.telegram_poller import start_telegram_control

            app.state.telegram_task = start_telegram_control()
        except Exception:
            app.state.telegram_task = None
    yield
    sched = getattr(app.state, "scheduler", None)
    try:
        if sched is not None:
            sched.shutdown(wait=False)
    except Exception:
        pass
    task = getattr(app.state, "telegram_task", None)
    try:
        if task is not None:
            task.cancel()
    except Exception:
        pass
    try:
        await stop_credentials()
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
    app.include_router(approvals.router, prefix="/api")
    app.include_router(series.router, prefix="/api")
    app.include_router(faceless.router, prefix="/api")
    app.include_router(storage.router, prefix="/api")
    app.include_router(ops.router, prefix="/api")

    @app.get("/healthz", tags=["ops"])
    async def healthz():
        s = get_settings()
        store = build_storage()
        def key(provider: str, fallback: str) -> str:
            return api_key(provider, fallback)

        groq = key("groq", s.GROQ_API_KEY)
        gemini = key("gemini", s.GEMINI_API_KEY)
        stability = key("stability", s.STABILITY_API_KEY)
        return {"ok": True, "env": s.ENV, "storage": store.backend,
                "storage_usage": store.usage(),
                "tmdb": bool(key("tmdb", s.TMDB_API_KEY)),
                "youtube": bool(s.YOUTUBE_API_KEY),
                "telegram_bot": bool(s.TELEGRAM_BOT_TOKEN),
                "friend_bot": bool(s.FRIEND_BOT_USERNAME),
                "gemini": bool(gemini), "groq": bool(groq),
                "pexels": bool(key("pexels", s.PEXELS_API_KEY)),
                "credentials": credentials_status(),
                "credential_validation": credentials_validation_status(),
                "faceless": {
                    "enabled": bool(s.FACELESS_ENABLED),
                    "script": bool(groq or gemini
                                   or key("cohere", s.COHERE_API_KEY)
                                   or key("cerebras", s.CEREBRAS_API_KEY)),
                    "images": bool(stability
                                   or key("leonardo", s.LEONARDO_API_KEY)
                                   or key("piapi", s.PIAPI_API_KEY)
                                   or key("unsplash", s.UNSPLASH_ACCESS_KEY)
                                   or key("pexels", s.PEXELS_API_KEY)),
                    "voice": bool(key("elevenlabs", s.ELEVENLABS_API_KEY)
                                  or key("sarvam", s.SARVAM_API_KEY)),
                    "music": bool(stability)},
                "publishers": {
                    "facebook": bool(s.FACEBOOK_PAGE_ID and key(
                        "facebook", s.FACEBOOK_PAGE_TOKEN)),
                    "instagram": bool(s.INSTAGRAM_USER_ID and key(
                        "instagram", s.INSTAGRAM_ACCESS_TOKEN)),
                    "youtube": bool(s.YOUTUBE_ACCESS_TOKEN),
                    "tiktok": bool(s.TIKTOK_ACCESS_TOKEN),
                    "telegram": bool(s.TELEGRAM_BOT_TOKEN
                                     and s.TG_MOVIE_CHANNEL)}}

    try:
        local = build_storage().local_dir
        local.mkdir(parents=True, exist_ok=True)
        app.mount("/media", StaticFiles(directory=str(local)), name="media")
    except Exception:
        pass

    if FRONTEND_ASSETS.is_dir():
        app.mount("/assets", StaticFiles(directory=str(FRONTEND_ASSETS)),
                  name="frontend-assets")

    @app.get("/", tags=["ops"], include_in_schema=False)
    async def dashboard():
        if FRONTEND_INDEX.is_file():
            return FileResponse(str(FRONTEND_INDEX), media_type="text/html")
        return {"ok": True, "hint": "API running; frontend not bundled"}

    return app


app = create_app()
