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
