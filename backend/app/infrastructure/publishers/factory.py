"""UploaderFactory — one file per platform, registered here (myidea.md §4.3)."""

from app.infrastructure.publishers.base import BasePublisher
from app.infrastructure.publishers.facebook import FacebookUploader
from app.infrastructure.publishers.instagram import InstagramUploader
from app.infrastructure.publishers.telegram import TelegramUploader
from app.infrastructure.publishers.tiktok import TiktokUploader
from app.infrastructure.publishers.youtube import YoutubeUploader

PLATFORMS = ("facebook", "instagram", "youtube", "tiktok", "telegram")


def create(platform: str) -> BasePublisher:
    from app.core.config import get_settings

    s = get_settings()
    name = (platform or "").lower()
    if name == "facebook":
        return FacebookUploader(
            s.FACEBOOK_PAGE_ID, s.FACEBOOK_PAGE_TOKEN,
            reels=getattr(s, "FACEBOOK_REELS", True),
            reels_fallback=getattr(s, "FACEBOOK_REELS_FALLBACK", False),
            long_video_seconds=getattr(
                s, "FACEBOOK_LONG_VIDEO_SECONDS", 90))
    if name == "instagram":
        return InstagramUploader(s.INSTAGRAM_USER_ID, s.INSTAGRAM_ACCESS_TOKEN)
    if name == "youtube":
        return YoutubeUploader(s.YOUTUBE_ACCESS_TOKEN)
    if name == "tiktok":
        return TiktokUploader(s.TIKTOK_ACCESS_TOKEN)
    if name == "telegram":
        return TelegramUploader(s.TELEGRAM_BOT_TOKEN, s.TG_MOVIE_CHANNEL)
    raise ValueError(f"unknown platform: {platform} (facebook|instagram|youtube|tiktok|telegram)")


def configured_map() -> dict:
    from app.core.config import get_settings

    s = get_settings()
    return {
        "facebook": bool(s.FACEBOOK_PAGE_ID and s.FACEBOOK_PAGE_TOKEN),
        "instagram": bool(s.INSTAGRAM_USER_ID and s.INSTAGRAM_ACCESS_TOKEN),
        "youtube": bool(s.YOUTUBE_ACCESS_TOKEN),
        "tiktok": bool(s.TIKTOK_ACCESS_TOKEN),
        "telegram": bool(s.TELEGRAM_BOT_TOKEN and s.TG_MOVIE_CHANNEL),
    }
