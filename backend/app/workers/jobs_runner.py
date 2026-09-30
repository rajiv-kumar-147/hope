"""Jobs runner: APScheduler in-process (no Celery = free-tier safe).

- Resume stale `running` jobs after Render sleep/restart (myidea.md §4.1).
- Publish due `scheduled_posts` every 60s (Module 6, replaces Celery Beat).
- Refresh analytics for recent done posts every 30 min (Module 7).
"""


async def process_due_posts() -> dict:
    """Upload due queued posts. Importable so tests can await it directly."""
    from app.application.usecases.publish import PublishUseCase
    from app.core.db import get_session_factory
    from app.core.storage import build_storage

    async with get_session_factory()() as db:
        uc = PublishUseCase(build_storage())
        return await uc.process_due(db)


async def refresh_analytics() -> dict:
    """Snapshot stats for recent done posts. Importable for tests."""
    from app.application.usecases.analytics import AnalyticsUseCase
    from app.core.db import get_session_factory

    async with get_session_factory()() as db:
        return await AnalyticsUseCase().refresh_recent(db)

from datetime import datetime, timedelta


async def resume_stale_jobs() -> str:
    from sqlalchemy import select

    from app.core.db import get_session_factory
    from app.infrastructure.db_models import Job

    try:
        async with get_session_factory()() as db:
            cutoff = datetime.utcnow() - timedelta(minutes=10)
            rows = (await db.execute(
                select(Job).where(Job.status == "running", Job.updated_at < cutoff)
            )).scalars().all()
            for j in rows:
                # Jobs stuck in downloading/searching are safe to retry;
                # awaiting_selection must stay (waiting on user, not worker).
                j.status = "queued"
                j.checkpoint = f"resumed_from:{j.checkpoint or 'unknown'}"
                j.updated_at = datetime.utcnow()
            await db.commit()
            return f"resumed {len(rows)}"
    except Exception as exc:
        return f"stale_error={str(exc)[:200]}"


def _resume_stale_jobs() -> str:
    import asyncio
    try:
        return asyncio.run(resume_stale_jobs())
    except RuntimeError:
        return "skipped_in_loop"


async def poll_due_posts() -> str:
    try:
        out = await process_due_posts()
        return f"posts={out}"
    except Exception as exc:
        return f"posts_error={str(exc)[:200]}"


def _poll_due_posts() -> str:
    import asyncio
    try:
        return asyncio.run(poll_due_posts())
    except RuntimeError:
        return "skipped_in_loop"


async def poll_analytics() -> str:
    try:
        out = await refresh_analytics()
        return f"analytics={out}"
    except Exception as exc:
        return f"analytics_error={str(exc)[:200]}"


def _poll_analytics() -> str:
    import asyncio
    try:
        return asyncio.run(poll_analytics())
    except RuntimeError:
        return "skipped_in_loop"


def start_scheduler():
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    sched = AsyncIOScheduler()
    sched.add_job(resume_stale_jobs, "interval", minutes=5, id="resume-stale",
                  replace_existing=True, max_instances=2, misfire_grace_time=120)
    sched.add_job(poll_due_posts, "interval", minutes=1, id="publish-due",
                  replace_existing=True, max_instances=2, misfire_grace_time=60)
    sched.add_job(poll_analytics, "interval", minutes=30, id="analytics-refresh",
                  replace_existing=True, max_instances=2, misfire_grace_time=300)
    sched.start()
    return sched
