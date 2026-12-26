"""FFmpeg cutter, free-tier optimized (720p, 1 clip at a time, /tmp cleanup).

Real path: system ffmpeg/ffprobe cut + 9:16 crop + jpg thumbnail.
Fallback: byte-copy stub so the pipeline NEVER breaks without ffmpeg.
No new pip deps (stdlib + shutil/subprocess only).
"""

import glob
import os
import re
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


_MEAN_DB_RE = re.compile(r"mean_volume:\s*(-?\d+(?:\.\d+)?)\s*dB")


def probe_size(path: str) -> tuple[int, int]:
    """(width, height) of the first video stream, or (0, 0) if unknown."""
    ffprobe = get_ffprobe_bin()
    if not ffprobe:
        return 0, 0
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "v:0",
             "-show_entries", "stream=width,height", "-of",
             "csv=s=x:p=0", path],
            capture_output=True, timeout=20, check=True, text=True)
        width, height = (r.stdout or "").strip().split("x")
        return max(1, int(width)), max(1, int(height))
    except Exception:
        return 0, 0


def window_mean_volume(src: str, start: float, length: float) -> float:
    """Mean loudness (dB) of one candidate window, for hook picking.

    Returns -99.0 when ffmpeg is missing or the window has no audio. Louder
    windows (closer to 0 dB) usually contain action, shouting, or music —
    the moments that hook a viewer in the first seconds.
    """
    ff = get_ffmpeg_bin()
    if not ff or not Path(src).is_file():
        return -99.0
    try:
        proc = subprocess.run(
            [ff, "-v", "info", "-ss", str(max(0.0, float(start))),
             "-t", str(max(1.0, float(length))), "-i", src, "-vn",
             "-af", "volumedetect", "-f", "null", "-"],
            capture_output=True, timeout=90, text=True)
    except Exception:
        return -99.0
    match = _MEAN_DB_RE.search(proc.stderr or "")
    return float(match.group(1)) if match else -99.0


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
            # 10-15 min movie parts run on one shared vCPU. "veryfast" can
            # sit right on the timeout edge, and the old fallback then
            # silently copied the whole movie as the "part". Ultrafast keeps
            # long parts inside the cap with the same visual quality at
            # crf 28.
            preset = "ultrafast" if length >= 120 else "veryfast"
            subprocess.run(
                [ff, "-y", "-ss", str(max(0.0, start)), "-t", str(length),
                 "-i", src, "-vf", scale_filter,
                 "-c:v", "libx264", "-preset", preset, "-crf", "28",
                 "-c:a", "aac", "-b:a", "96k", "-movflags", "+faststart", dest],
                capture_output=True,
                timeout=max(300, min(5400, int(float(length) * 3))),
                check=True)
            if Path(dest).stat().st_size > 1024:
                return {"real": True, "renderer": "ffmpeg"}
        except Exception as exc:
            if length >= 60:
                # Never ship the entire movie as a 10-15 min "part": the
                # silent copy fallback produced wrong windows and a 330 MB
                # upload whenever the slow encode timed out.
                raise RuntimeError(
                    f"clip cut failed for {length:.0f}s part: {exc}") from exc
    if length >= 60:
        raise RuntimeError("ffmpeg is unavailable for a long movie part")
    try:  # honest stub: copy source so downstream publish flow still works
        shutil.copyfile(src, dest)
        return {"real": False, "renderer": "stub_no_ffmpeg"}
    except Exception as exc:
        raise RuntimeError(f"clip cut failed: {exc}") from exc


def extract_audio(src: str, dest: str) -> bool:
    """Extract mono 16k audio (Whisper-friendly). Returns True on success."""
    ff = get_ffmpeg_bin()
    if not ff:
        return False
    try:
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        subprocess.run(
            [ff, "-y", "-i", src, "-vn", "-ac", "1", "-ar", "16000",
             "-b:a", "64k", dest],
            capture_output=True, timeout=60, check=True)
        return Path(dest).is_file() and Path(dest).stat().st_size > 1024
    except Exception:
        return False


def _dt_escape(text: str) -> str:
    return (text.replace("\\", "\\\\").replace("'", "\\'")
            .replace(":", "\\:").replace(",", "\\,")
            .replace("%", "\\%").replace("\n", " "))


def _wrap_cta(text: str, width: int = 34) -> list[str]:
    """Wrap a URL/label so drawtext never overflows the 9:16 frame."""
    text = " ".join((text or "").split())
    if len(text) <= width:
        return [text]
    out: list[str] = []
    while text:
        if len(text) <= width:
            out.append(text)
            break
        cut = text.rfind("/", 0, width + 1)
        if cut < width // 2:
            cut = text.rfind(" ", 0, width + 1)
        if cut < width // 2:
            cut = width
        out.append(text[:cut])
        text = text[cut:].lstrip(" ")
    return out[:4]


def append_end_card(video: str, dest: str, lines: list[str],
                    seconds: float = 3.0, width: int = 720,
                    height: int = 1280, fps: int = 30) -> bool:
    """Append a real end-card scene ("watch full" + link) to a reel.

    The card has its own silent AAC track so concatenation with a normal
    reel keeps both streams. Returns False instead of raising when ffmpeg
    cannot render the card; callers keep the original reel.
    """
    ff = get_ffmpeg_bin()
    if not ff or not Path(video).is_file():
        return False
    seconds = max(1.5, min(8.0, float(seconds or 3.0)))
    src = Path(video).resolve()
    work = Path(dest).resolve().parent
    work.mkdir(parents=True, exist_ok=True)
    card = work / "cta_card.mp4"
    base = src
    if src.parent != work:
        base = work / "cta_base.mp4"
        try:
            shutil.copyfile(src, base)
        except OSError:
            return False

    rendered: list[tuple[str, int, float]] = []
    heading = (lines[0] if lines else "WATCH FULL VIDEO").strip() or \
        "WATCH FULL VIDEO"
    rendered.append((heading[:40], max(34, int(width * 0.072)), 0.30))
    y = 0.42
    for line in lines[1:]:
        for part in _wrap_cta(str(line), 34):
            if part:
                rendered.append((part[:80], max(20, int(width * 0.039)), y))
                y += 0.075
        if y > 0.72:
            break
    texts = []
    for text, size, ypos in rendered[:8]:
        texts.append(
            "drawtext=text='" + _dt_escape(text) + "'"
            f":fontcolor=white:fontsize={size}"
            ":borderw=3:bordercolor=black"
            ":x=(w-text_w)/2"
            f":y=h*{ypos:.3f}")

    card_cmd = [
        ff, "-y", "-f", "lavfi",
        "-i", f"color=c=0x0f172a:s={width}x{height}:d={seconds:.2f}:r={fps}",
        "-f", "lavfi", "-i",
        "anullsrc=channel_layout=stereo:sample_rate=44100",
        "-t", f"{seconds:.2f}", "-vf", ",".join(texts),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
        "-shortest", "-movflags", "+faststart", str(card)]
    try:
        subprocess.run(card_cmd, capture_output=True, timeout=120, check=True)
    except Exception:
        return False

    list_file = work / "cta_concat.txt"
    list_file.write_text(
        f"file '{base.name}'\nfile '{card.name}'\n", encoding="utf-8")
    out = Path(dest).resolve()
    # Normalize both parts to one fps before joining. The concat demuxer
    # stretches timestamps when the reel and the card have different frame
    # rates (e.g. a 20fps clip + 30fps card produced 93s of video for 62s of
    # audio), so prefer the concat filter and keep the demuxer as fallback.
    filter_cmd = [
        ff, "-y", "-i", str(base), "-i", str(card),
        "-filter_complex",
        f"[0:v]fps={fps},setsar=1[v0];[1:v]fps={fps},setsar=1[v1];"
        "[v0][v1]concat=n=2:v=1:a=0[v];"
        "[0:a][1:a]concat=n=2:v=0:a=1[a]",
        "-map", "[v]", "-map", "[a]",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
        "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "128k", "-ar", "44100", "-ac", "2",
        "-movflags", "+faststart", str(out)]
    try:
        subprocess.run(filter_cmd, capture_output=True, timeout=300, check=True)
        if out.is_file() and out.stat().st_size > 2048:
            return True
    except Exception:
        pass
    concat_cmd = [
        ff, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
        "-pix_fmt", "yuv420p", "-r", str(fps),
        "-c:a", "aac", "-b:a", "128k",
        "-ar", "44100", "-ac", "2",
        "-movflags", "+faststart", str(out)]
    try:
        subprocess.run(concat_cmd, capture_output=True, timeout=300, check=True)
    except Exception:
        return False
    try:
        return out.is_file() and out.stat().st_size > 2048
    except OSError:
        return False


def add_hook_overlay(video: str, dest: str, text: str,
                     seconds: float = 2.4, ratio: str = "9:16",
                     font: str = "DejaVu Sans") -> bool:
    """Burn a bold 2-second hook over the opening frames of a reel.

    The overlay is only visible for the first ``seconds`` so it acts as the
    real first-frame thumbnail on Facebook/Instagram without covering the
    whole clip. ``text`` may use ``|`` to separate a big line from a smaller
    subline (e.g. ``PART 01 | WAIT FOR THE END``).
    """
    ff = get_ffmpeg_bin()
    if not ff or not Path(video).is_file():
        return False
    lines = [p.strip() for p in re.split(r"[|\n]+", text or "") if p.strip()]
    lines = lines[:2]
    if not lines:
        return False
    if ratio == "16:9":
        width, height = 1280, 720
    elif ratio == "1:1":
        width, height = 720, 720
    else:
        width, height = 720, 1280
    actual_w, actual_h = probe_size(video)
    if actual_w and actual_h:
        width, height = actual_w, actual_h
    seconds = max(0.8, min(6.0, float(seconds or 2.4)))
    big = max(18, int(width * 0.065))
    small = max(13, int(width * 0.042))
    y = int(height * 0.14)
    filters: list[str] = []
    for index, line in enumerate(lines):
        size = big if index == 0 else small
        color = "yellow" if index == 0 else "white"
        filters.append(
            "drawtext=text='" + _dt_escape(line[:60]) + "'"
            f":font='{font}'"
            f":fontcolor={color}:fontsize={size}"
            ":borderw=4:bordercolor=black"
            ":box=1:boxcolor=black@0.55:boxborderw=12"
            ":x=(w-text_w)/2"
            f":y={y}"
            f":enable='lte(t,{seconds:.2f})'")
        y += big + 18
    try:
        subprocess.run(
            [ff, "-y", "-i", video, "-vf", ",".join(filters),
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
             "-pix_fmt", "yuv420p", "-c:a", "copy",
             "-movflags", "+faststart", dest],
            capture_output=True, timeout=300, check=True)
        return Path(dest).is_file() and Path(dest).stat().st_size > 2048
    except Exception:
        return False


def burn_ass(video: str, ass_path: str, dest: str, outro_text: str = "",
             outro_seconds: float = 3.0) -> bool:
    """Burn an ASS subtitle file and optional end-card text into a video."""
    ff = get_ffmpeg_bin()
    ass = Path(ass_path)
    if not ff or not ass.is_file():
        return False
    vf = f"ass={ass.name}"
    if outro_text:
        dur = probe_duration(video, 1.0)
        start = max(0.0, dur - max(1.0, float(outro_seconds)))
        vf += (
            ",drawtext=text='" + _dt_escape(outro_text) + "'"
            ":fontcolor=white:fontsize=40:borderw=4:bordercolor=black"
            ":box=1:boxcolor=black@0.75:boxborderw=14"
            ":x=(w-text_w)/2:y=h*0.78"
            f":enable='gte(t,{start:.2f})'"
        )
    try:
        Path(dest).parent.mkdir(parents=True, exist_ok=True)
        # Run from the ASS directory so the filter path stays simple/escaped-safe.
        subprocess.run(
            [ff, "-y", "-i", str(Path(video).resolve()),
             "-vf", vf,
             "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
             "-c:a", "copy", "-movflags", "+faststart", str(Path(dest).resolve())],
            capture_output=True, timeout=240, check=True, cwd=str(ass.parent))
        return Path(dest).is_file() and Path(dest).stat().st_size > 1024
    except Exception:
        return False


def grab_thumbnail(src: str, at: float, dest: str, overlay_text: str = "", ratio: str = "9:16", style: str = "yellow_outline", font: str = "DejaVu Sans") -> str | None:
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
            # "PART 01 | FULL VIDEO IN CAPTION" -> big headline + subline.
            parts = [p.strip() for p in str(overlay_text).split("|")
                     if p.strip()][:2]
            if ratio == "16:9":
                line1_y = "h*0.62"
            elif ratio == "1:1":
                line1_y = "h*0.55"
            else:
                line1_y = "h*0.32"
            for index, raw_part in enumerate(parts):
                clean_text = "".join(
                    c for c in raw_part
                    if c.isalnum() or c in " !?.,-_'#").strip()[:65]
                safe_text = (clean_text.replace("'", "\\'")
                             .replace(":", "\\:"))
                if not safe_text:
                    continue
                size = (font_size if index == 0
                        else max(24, int(font_size * 0.62)))
                y_expr = (line1_y if index == 0
                          else f"({line1_y})+{font_size + 22}")
                if style == "red_badge":
                    vf += (f",drawtext=text='{safe_text}':font='{font}'"
                           f":fontcolor=white"
                           f":fontsize={size}:x=(w-text_w)/2:y={y_expr}"
                           ":borderw=4:bordercolor=black:box=1"
                           ":boxcolor=red@0.85:boxborderw=14")
                elif style == "white_shadow":
                    vf += (f",drawtext=text='{safe_text}':font='{font}'"
                           f":fontcolor=white"
                           f":fontsize={size}:x=(w-text_w)/2:y={y_expr}"
                           ":borderw=5:bordercolor=black:box=1"
                           ":boxcolor=black@0.65:boxborderw=12")
                else:  # High-CTR electric yellow with black outline/dark box
                    vf += (f",drawtext=text='{safe_text}':font='{font}'"
                           f":fontcolor=yellow"
                           f":fontsize={size}:x=(w-text_w)/2:y={y_expr}"
                           ":borderw=5:bordercolor=black:box=1"
                           ":boxcolor=black@0.65:boxborderw=12")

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
