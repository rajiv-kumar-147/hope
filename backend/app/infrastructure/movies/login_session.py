"""Generate a Telethon session string for the friend-bot flow.

Usage (one time, on your own machine):
    python -m app.infrastructure.movies.login_session
Then set TELEGRAM_SESSION_STRING in .env / Render env.

Requires: TG_API_ID + TG_API_HASH env vars. Login with your own account;
only use it with bots/channels you own or have rights to (§10).
"""

import asyncio
import os


async def _main() -> None:
    from telethon import TelegramClient
    from telethon.sessions import StringSession

    from app.core.config import get_settings

    s = get_settings()
    api_id = s.TG_API_ID or int(os.environ.get("TG_API_ID", "0") or 0)
    api_hash = s.TG_API_HASH or os.environ.get("TG_API_HASH", "")
    if not (api_id and api_hash):
        raise SystemExit("Set TG_API_ID and TG_API_HASH in .env or env vars first.")
    from pathlib import Path
    import re
    from app.core.config import PROJECT_ROOT

    async with TelegramClient(StringSession(), api_id, api_hash) as client:
        session_str = client.session.save()
        print("\n" + "=" * 50)
        print("SUCCESS! Logged in as:", (await client.get_me()).first_name)
        
        env_path = PROJECT_ROOT / ".env"
        if env_path.is_file():
            content = env_path.read_text(encoding="utf-8")
            if "TELEGRAM_SESSION_STRING=" in content:
                content = re.sub(r"TELEGRAM_SESSION_STRING=.*", f"TELEGRAM_SESSION_STRING={session_str}", content)
            else:
                content += f"\nTELEGRAM_SESSION_STRING={session_str}\n"
            env_path.write_text(content, encoding="utf-8")
            print(" -> TELEGRAM_SESSION_STRING saved directly to .env!")
        
        session_file = PROJECT_ROOT / "session.txt"
        session_file.write_text(session_str, encoding="utf-8")
        print(" -> Backup saved to session.txt")
        print("=" * 50 + "\n")


if __name__ == "__main__":
    asyncio.run(_main())
