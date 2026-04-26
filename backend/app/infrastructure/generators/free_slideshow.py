"""FreeSlideshowGenerator (default, zero cost, no new deps).

Real path: system `ffmpeg` (Render/Docker has it) builds a 720p MP4
slideshow from the trend poster (or a solid color) for `duration` seconds.
Fallback: minimal ftyp-stub MP4 so the pipeline NEVER breaks on machines
without ffmpeg (status="stub_no_ffmpeg", honest + upgradeable).
"""

import shutil
import struct
import subprocess
import tempfile
from pathlib import Path

import httpx

_HEIGHTS = {"9:16": (720, 1280), "16:9": (1280, 720), "1:1": (720, 720)}


def _write_stub_mp4(dest: str, title: str = "") -> None:
    """Minimal ftyp box so the file is detectable as MP4 (not playable)."""
    ftyp = struct.pack(
        ">I4s4sI4s",
        24, b"ftyp", b"isom", 0, b"isom",
    )
    free_payload = ("Hope stub: " + (title or "ai video")[:60]).encode()[:96]
    free = struct.pack(">I4s", 8 + len(free_payload), b"free") + free_payload
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    with open(dest, "wb") as f:
        f.write(ftyp + free)


async def _fetch_poster(poster_url: str, dest: str) -> str | None:
    if not poster_url.startswith("http"):
        return None
    try:
        async with httpx.AsyncClient(timeout=20, follow_redirects=True) as c:
            async with c.stream("GET", poster_url) as r:
                r.raise_for_status()
                with open(dest, "wb") as f:
                    async for chunk in r.aiter_bytes(256 * 1024):
                        f.write(chunk)
        return dest if Path(dest).stat().st_size > 1024 else None
    except Exception:
        return None


def _ffmpeg_available() -> bool:
    return shutil.which("ffmpeg") is not None
