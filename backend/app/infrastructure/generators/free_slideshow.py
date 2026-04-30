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


def _render_ffmpeg(image: str | None, duration: int, ratio: str, dest: str) -> bool:
    w, h = _HEIGHTS.get(ratio, (720, 1280))
    vf = f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},format=yuv420p"
    try:
        if image:
            cmd = ["ffmpeg", "-y", "-loop", "1", "-i", image,
                   "-t", str(duration), "-vf", vf,
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "28", dest]
        else:
            cmd = ["ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=0x1a1a2e:s={w}x{h}:d={duration}",
                   "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                   "-pix_fmt", "yuv420p", dest]
        subprocess.run(cmd, capture_output=True, timeout=60, check=True)
        return Path(dest).stat().st_size > 1024
    except Exception:
        return False


async def render(title: str, poster_url: str = "", duration: int = 10,
                ratio: str = "9:16", dest: str = "") -> dict:
    """Render to `dest`. Returns {"path", "real"} — real=True iff playable MP4."""
    duration = max(5, min(30, int(duration or 10)))
    if ratio not in _HEIGHTS:
        ratio = "9:16"
    tmp = dest or str(Path(tempfile.mkdtemp(prefix="hope_gen_")) / "master.mp4")
    if _ffmpeg_available():
        poster = None
        if poster_url:
            cand = str(Path(tempfile.gettempdir()) / f"hope_poster_{abs(hash(poster_url))}.jpg")
            poster = await _fetch_poster(poster_url, cand)
        if _render_ffmpeg(poster, duration, ratio, tmp):
            return {"path": tmp, "real": True, "renderer": "ffmpeg"}
    _write_stub_mp4(tmp, title)
    return {"path": tmp, "real": False, "renderer": "stub_no_ffmpeg"}
