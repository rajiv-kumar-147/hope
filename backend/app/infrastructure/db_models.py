"""SQLAlchemy models. Mirrors myidea.md §7 (Week 1 subset)."""

import uuid
from datetime import datetime

from sqlalchemy import JSON, Boolean, DateTime, Float, Integer, String, Text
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
    """Trend→prompt builder rows (myidea.md §5 Module 3)."""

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
    """Viral clips cut from a master video (myidea.md §5 Module 4)."""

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
    """Publish queue rows (myidea.md §5 Module 6). Never double-post:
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
    """Per-post metric snapshots (myidea.md §5 Module 7). One row per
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
