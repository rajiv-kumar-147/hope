"""Friend-bot fetch via Telethon user session (free, up to 2GB/file).

Flow (myidea.md §2 A1b):
1. User session (already logged in) sends the movie query to @FriendsMovieBot.
2. Bot replies with a burst: buttons (one per quality/lang) and/or text lines
   and/or direct files. We collect everything for FRIEND_IDLE_GAP seconds
   of silence, then return selectable FriendOption list.
3. User picks an option -> we click the button (or use the file message)
   -> bot sends the file -> we download it with progress to disk.
4. File is stored via Storage (R2/local) and telegram file_id cached in DB.

Requires: TG_API_ID / TG_API_HASH / TELEGRAM_SESSION_STRING /
FRIEND_BOT_USERNAME. All free from https://my.telegram.org.

Legal: only fetch content you own or have rights to (see myidea.md §10).
"""

import asyncio
import time
from dataclasses import dataclass
from pathlib import Path

from app.domain.entities import ChannelFile, FriendOption


@dataclass
class FetchResult:
    options: list[FriendOption]
    note: str = ""


def _label_for_button(text: str, row: int, col: int) -> str:
    t = (text or "").strip()
    return t or f"Option {row + 1}-{col + 1}"


def build_client():
    """Create Telethon client from session string. Raises if unconfigured."""
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    from app.core.config import get_settings

    s = get_settings()
    if not (s.TG_API_ID and s.TG_API_HASH and s.TELEGRAM_SESSION_STRING):
        raise RuntimeError("Telegram user session not configured (TG_API_ID/HASH/SESSION)")
    return TelegramClient(StringSession(s.TELEGRAM_SESSION_STRING), s.TG_API_ID, s.TG_API_HASH)
