"""FFmpeg cutter, free-tier optimized (720p, 1 clip at a time, /tmp cleanup).

Real path: system ffmpeg/ffprobe cut + 9:16 crop + jpg thumbnail.
Fallback: byte-copy stub so the pipeline NEVER breaks without ffmpeg.
No new pip deps (stdlib + shutil/subprocess only).
"""

import glob
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

import httpx

MAX_INPUT_BYTES = 2 * 1024 * 1024 * 1024  # 2GB max movie size


def get_ffmpeg_bin() -> str | None:
    found = shutil.which("ffmpeg")
    if found:
        return found
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        pattern = os.path.join(local_app_data, "Microsoft", "WinGet", "Packages", "**", "bin", "ffmpeg.exe")
        matches = glob.glob(pattern, recursive=True)
        if matches and Path(matches[0]).is_file():
            bin_dir = str(Path(matches[0]).parent)
            if bin_dir not in os.environ.get("PATH", ""):
                os.environ["PATH"] = bin_dir + os.pathsep + os.environ.get("PATH", "")
            return matches[0]
    return None


def get_ffprobe_bin() -> str | None:
    found = shutil.which("ffprobe")
    if found:
        return found
    local_app_data = os.environ.get("LOCALAPPDATA", "")
    if local_app_data:
        pattern = os.path.join(local_app_data, "Microsoft", "WinGet", "Packages", "**", "bin", "ffprobe.exe")
        matches = glob.glob(pattern, recursive=True)
        if matches and Path(matches[0]).is_file():
            return matches[0]
    return None


def ffmpeg_available() -> bool:
    return get_ffmpeg_bin() is not None


def probe_duration(path: str, fallback: float) -> float:
    ffprobe = get_ffprobe_bin()
    if ffprobe:
        try:
            r = subprocess.run(
                [ffprobe, "-v", "error", "-show_entries", "format=duration",
                 "-of", "default=noprint_wrappers=1:nokey=1", path],
                capture_output=True, timeout=20, check=True, text=True)
            return max(1.0, float((r.stdout or "").strip()))
        except Exception:
            pass
    return max(1.0, float(fallback or 0))


async def resolve_source_to_file(s3_url: str, local_dir: str) -> str:
    """Map /media/<key> to local disk, or download http(s) (≤200MB) to tmp."""
    if (s3_url or "").startswith("/media/"):
        cand = str(Path(local_dir) / s3_url.split("/media/", 1)[1])
        if Path(cand).is_file():
            return cand
        raise RuntimeError("master file missing from local storage")
    if (s3_url or "").startswith("http"):
        dest = str(Path(tempfile.mkdtemp(prefix="hope_clip_src_")) / "master.mp4")
        async with httpx.AsyncClient(timeout=60, follow_redirects=True) as c:
            async with c.stream("GET", s3_url) as r:
                r.raise_for_status()
                size = 0
                with open(dest, "wb") as f:
                    async for chunk in r.aiter_bytes(512 * 1024):
                        size += len(chunk)
                        if size > MAX_INPUT_BYTES:
                            raise RuntimeError("source too large (max 2GB)")
                        f.write(chunk)
        return dest
    raise RuntimeError("unsupported master video url")
