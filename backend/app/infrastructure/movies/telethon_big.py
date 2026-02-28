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


async def fetch_options(bot_username: str, query: str, timeout: int = 25, idle_gap: int = 6) -> FetchResult:
    """Send query to friend bot, collect reply burst into options."""
    client = build_client()
    from app.core.config import get_settings

    s = get_settings()
    timeout = timeout or s.FRIEND_REPLY_TIMEOUT
    idle_gap = idle_gap or s.FRIEND_IDLE_GAP

    await client.connect()
    try:
        # 1. Try instant inline query search first (instant response, direct document metadata)
        try:
            inline_results = await client.inline_query(bot_username, query)
            if inline_results:
                options = []
                for i, r in enumerate(inline_results):
                    title = (getattr(r, "title", "") or f"Result {i+1}").strip()
                    desc = (getattr(r, "description", "") or "").replace("\n", " · ").strip()
                    label = f"{title} [{desc}]" if desc else title
                    options.append(
                        FriendOption(
                            key=f"inline:{i}:{query}",
                            label=label[:150],
                            kind="inline",
                            message_id=0,
                            row=i,
                            col=0,
                        )
                    )
                if options:
                    return FetchResult(
                        options=options,
                        note=f"Found {len(options)} movies via instant inline search"
                    )
        except Exception:
            pass  # Fall back to standard chat messaging below

        entity = await client.get_entity(bot_username)
        # Mark burst start via current last message id.
        history = await client.get_messages(entity, limit=1)
        after_id = history[0].id if history else 0
        await client.send_message(entity, query)

        deadline = time.time() + timeout
        last_arrival = time.time()
        collected = []
        while time.time() < deadline:
            msgs = await client.get_messages(entity, min_id=after_id, limit=20)
            fresh = [m for m in reversed(msgs) if m.id > after_id]
            if fresh:
                collected.extend(fresh)
                after_id = max(m.id for m in fresh)
                last_arrival = time.time()
            elif collected and (time.time() - last_arrival) >= idle_gap:
                break
            await asyncio.sleep(1.0)

        options: list[FriendOption] = []
        for m in collected:
            # Direct file attached -> instant option.
            if getattr(m, "file", None) and getattr(m.file, "name", None):
                options.append(
                    FriendOption(
                        key=f"{m.id}:file",
                        label=m.file.name or f"File {m.id}",
                        kind="file",
                        message_id=m.id,
                    )
                )
                continue
            # Inline buttons -> one option per button.
            buttons = getattr(m, "buttons", None)
            if buttons:
                for ri, row in enumerate(buttons):
                    for ci, btn in enumerate(row):
                        options.append(
                            FriendOption(
                                key=f"{m.id}:{ri}:{ci}",
                                label=_label_for_button(getattr(btn, "text", ""), ri, ci),
                                kind="button",
                                message_id=m.id,
                                row=ri,
                                col=ci,
                            )
                        )
                continue
            # Plain text lines -> selectable lines.
            text = (getattr(m, "message", None) or getattr(m, "text", None) or "").strip()
            if text:
                for i, line in enumerate(text.splitlines()[:15]):
                    line = line.strip()
                    if line:
                        options.append(
                            FriendOption(
                                key=f"{m.id}:line:{i}",
                                label=line[:120],
                                kind="text",
                                message_id=m.id,
                                line=i,
                            )
                        )
        note = "" if options else "Bot did not reply in time. Try again or check bot username."
        return FetchResult(options=options, note=note)
    finally:
        await client.disconnect()
