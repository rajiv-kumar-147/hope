"""Shared DI: DB session + FREE-first singletons (cache/storage/adapters)."""

from collections.abc import AsyncIterator

from sqlalchemy.ext.asyncio import AsyncSession

from app.application.usecases.sources import SourcesUseCase
from app.application.usecases.telegram_fetch import ChannelFetchUseCase, FriendFetchUseCase
from app.application.usecases.trending import SearchCatalogUseCase, SearchTrendingUseCase
from app.application.usecases.prompts import PromptsUseCase
from app.application.usecases.videos import VideosUseCase
from app.application.usecases.clips import ClipsUseCase
from app.application.usecases.packaging import PackagingUseCase
from app.application.usecases.publish import PublishUseCase
from app.application.usecases.analytics import AnalyticsUseCase
from app.core.cache import build_cache
from app.core.config import get_settings
from app.core.db import get_session_factory
from app.core.storage import build_storage
from app.infrastructure.movies.tmdb import build_tmdb
from app.infrastructure.movies.youtube_trend import build_youtube
from app.infrastructure.llm.factory import build_enhancer
from app.infrastructure.generators.factory import build_video_factory


async def get_db() -> AsyncIterator[AsyncSession]:
    factory = get_session_factory()
    async with factory() as session:
        yield session


def get_trending_uc() -> SearchTrendingUseCase:
    return SearchTrendingUseCase(build_tmdb(), build_youtube(), build_cache())


def get_search_uc() -> SearchCatalogUseCase:
    return SearchCatalogUseCase(build_tmdb(), build_youtube())


def get_sources_uc() -> SourcesUseCase:
    return SourcesUseCase(build_storage())


def get_friend_uc() -> FriendFetchUseCase:
    return FriendFetchUseCase(build_storage(), get_settings().FRIEND_BOT_USERNAME)


def get_channel_uc() -> ChannelFetchUseCase:
    return ChannelFetchUseCase(build_storage())


def get_prompts_uc() -> PromptsUseCase:
    return PromptsUseCase(build_enhancer())


def get_videos_uc() -> VideosUseCase:
    return VideosUseCase(build_storage(), build_video_factory())


def get_clips_uc() -> ClipsUseCase:
    from app.infrastructure.clippers.factory import build_clipper_factory

    return ClipsUseCase(build_storage(), build_clipper_factory())


def get_packaging_uc() -> PackagingUseCase:
    from app.infrastructure.packaging.packager import build_packager

    return PackagingUseCase(build_packager())


def get_publish_uc() -> PublishUseCase:
    return PublishUseCase(build_storage())


def get_analytics_uc() -> AnalyticsUseCase:
    return AnalyticsUseCase()


def ok(data) -> dict:
    return {"success": True, "data": data, "error": None}


def fail(code: str, message: str) -> dict:
    return {"success": False, "data": None, "error": {"code": code, "message": message}}
