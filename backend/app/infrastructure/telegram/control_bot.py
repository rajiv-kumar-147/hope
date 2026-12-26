"""Minimal Telegram Bot API client for the control bot (long polling).

No extra dependency: httpx is already used by the project. The URL contains
the bot token, so every raised error is sanitized before it leaves this class.
"""

from pathlib import Path

import httpx


class ControlBot:
    def __init__(self, token: str = "") -> None:
        self._token = (token or "").strip()

    @property
    def configured(self) -> bool:
        return bool(self._token)

    @property
    def base(self) -> str:
        return f"https://api.telegram.org/bot{self._token}"

    def _clean(self, exc: Exception) -> str:
        return str(exc).replace(self._token, "***") if self._token else str(exc)

    async def call(self, method: str, timeout: float = 30,
                   **params) -> dict:
        if not self.configured:
            raise RuntimeError("TELEGRAM_BOT_TOKEN not configured")
        try:
            async with httpx.AsyncClient(timeout=timeout) as c:
                r = await c.post(f"{self.base}/{method}", json=params)
                data = r.json()
        except Exception as exc:
            raise RuntimeError(f"telegram {method} failed: {self._clean(exc)}") from None
        if not data.get("ok"):
            raise RuntimeError(f"telegram {method} failed: {str(data)[:300]}")
        return data.get("result")

    async def get_me(self) -> dict:
        return await self.call("getMe")

    async def delete_webhook(self) -> bool:
        try:
            return bool(await self.call("deleteWebhook",
                                        drop_pending_updates=False))
        except Exception:
            return False

    async def get_updates(self, offset: int = 0, timeout: int = 25,
                          limit: int = 50) -> list[dict]:
        try:
            async with httpx.AsyncClient(timeout=timeout + 15) as c:
                r = await c.post(
                    f"{self.base}/getUpdates",
                    json={"offset": offset, "timeout": timeout, "limit": limit,
                          "allowed_updates": ["message", "callback_query"]})
                data = r.json()
        except Exception as exc:
            raise RuntimeError(
                f"telegram getUpdates failed: {self._clean(exc)}") from None
        if not data.get("ok"):
            raise RuntimeError(f"telegram getUpdates failed: {str(data)[:300]}")
        return data.get("result") or []

    async def send_message(self, chat_id, text: str, reply_markup: dict | None = None,
                           parse_mode: str = "HTML") -> dict:
        params = {"chat_id": chat_id, "text": (text or "")[:4096],
                  "disable_web_page_preview": True}
        if parse_mode:
            params["parse_mode"] = parse_mode
        if reply_markup:
            params["reply_markup"] = reply_markup
        return await self.call("sendMessage", **params)

    async def send_video(self, chat_id, file_path: str, caption: str = "",
                         reply_markup: dict | None = None,
                         supports_streaming: bool = True) -> dict:
        if not self.configured:
            raise RuntimeError("TELEGRAM_BOT_TOKEN not configured")
        data = {"chat_id": str(chat_id), "caption": (caption or "")[:1024],
                "supports_streaming": "true" if supports_streaming else "false"}
        if reply_markup:
            import json

            data["reply_markup"] = json.dumps(reply_markup)
        try:
            async with httpx.AsyncClient(timeout=180) as c:
                with open(file_path, "rb") as fh:
                    r = await c.post(
                        f"{self.base}/sendVideo", data=data,
                        files={"video": (Path(file_path).name, fh, "video/mp4")})
                payload = r.json()
        except Exception as exc:
            raise RuntimeError(
                f"telegram sendVideo failed: {self._clean(exc)}") from None
        if not payload.get("ok"):
            raise RuntimeError(f"telegram sendVideo failed: {str(payload)[:300]}")
        return payload.get("result") or {}

    async def edit_message_text(self, chat_id, message_id: int, text: str,
                                reply_markup: dict | None = None) -> dict:
        params = {"chat_id": chat_id, "message_id": message_id,
                  "text": (text or "")[:4096], "disable_web_page_preview": True}
        if reply_markup is not None:
            params["reply_markup"] = reply_markup
        return await self.call("editMessageText", **params)

    async def answer_callback_query(self, callback_query_id: str,
                                    text: str = "") -> bool:
        try:
            await self.call("answerCallbackQuery", callback_query_id=callback_query_id,
                            text=(text or "")[:200])
            return True
        except Exception:
            return False

    async def send_chat_action(self, chat_id, action: str = "typing") -> bool:
        try:
            await self.call("sendChatAction", chat_id=chat_id, action=action)
            return True
        except Exception:
            return False
