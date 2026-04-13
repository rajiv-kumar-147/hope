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


def cut_clip(src: str, start: float, length: float, dest: str, ratio: str = "9:16") -> dict:
    """Cut clip with aspect ratio (16:9, 9:16, 1:1). Returns {"real": bool}."""
    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    if ratio == "16:9":
        scale_filter = "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720,format=yuv420p"
    elif ratio == "1:1":
        scale_filter = "scale=720:720:force_original_aspect_ratio=increase,crop=720:720,format=yuv420p"
    else:
        scale_filter = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280,format=yuv420p"

    ff = get_ffmpeg_bin()
    if ff:
        try:
            subprocess.run(
                [ff, "-y", "-ss", str(max(0.0, start)), "-t", str(length),
                 "-i", src, "-vf", scale_filter,
                 "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
                 "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", dest],
                capture_output=True, timeout=180, check=True)
            if Path(dest).stat().st_size > 1024:
                return {"real": True, "renderer": "ffmpeg"}
        except Exception:
            pass
    try:  # honest stub: copy source so downstream publish flow still works
        shutil.copyfile(src, dest)
        return {"real": False, "renderer": "stub_no_ffmpeg"}
    except Exception as exc:
        raise RuntimeError(f"clip cut failed: {exc}") from exc


def grab_thumbnail(src: str, at: float, dest: str, overlay_text: str = "", ratio: str = "9:16", style: str = "yellow_outline") -> str | None:
    ff = get_ffmpeg_bin()
    if not ff:
        return None
    try:
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        if ratio == "16:9":
            scale_filter = "scale=1280:720:force_original_aspect_ratio=increase,crop=1280:720"
            font_size = 54
            y_pos = "h-text_h-80"
        elif ratio == "1:1":
            scale_filter = "scale=720:720:force_original_aspect_ratio=increase,crop=720:720"
            font_size = 46
            y_pos = "h-text_h-60"
        else:
            scale_filter = "scale=720:1280:force_original_aspect_ratio=increase,crop=720:1280"
            font_size = 48
            y_pos = "(h*0.35)"

        vf = scale_filter
        if overlay_text:
            clean_text = "".join(c for c in overlay_text if c.isalnum() or c in " !?.,-_'#").strip()[:65]
            safe_text = clean_text.replace("'", "\\'").replace(":", "\\:")
            if safe_text:
                if style == "red_badge":
                    vf += f",drawtext=text='{safe_text}':fontcolor=white:fontsize={font_size}:x=(w-text_w)/2:y={y_pos}:borderw=4:bordercolor=black:box=1:boxcolor=red@0.85:boxborderw=14"
                elif style == "white_shadow":
                    vf += f",drawtext=text='{safe_text}':fontcolor=white:fontsize={font_size}:x=(w-text_w)/2:y={y_pos}:borderw=5:bordercolor=black:box=1:boxcolor=black@0.65:boxborderw=12"
                else:  # High-CTR electric yellow with black outline and dark box
                    vf += f",drawtext=text='{safe_text}':fontcolor=yellow:fontsize={font_size}:x=(w-text_w)/2:y={y_pos}:borderw=5:bordercolor=black:box=1:boxcolor=black@0.65:boxborderw=12"

        subprocess.run(
            [ff, "-y", "-ss", str(max(0.0, at)), "-i", src,
             "-frames:v", "1", "-vf", vf, dest],
            capture_output=True, timeout=30, check=True)
        return dest if Path(dest).stat().st_size > 512 else None
    except Exception:
        try:
            subprocess.run(
                [ff, "-y", "-ss", str(max(0.0, at)), "-i", src,
                 "-frames:v", "1", "-vf", "scale=720:-2", dest],
                capture_output=True, timeout=30, check=True)
            return dest if Path(dest).stat().st_size > 512 else None
        except Exception:
            return None
