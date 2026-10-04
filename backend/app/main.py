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
