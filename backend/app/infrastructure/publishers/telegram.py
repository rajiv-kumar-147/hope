"""Telegram channel publisher via Bot API sendVideo.

Docs: https://core.telegram.org/bots/api#sendvideo
Target: your own channel (TG_MOVIE_CHANNEL, bot must be admin).
Bot upload limit ~50MB — clips are cut for <25MB so this fits.
No token/channel -> honest error, never fake success.
"""

from app.infrastructure.movies.telegram_bot import BotApiClient
from app.infrastructure.publishers.base import BasePublisher, ClipPayload, build_caption


class TelegramUploader(BasePublisher):
    platform = "telegram"

    def __init__(self, token: str = "", channel: str = "") -> None:
        self._client = BotApiClient(token)
        self._channel = channel

    def _check_auth(self) -> None:
        if not self._client.configured:
            raise RuntimeError("telegram not configured (TELEGRAM_BOT_TOKEN)")
        if not self._channel:
            raise RuntimeError("telegram not configured (TG_MOVIE_CHANNEL target chat)")

    async def _do_upload(self, clip: ClipPayload, file_path: str) -> str:
        caption = build_caption(clip.title, clip.description, clip.hashtags)
        msg_id = await self._client.send_video(
            self._channel, file_path, caption,
            thumbnail_path=clip.thumbnail_path,
            thumbnail_url=clip.thumbnail_url)
        return str(msg_id)
