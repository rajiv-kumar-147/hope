"""Own-bot file download via Telegram Bot API (free, no quota).

Bot API limit: ~20MB per file. Larger files use Telethon user session
(see telethon_big.py). Downloaded bytes stream to disk, then to Storage
(R2 or local) without whole-file RAM.
"""

from pathlib import Path

import anyio
import httpx


class BotApiClient:
    def __init__(self, token: str = "") -> None:
        self._token = token

    @property
    def configured(self) -> bool:
        return bool(self._token)

    @property
    def base(self) -> str:
        return f"https://api.telegram.org/bot{self._token}"

    @property
    def file_base(self) -> str:
        return f"https://api.telegram.org/file/bot{self._token}"

    async def get_file_path(self, file_id: str) -> str:
        async with httpx.AsyncClient(timeout=20) as c:
            r = await c.get(f"{self.base}/getFile", params={"file_id": file_id})
            r.raise_for_status()
            data = r.json()
            if not data.get("ok"):
                raise RuntimeError(f"Telegram getFile failed: {data}")
            return data["result"]["file_path"]

    async def download_to(self, file_id: str, dest: str, progress_cb=None) -> str:
        """Stream getFile download to dest path. Returns dest."""
        file_path = await self.get_file_path(file_id)
        url = f"{self.file_base}/{file_path}"
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c:
            async with c.stream("GET", url) as r:
                r.raise_for_status()
                total = int(r.headers.get("content-length", 0) or 0)
                done = 0
                async with await anyio.open_file(dest, "wb") as f:
                    async for chunk in r.aiter_bytes(1024 * 256):
                        await f.write(chunk)
                        done += len(chunk)
                        if progress_cb and total:
                            try:
                                progress_cb(int(done * 100 / total))
                            except Exception:
                                pass
        return dest

    async def send_message(self, chat_id: str, text: str) -> dict:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.post(f"{self.base}/sendMessage", json={"chat_id": chat_id, "text": text})
            r.raise_for_status()
            return r.json()

    async def send_video(self, chat_id: str, file_path: str, caption: str = "") -> int:
        """Upload a video file to a chat/channel. Returns message_id.

        Docs: https://core.telegram.org/bots/api#sendvideo
        Bot upload limit ~50MB; caption limit 1024 chars.
        """
        async with httpx.AsyncClient(timeout=120) as c:
            with open(file_path, "rb") as f:
                r = await c.post(
                    f"{self.base}/sendVideo",
                    data={"chat_id": chat_id,
                          "caption": (caption or "")[:1024],
                          "supports_streaming": "true"},
                    files={"video": (Path(file_path).name, f, "video/mp4")})
            r.raise_for_status()
            data = r.json()
        if not data.get("ok"):
            raise RuntimeError(f"Telegram sendVideo failed: {data}")
        return int(data["result"]["message_id"])


def build_bot_api() -> BotApiClient:
    from app.core.config import get_settings

    return BotApiClient(get_settings().TELEGRAM_BOT_TOKEN)
