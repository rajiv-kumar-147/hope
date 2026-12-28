"""SQLAlchemy models. Mirrors myidea.md Â§7 (Week 1 subset)."""

import uuid
from datetime import datetime

from sqlalchemy import (JSON, BigInteger, Boolean, DateTime, Float, Integer,
                        String, Text, UniqueConstraint)
from sqlalchemy.orm import Mapped, mapped_column

from app.core.db import Base


def _uid() -> str:
    return uuid.uuid4().hex


class Source(Base):
    __tablename__ = "sources"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    type: Mapped[str] = mapped_column(String(32))  # movie|youtube|upload|telegram|ai_generated
    title: Mapped[str] = mapped_column(String(512), default="")
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    video_url: Mapped[str] = mapped_column(Text, default="")
    telegram_file_id: Mapped[str] = mapped_column(String(256), default="")
    thumbnail: Mapped[str] = mapped_column(Text, default="")
    virality_score: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class TrendCache(Base):
    __tablename__ = "trends_cache"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    source: Mapped[str] = mapped_column(String(32), default="")
    title: Mapped[str] = mapped_column(String(512), default="")
    metadata_json: Mapped[dict] = mapped_column(JSON, default=dict)
    score: Mapped[int] = mapped_column(Integer, default=0)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Job(Base):
    __tablename__ = "jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    type: Mapped[str] = mapped_column(String(64))  # friend_fetch | channel_fetch | ...
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    progress: Mapped[int] = mapped_column(Integer, default=0)
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    checkpoint: Mapped[str] = mapped_column(String(256), default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, onupdate=datetime.utcnow)


class Prompt(Base):
    """Trendâ†’prompt builder rows (myidea.md Â§5 Module 3)."""

    __tablename__ = "prompts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    trend_id: Mapped[str] = mapped_column(String(128), default="")
    raw: Mapped[str] = mapped_column(Text, default="")
    enhanced: Mapped[str] = mapped_column(Text, default="")
    style: Mapped[str] = mapped_column(String(64), default="")
    ratio: Mapped[str] = mapped_column(String(16), default="9:16")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class MasterVideo(Base):
    """Generated master videos (trend_id -> prompt_id -> video_id link)."""

    __tablename__ = "master_videos"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    source_id: Mapped[str] = mapped_column(String(32), default="")
    trend_id: Mapped[str] = mapped_column(String(128), default="")
    prompt_id: Mapped[str] = mapped_column(String(32), default="")
    s3_url: Mapped[str] = mapped_column(Text, default="")
    duration: Mapped[int] = mapped_column(Integer, default=10)
    status: Mapped[str] = mapped_column(String(32), default="done")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class Clip(Base):
    """Viral clips cut from a master video (myidea.md Â§5 Module 4)."""

    __tablename__ = "clips"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    master_video_id: Mapped[str] = mapped_column(String(32), index=True)
    start: Mapped[float] = mapped_column(default=0.0)
    end: Mapped[float] = mapped_column(default=0.0)
    s3_url: Mapped[str] = mapped_column(Text, default="")
    thumb: Mapped[str] = mapped_column(Text, default="")
    title: Mapped[str] = mapped_column(String(512), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    hashtags: Mapped[str] = mapped_column(Text, default="")  # comma-joined; array in PG later
    score: Mapped[float] = mapped_column(default=0.0)
    status: Mapped[str] = mapped_column(String(32), default="draft", index=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class ScheduledPost(Base):
    """Publish queue rows (myidea.md Â§5 Module 6). Never double-post:
    external_post_id is set once on real success; retries are idempotent."""

    __tablename__ = "scheduled_posts"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    clip_id: Mapped[str] = mapped_column(String(32), index=True)
    platform: Mapped[str] = mapped_column(String(32), index=True)
    run_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
    status: Mapped[str] = mapped_column(String(32), default="queued", index=True)
    external_post_id: Mapped[str] = mapped_column(String(256), default="")
    error: Mapped[str] = mapped_column(Text, default="")
    attempts: Mapped[int] = mapped_column(Integer, default=0)
    dry_run: Mapped[bool] = mapped_column(default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 onupdate=datetime.utcnow)


class Analytics(Base):
    """Per-post metric snapshots (myidea.md Â§5 Module 7). One row per
    refresh; dashboard aggregates the latest row per scheduled_post."""

    __tablename__ = "analytics"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    scheduled_post_id: Mapped[str] = mapped_column(String(32), index=True)
    clip_id: Mapped[str] = mapped_column(String(32), index=True)
    platform: Mapped[str] = mapped_column(String(32), index=True)
    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    shares: Mapped[int] = mapped_column(Integer, default=0)
    note: Mapped[str] = mapped_column(String(256), default="")
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class FacebookPageSnapshot(Base):
    """Latest Page-level Insights and aggregate counts from Graph API.

    One row per sync so the dashboard can show when evidence was collected.
    Additive table created by create_all; no existing table is altered.
    """

    __tablename__ = "facebook_page_snapshots"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    page_id: Mapped[str] = mapped_column(String(64), index=True)
    page_name: Mapped[str] = mapped_column(String(256), default="")
    followers: Mapped[int] = mapped_column(Integer, default=0)
    fans: Mapped[int] = mapped_column(Integer, default=0)
    page_link: Mapped[str] = mapped_column(Text, default="")
    picture_url: Mapped[str] = mapped_column(Text, default="")
    video_count: Mapped[int] = mapped_column(Integer, default=0)
    total_video_views: Mapped[int] = mapped_column(Integer, default=0)
    period_days: Mapped[int] = mapped_column(Integer, default=7)
    period_views: Mapped[int] = mapped_column(Integer, default=0)
    period_video_views: Mapped[int] = mapped_column(Integer, default=0)
    period_page_views: Mapped[int] = mapped_column(Integer, default=0)
    period_engagements: Mapped[int] = mapped_column(Integer, default=0)
    period_new_follows: Mapped[int] = mapped_column(Integer, default=0)
    daily_json: Mapped[dict] = mapped_column(JSON, default=dict)
    note: Mapped[str] = mapped_column(String(256), default="")
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)


class FacebookVideoInsight(Base):
    """Current per-video Facebook counters used by the dashboard leaderboard."""

    __tablename__ = "facebook_video_insights"
    __table_args__ = (
        UniqueConstraint("page_id", "video_id", name="uq_fb_page_video"),
    )

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    page_id: Mapped[str] = mapped_column(String(64), index=True)
    video_id: Mapped[str] = mapped_column(String(128), index=True)
    title: Mapped[str] = mapped_column(String(512), default="")
    description: Mapped[str] = mapped_column(Text, default="")
    permalink_url: Mapped[str] = mapped_column(Text, default="")
    created_time: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    length_seconds: Mapped[float] = mapped_column(Float, default=0.0)
    views: Mapped[int] = mapped_column(Integer, default=0)
    likes: Mapped[int] = mapped_column(Integer, default=0)
    comments: Mapped[int] = mapped_column(Integer, default=0)
    shares: Mapped[int] = mapped_column(Integer, default=0)
    play_count: Mapped[int] = mapped_column(Integer, default=0)
    avg_watch_ms: Mapped[int] = mapped_column(Integer, default=0)
    view_time_ms: Mapped[int] = mapped_column(Integer, default=0)
    fetched_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)

# ---------------------------------------------------------------------------
# Approval workflow tables (additive; created by create_all on first start).
# These are the source of truth for the Telegram / web approval state machine.
# ---------------------------------------------------------------------------


class WorkflowJob(Base):
    """Persistent movie -> clips -> approval -> publish job."""

    __tablename__ = "workflow_jobs"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    state: Mapped[str] = mapped_column(String(32), default="CREATED", index=True)
    source_id: Mapped[str] = mapped_column(String(32), default="")
    master_video_id: Mapped[str] = mapped_column(String(32), default="")
    movie_title: Mapped[str] = mapped_column(String(512), default="")
    platform: Mapped[str] = mapped_column(String(32), default="facebook")
    series_key: Mapped[str] = mapped_column(String(128), default="", index=True)
    full_url: Mapped[str] = mapped_column(Text, default="")
    payload: Mapped[dict] = mapped_column(JSON, default=dict)
    result: Mapped[dict] = mapped_column(JSON, default=dict)
    error: Mapped[str] = mapped_column(Text, default="")
    retry_count: Mapped[int] = mapped_column(Integer, default=0)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 onupdate=datetime.utcnow)


class ClipApproval(Base):
    """Per-clip approval state. clip_id is unique: one review row per clip."""

    __tablename__ = "clip_approvals"

    clip_id: Mapped[str] = mapped_column(String(32), primary_key=True)
    workflow_job_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    position: Mapped[int] = mapped_column(Integer, default=0)
    state: Mapped[str] = mapped_column(String(32), default="GENERATED", index=True)
    approved_by: Mapped[str] = mapped_column(String(64), default="")
    approved_at: Mapped[datetime | None] = mapped_column(DateTime, nullable=True)
    note: Mapped[str] = mapped_column(Text, default="")
    published_url: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 onupdate=datetime.utcnow)


class ClipSeries(Base):
    """Auto-incrementing part numbers per movie/series. No row is ever reused."""

    __tablename__ = "clip_series"
    __table_args__ = (UniqueConstraint("series_key", "part", name="uq_series_part"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    series_key: Mapped[str] = mapped_column(String(128), index=True)
    part: Mapped[int] = mapped_column(Integer)
    clip_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    full_url: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)


class SeriesState(Base):
    """Non-destructive overrides: reset numbering and/or lock auto-assignment."""

    __tablename__ = "series_states"

    series_key: Mapped[str] = mapped_column(String(128), primary_key=True)
    next_override: Mapped[int] = mapped_column(Integer, default=0)  # next part = max+1
    locked: Mapped[bool] = mapped_column(Boolean, default=False)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 onupdate=datetime.utcnow)


class PublishRecord(Base):
    """Duplicate-upload guard: one row per (clip, platform, account)."""

    __tablename__ = "publish_records"
    __table_args__ = (UniqueConstraint("clip_id", "platform", "account",
                                       name="uq_publish_target"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    clip_id: Mapped[str] = mapped_column(String(32), index=True)
    platform: Mapped[str] = mapped_column(String(32), index=True)
    account: Mapped[str] = mapped_column(String(128), default="default")
    external_post_id: Mapped[str] = mapped_column(String(256), default="")
    status: Mapped[str] = mapped_column(String(32), default="uploading", index=True)
    error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 onupdate=datetime.utcnow)


class TelegramUserState(Base):
    """Small conversation state for the control bot (idle/awaiting_movie/...)."""

    __tablename__ = "telegram_user_states"

    user_id: Mapped[str] = mapped_column(String(64), primary_key=True)
    state: Mapped[str] = mapped_column(String(64), default="idle")
    data: Mapped[dict] = mapped_column(JSON, default=dict)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 onupdate=datetime.utcnow)


class TelegramUpdate(Base):
    """Telegram update_id dedup so retried callbacks never double-publish."""

    __tablename__ = "telegram_updates"

    update_id: Mapped[int] = mapped_column(BigInteger, primary_key=True)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)

class MovieSequence(Base):
    """Resumable sequential movie cut progress (one row per user + series)."""

    __tablename__ = "movie_sequences"
    __table_args__ = (UniqueConstraint("user_id", "series_key",
                                       name="uq_movie_sequence"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    series_key: Mapped[str] = mapped_column(String(128), index=True)
    movie_title: Mapped[str] = mapped_column(String(512), default="")
    source_id: Mapped[str] = mapped_column(String(32), default="")
    full_url: Mapped[str] = mapped_column(Text, default="")
    duration: Mapped[float] = mapped_column(Float, default=0.0)
    clip_len: Mapped[float] = mapped_column(Float, default=0.0)
    next_start: Mapped[float] = mapped_column(Float, default=0.0)
    clips_done: Mapped[int] = mapped_column(Integer, default=0)
    status: Mapped[str] = mapped_column(String(32), default="in_progress")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 onupdate=datetime.utcnow)


class MoviePart(Base):
    """One 10-15 minute movie part and the reel promoted from it.

    Kept as its own table so progress survives restarts and the control bot
    can answer "how many parts uploaded / how many reels done" cheaply.
    """

    __tablename__ = "movie_parts"
    __table_args__ = (UniqueConstraint("workflow_job_id", "part",
                                       name="uq_movie_part"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    workflow_job_id: Mapped[str] = mapped_column(String(32), index=True)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    series_key: Mapped[str] = mapped_column(String(128), default="", index=True)
    part: Mapped[int] = mapped_column(Integer, default=0)
    long_clip_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    long_url: Mapped[str] = mapped_column(Text, default="")
    long_status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    long_error: Mapped[str] = mapped_column(Text, default="")
    reel_clip_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    reel_url: Mapped[str] = mapped_column(Text, default="")
    reel_status: Mapped[str] = mapped_column(String(32), default="pending", index=True)
    reel_error: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 onupdate=datetime.utcnow)


class ReelIdea(Base):
    """One generated AI-reel idea: the angle, title, hook and its status.

    Used for no-repeat memory (angle cooldown), the /reels history, and
    reject/approve feedback.  ``job_id`` is unique so a retry updates the same
    row instead of creating duplicates.
    """

    __tablename__ = "reel_ideas"
    __table_args__ = (UniqueConstraint("job_id", name="uq_reel_idea_job"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    job_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    clip_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    niche: Mapped[str] = mapped_column(String(128), default="")
    language: Mapped[str] = mapped_column(String(16), default="hi")
    pillar: Mapped[str] = mapped_column(String(32), default="", index=True)
    angle_id: Mapped[str] = mapped_column(String(128), default="", index=True)
    angle: Mapped[str] = mapped_column(Text, default="")
    archetype: Mapped[str] = mapped_column(String(32), default="")
    emotion: Mapped[str] = mapped_column(String(32), default="")
    audience: Mapped[str] = mapped_column(String(64), default="")
    title: Mapped[str] = mapped_column(String(512), default="")
    hook: Mapped[str] = mapped_column(Text, default="")
    provider: Mapped[str] = mapped_column(String(64), default="")
    status: Mapped[str] = mapped_column(String(32), default="generated", index=True)
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 onupdate=datetime.utcnow)


class ReelEvaluation(Base):
    """Quality evidence for one generated faceless reel.

    This is separate from ``reel_ideas`` so existing installations get the
    schema through ``create_all`` without an ALTER-table migration.
    """

    __tablename__ = "reel_evaluations"
    __table_args__ = (UniqueConstraint("job_id", name="uq_reel_evaluation_job"),)

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    user_id: Mapped[str] = mapped_column(String(64), default="local", index=True)
    job_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    clip_id: Mapped[str] = mapped_column(String(32), default="", index=True)
    quality_score: Mapped[float] = mapped_column(Float, default=0.0, index=True)
    hook_score: Mapped[float] = mapped_column(Float, default=0.0)
    rubric_json: Mapped[dict] = mapped_column(JSON, default=dict)
    candidates_json: Mapped[list] = mapped_column(JSON, default=list)
    hook_formula: Mapped[str] = mapped_column(String(64), default="", index=True)
    archetype: Mapped[str] = mapped_column(String(32), default="", index=True)
    provider: Mapped[str] = mapped_column(String(64), default="")
    prompt_version: Mapped[str] = mapped_column(String(64), default="")
    candidate_rank: Mapped[int] = mapped_column(Integer, default=1)
    rewritten: Mapped[bool] = mapped_column(Boolean, default=False)
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 index=True)
    updated_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow,
                                                 onupdate=datetime.utcnow)


class StateTransition(Base):
    """Append-only audit log for job/clip state changes."""

    __tablename__ = "state_transitions"

    id: Mapped[str] = mapped_column(String(32), primary_key=True, default=_uid)
    entity_type: Mapped[str] = mapped_column(String(32), index=True)  # job|clip
    entity_id: Mapped[str] = mapped_column(String(32), index=True)
    from_state: Mapped[str] = mapped_column(String(32), default="")
    to_state: Mapped[str] = mapped_column(String(32), default="")
    reason: Mapped[str] = mapped_column(Text, default="")
    created_at: Mapped[datetime] = mapped_column(DateTime, default=datetime.utcnow, index=True)
