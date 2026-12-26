"""Long-polling worker for the Telegram control bot.

Runs inside the FastAPI process (Render free: one service). Started only when
TELEGRAM_CONTROL_ENABLED, a token is present, and the scheduler is not skipped
(tests set SKIP_SCHEDULER=True).

Never logs the bot token: ControlBot sanitizes exceptions.
"""

import asyncio
import sys

from app.core.config import get_settings
from app.core.db import get_session_factory
from app.infrastructure.telegram.control_bot import ControlBot


def build_control_service(bot: ControlBot | None = None):
    from app.application.usecases.telegram_control import TelegramControlService

    s = get_settings()
    return TelegramControlService(bot or ControlBot(s.TELEGRAM_BOT_TOKEN),
                                  settings=s)


async def telegram_poll_loop(service=None) -> None:
    s = get_settings()
    if not (s.TELEGRAM_BOT_TOKEN and s.TELEGRAM_ADMIN_IDS):
        return
    service = service or build_control_service()
    bot = service._bot
    if not bot.configured:
        return
    await bot.delete_webhook()
    offset = 0
    factory = get_session_factory()
    while True:
        try:
            updates = await bot.get_updates(offset=offset, timeout=25)
            for update in updates:
                uid = int(update.get("update_id") or 0)
                if uid:
                    offset = max(offset, uid + 1)
                try:
                    async with factory() as db:
                        await service.handle_update(db, update)
                except Exception as exc:
                    # A single bad update must not kill the poller.
                    print(f"telegram update {uid} failed: "
                          f"{type(exc).__name__}: {str(exc)[:300]}",
                          file=sys.stderr, flush=True)
                    await asyncio.sleep(0.2)
        except asyncio.CancelledError:
            raise
        except Exception:
            await asyncio.sleep(3)


def start_telegram_control() -> asyncio.Task | None:
    s = get_settings()
    if s.SKIP_SCHEDULER or not s.TELEGRAM_CONTROL_ENABLED:
        return None
    if not (s.TELEGRAM_BOT_TOKEN and s.TELEGRAM_ADMIN_IDS):
        return None
    return asyncio.create_task(telegram_poll_loop(), name="telegram-control")
