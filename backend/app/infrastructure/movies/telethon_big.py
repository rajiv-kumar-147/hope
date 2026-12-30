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


async def download_bot_message_media(bot_username: str, message_id: int,
                                     dest_dir: str, progress_cb=None) -> ChannelFile:
    """Download the movie file attached to a message in the control-bot chat.

    The admin forwards/sends the movie directly to Hope's bot. Bot API
    downloads are capped at ~20MB, so the Telethon user session (same
    account) reads that message and downloads the media over MTProto.
    """
    import re

    client = build_client()
    await client.connect()
    try:
        entity = await client.get_entity(bot_username)
        msgs = await client.get_messages(entity, ids=[int(message_id)])
        msg = msgs[0] if isinstance(msgs, list) else msgs
        if msg is None:
            raise RuntimeError("Telegram message not found; please send the movie again.")
        f = getattr(msg, "file", None)
        if not f:
            raise RuntimeError("This Telegram message has no downloadable movie file.")
        raw_name = str(getattr(f, "name", None) or f"tg_movie_{message_id}.mp4")
        name = Path(raw_name).name
        name = re.sub(r"[^\w.\-() +\[\]]+", "_", name, flags=re.UNICODE).strip(" .")
        if not name:
            name = f"tg_movie_{message_id}.mp4"
        if not Path(name).suffix:
            name += ".mp4"
        Path(dest_dir).mkdir(parents=True, exist_ok=True)
        dest_file = Path(dest_dir) / name

        def _cb(done: int, total: int) -> None:
            if progress_cb and total:
                try:
                    res = progress_cb(done, total)
                    if asyncio.iscoroutine(res):
                        asyncio.create_task(res)
                except Exception:
                    pass

        path = await msg.download_media(file=str(dest_file), progress_callback=_cb)
        if not path:
            raise RuntimeError("Telegram did not return the movie file.")
        out = Path(str(path))
        if not out.is_file() or out.stat().st_size <= 0:
            raise RuntimeError("Downloaded movie file is empty.")
        dt = getattr(msg, "date", None)
        return ChannelFile(
            message_id=int(message_id),
            file_id="",
            file_name=out.name,
            mime=str(getattr(f, "mime_type", "") or ""),
            size=out.stat().st_size,
            date=int(dt.timestamp()) if dt else 0,
        )
    finally:
        await client.disconnect()


async def download_option(bot_username: str, option: FriendOption, dest_dir: str, progress_cb=None) -> ChannelFile:
    """Click/select the option, wait for the file message, download it."""
    from app.core.config import get_settings

    s = get_settings()
    client = build_client()
    await client.connect()
    try:
        entity = await client.get_entity(bot_username)
        before = await client.get_messages(entity, limit=1)
        after_id = before[0].id if before else 0

        if option.kind == "inline":
            parts = option.key.split(":", 2)
            idx = int(parts[1]) if len(parts) > 1 and parts[1].isdigit() else option.row
            query = parts[2] if len(parts) > 2 else ""
            inline_results = await client.inline_query(bot_username, query)
            if idx >= len(inline_results):
                raise RuntimeError("Inline option expired; please search again.")
            target_item = inline_results[idx]

            Path(dest_dir).mkdir(parents=True, exist_ok=True)
            doc = getattr(target_item, "document", None)
            fname = getattr(target_item, "title", "") or f"movie_{idx}.mp4"
            if not any(fname.lower().endswith(ext) for ext in (".mp4", ".mkv", ".webm", ".avi")):
                fname += ".mp4"
            fname = "".join(c if (c.isalnum() or c in "._-") else "_" for c in fname)
            dest_file = Path(dest_dir) / fname

            def _inline_cb(done: int, total: int) -> None:
                if progress_cb and total:
                    try:
                        res = progress_cb(done, total)
                        if asyncio.iscoroutine(res):
                            asyncio.create_task(res)
                    except Exception:
                        pass

            if doc:
                path = await client.download_media(doc, file=str(dest_file), progress_callback=_inline_cb)
            else:
                msg = await target_item.click(entity)
                path = await msg.download_media(file=str(dest_file), progress_callback=_inline_cb)

            size = Path(str(path)).stat().st_size if path else 0
            return ChannelFile(
                message_id=0,
                file_id="",
                file_name=Path(str(path)).name if path else fname,
                mime=getattr(doc, "mime_type", "video/mp4") if doc else "video/mp4",
                size=size,
                date=int(time.time()),
            )

        if option.kind == "button":
            msgs = await client.get_messages(entity, ids=[option.message_id])
            msg = msgs[0] if isinstance(msgs, list) else msgs
            if msg is None:
                raise RuntimeError("Original bot message expired; search again.")
            await msg.click(option.row, option.col)
        elif option.kind == "text":
            await client.send_message(entity, option.label)
        # kind == "file": file already in chat, no click needed.

        # Wait for incoming file message.
        deadline = time.time() + s.FRIEND_FILE_TIMEOUT
        target = None
        while time.time() < deadline:
            msgs = await client.get_messages(entity, min_id=after_id, limit=20)
            for m in reversed(msgs):
                f = getattr(m, "file", None)
                if f and getattr(f, "name", None):
                    # For button/text flows accept the newest file; for file kind accept same msg.
                    if option.kind == "file" and m.id != option.message_id:
                        continue
                    if option.kind != "file" and m.id <= after_id:
                        continue
                    target = m
                    break
            if target is not None:
                break
            await asyncio.sleep(2.0)
        if target is None:
            raise RuntimeError("Bot did not send the file in time.")

        Path(dest_dir).mkdir(parents=True, exist_ok=True)
        fname = getattr(target.file, "name", None) or f"tg_{target.id}.mp4"

        def _cb(done: int, total: int) -> None:
            if progress_cb and total:
                try:
                    res = progress_cb(done, total)
                    if asyncio.iscoroutine(res):
                        asyncio.create_task(res)
                except Exception:
                    pass

        path = await target.download_media(file=str(Path(dest_dir) / fname), progress_callback=_cb)
        size = Path(str(path)).stat().st_size if path else 0
        return ChannelFile(
            message_id=target.id,
            file_id="",
            file_name=Path(str(path)).name if path else fname,
            mime=getattr(target.file, "mime_type", "") or "",
            size=size,
            date=int(getattr(target, "date", 0).timestamp()) if getattr(target, "date", 0) else 0,
        )
    finally:
        await client.disconnect()
