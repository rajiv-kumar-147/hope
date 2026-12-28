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
    from app.infrastructure.db_models import Job, StateTransition, WorkflowJob

    try:
        async with get_session_factory()() as db:
            now = datetime.utcnow()
            cutoff = now - timedelta(minutes=10)
            faceless_cutoff = now - timedelta(minutes=45)
            # Only AI-video jobs are queue-consumed (VideosUseCase.
            # process_pending). Clip jobs run inline inside their workflow;
            # flipping those to "queued" left a row nothing would ever pick
            # up, hiding the real failure.
            rows = (await db.execute(
                select(Job).where(
                    Job.status == "running",
                    Job.type == "video_generate",
                    Job.updated_at < cutoff)
            )).scalars().all()
            for j in rows:
                # Jobs stuck in downloading/searching are safe to retry;
                # awaiting_selection must stay (waiting on user, not worker).
                j.status = "queued"
                j.checkpoint = f"resumed_from:{j.checkpoint or 'unknown'}"
                j.updated_at = datetime.utcnow()
            # Approval jobs interrupted mid-download/processing/publish are
            # marked FAILED (never silently re-uploaded). /retry resumes them.
            wf = (await db.execute(
                select(WorkflowJob).where(
                    WorkflowJob.state.in_(["DOWNLOADING", "PROCESSING", "PUBLISHING"]),
                    WorkflowJob.updated_at < cutoff)
            )).scalars().all()
            for j in wf:
                # Faceless reels can legitimately spend >10 min generating
                # Stability images; the heartbeat keeps them fresh, and a
                # dead worker is only reaped after a longer grace period.
                if (j.payload or {}).get("kind") == "faceless" and \
                        j.updated_at > faceless_cutoff:
                    continue
                old = j.state
                j.state = "FAILED"
                j.error = "worker interrupted; use /retry to resume"
                j.updated_at = datetime.utcnow()
                db.add(StateTransition(entity_type="job", entity_id=j.id,
                                       from_state=old, to_state="FAILED",
                                       reason="stale worker recovery"))
            # A QUEUED workflow job is started immediately by the Telegram
            # worker. If it is still QUEUED after the grace period, the
            # background task never ran (for example a send error or a
            # swallowed exception); surface it so /retry can restart it.
            queued = (await db.execute(
                select(WorkflowJob).where(
                    WorkflowJob.state == "QUEUED",
                    WorkflowJob.updated_at < cutoff)
            )).scalars().all()
            for j in queued:
                old = j.state
                j.state = "FAILED"
                j.error = "queued job never started; use /retry to resume"
                j.updated_at = datetime.utcnow()
                db.add(StateTransition(entity_type="job", entity_id=j.id,
                                       from_state=old, to_state="FAILED",
                                       reason="stale queued job recovery"))
            await db.commit()
            return (f"resumed {len(rows)}, workflows_failed {len(wf)}, "
                    f"queued_failed {len(queued)}")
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


async def validate_pool() -> str:
    """Run one bounded credential-validation batch."""
    try:
        from app.infrastructure.credentials.runtime import validate_credentials

        out = await validate_credentials()
        return ("credentials="
                f"checked:{out.get('checked', 0)},"
                f"valid:{out.get('valid', 0)},"
                f"invalid:{out.get('invalid', 0)},"
                f"blocked:{out.get('blocked', 0)},"
                f"limited:{out.get('limited', 0)},"
                f"transient:{out.get('transient', 0)}")
    except Exception as exc:
        return f"credentials_error={str(exc)[:200]}"


def _validate_pool() -> str:
    import asyncio
    try:
        return asyncio.run(validate_pool())
    except RuntimeError:
        return "skipped_in_loop"


async def retention_sweep() -> str:
    """Free disk after clipping and after all scheduled uploads finish."""
    try:
        from app.application.usecases.retention import RetentionUseCase
        from app.core.config import get_settings
        from app.core.db import get_session_factory
        from app.core.storage import build_storage

        s = get_settings()
        async with get_session_factory()() as db:
            out = await RetentionUseCase(build_storage()).sweep(
                db, orphan_hours=s.RETENTION_ORPHAN_HOURS)
        return ("retention="
                f"sources:{out['sources']['purged']},"
                f"clips:{out['clips']['purged']},"
                f"orphans:{out['orphans']['purged']},"
                f"bytes:{out['bytes_freed']}")
    except Exception as exc:
        return f"retention_error={str(exc)[:200]}"


async def process_video_jobs() -> str:
    """Pick up queued AI-video jobs; paid models can outlive a request."""
    try:
        from app.application.usecases.videos import VideosUseCase
        from app.core.storage import build_storage
        from app.infrastructure.generators.factory import build_video_factory

        count = await VideosUseCase(
            build_storage(), build_video_factory()).process_pending(limit=1)
        return f"video_jobs={count}"
    except Exception as exc:
        return f"video_jobs_error={str(exc)[:200]}"


def _retention_sweep() -> str:
    import asyncio
    try:
        return asyncio.run(retention_sweep())
    except RuntimeError:
        return "skipped_in_loop"


def start_scheduler():
    from apscheduler.schedulers.asyncio import AsyncIOScheduler

    from app.core.config import get_settings

    s = get_settings()
    sched = AsyncIOScheduler()
    sched.add_job(resume_stale_jobs, "interval", minutes=5, id="resume-stale",
                  replace_existing=True, max_instances=2, misfire_grace_time=120)
    sched.add_job(poll_due_posts, "interval", minutes=1, id="publish-due",
                  replace_existing=True, max_instances=2, misfire_grace_time=60)
    sched.add_job(poll_analytics, "interval", minutes=30, id="analytics-refresh",
                  replace_existing=True, max_instances=2, misfire_grace_time=300)
    sched.add_job(process_video_jobs, "interval", minutes=2, id="video-jobs",
                  replace_existing=True, max_instances=1, misfire_grace_time=120)
    if (s.CREDENTIALS_VALIDATION_ENABLED
            and bool(getattr(
                s, "CREDENTIALS_VALIDATION_SCHEDULE_ENABLED", False))):
        sched.add_job(
            validate_pool, "interval",
            minutes=max(5, int(s.CREDENTIALS_VALIDATION_INTERVAL_MINUTES)),
            id="credentials-validate", replace_existing=True,
            max_instances=1, misfire_grace_time=600)
    if s.RETENTION_ENABLED:
        sched.add_job(
            retention_sweep, "interval",
            minutes=max(10, int(s.RETENTION_INTERVAL_MINUTES)),
            id="retention-sweep", replace_existing=True,
            max_instances=1, misfire_grace_time=300)
    sched.start()
    return sched
