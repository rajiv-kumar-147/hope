"""Assemble a vertical reel from scene images + per-scene voiceovers.

Flow:
  1. Each image becomes a Ken-Burns segment whose duration matches its voice.
  2. Segments are concatenated (identical codecs).
  3. Scene narration is burned as ASS captions.
  4. Optional original music is mixed under the voice.

No new pip deps: ffmpeg/ffprobe are already required by the clip pipeline.
"""

import shutil
import subprocess
from pathlib import Path

from app.infrastructure.clippers.ffmpeg_clipper import (
    get_ffmpeg_bin, get_ffprobe_bin, probe_duration)
from app.infrastructure.subtitles.groq_whisper import build_ass


def _run(cmd: list[str], timeout: int = 600) -> bool:
    try:
        subprocess.run(cmd, capture_output=True, timeout=timeout, check=True)
        return True
    except Exception:
        return False


def _segment(ff: str, image: str, voice: str, dest: str, dur: float,
             w: int, h: int, fps: int, speed: float = 1.0) -> bool:
    speed = max(0.75, min(1.5, float(speed or 1.0)))
    frames = max(2, int(round(dur * fps)))
    base = (f"scale={w}:{h}:force_original_aspect_ratio=increase,"
            f"crop={w}:{h}")
    zoom = (f"zoompan=z='min(zoom+0.0012,1.10)':"
            f"x='iw/2-(iw/zoom/2)':y='ih/2-(ih/zoom/2)':"
            f"d={frames}:s={w}x{h}:fps={fps}")
    vf = (f"{base},{zoom},format=yuv420p,"
          f"fade=t=in:st=0:d=0.18,"
          f"fade=t=out:st={max(0.0, dur - 0.18):.2f}:d=0.18")
    tempo = "" if abs(speed - 1.0) < 1e-3 else f"atempo={speed:.3f},"
    # A small gain keeps phone speakers audible without clipping. The final
    # volume check below refuses to return a silent reel.
    af = (f"{tempo}volume=1.25,alimiter=limit=0.95,"
          f"apad=pad_dur=0.7,atrim=0:{dur:.2f},aresample=44100")
    cmd = [ff, "-y", "-loop", "1", "-t", f"{dur:.2f}", "-i", image,
           "-i", voice, "-filter_complex",
           f"[0:v]{vf}[v];[1:a]{af}[a]",
           "-map", "[v]", "-map", "[a]", "-t", f"{dur:.2f}",
           "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
           "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "128k",
           "-ar", "44100", "-movflags", "+faststart", dest]
    if _run(cmd):
        return Path(dest).is_file() and Path(dest).stat().st_size > 2048
    # Retry without zoompan (some ffmpeg builds dislike it on stills).
    vf2 = f"{base},format=yuv420p"
    cmd[cmd.index("-filter_complex") + 1] = f"[0:v]{vf2}[v];[1:a]{af}[a]"
    return _run(cmd) and Path(dest).stat().st_size > 2048


def assemble_reel(images: list[str], voices: list[str], captions: list[str],
                  dest: str, work_dir: str, music: str = "",
                  music_volume: float = 0.10, width: int = 720,
                  height: int = 1280, fps: int = 30,
                  font: str = "DejaVu Sans", outro_text: str = "",
                  speed: float = 1.0) -> dict:
    ff = get_ffmpeg_bin()
    if not ff:
        raise RuntimeError("ffmpeg is not installed on this machine")
    if len(images) != len(voices) or len(images) != len(captions):
        raise ValueError("images, voices and captions must have equal length")
    speed = max(0.75, min(1.5, float(speed or 1.0)))
    wd = Path(work_dir)
    wd.mkdir(parents=True, exist_ok=True)

    durations: list[float] = []
    seg_paths: list[str] = []
    for i, (img, voice) in enumerate(zip(images, voices)):
        voice_dur = probe_duration(voice, 5.0)
        dur = max(2.5, min(20.0, (voice_dur / speed) + 0.7))
        seg = str(wd / f"seg-{i + 1:02d}.mp4")
        if not _segment(ff, img, voice, seg, dur, width, height, fps, speed):
            raise RuntimeError(f"failed to render scene {i + 1}")
        durations.append(dur)
        seg_paths.append(seg)

    list_file = wd / "segments.txt"
    list_file.write_text("".join(f"file '{Path(p).name}'\n" for p in seg_paths),
                         encoding="utf-8")
    joined = str(wd / "joined.mp4")
    if not _run([ff, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
                 "-c", "copy", joined], timeout=300):
        # Fallback: re-encode the concat so codec quirks cannot break the reel.
        if not _run([ff, "-y", "-f", "concat", "-safe", "0", "-i", str(list_file),
                     "-c:v", "libx264", "-preset", "veryfast", "-crf", "24",
                     "-c:a", "aac", "-b:a", "128k", joined], timeout=600):
            raise RuntimeError("failed to concatenate scenes")

    total = sum(durations)
    timed: list[dict] = []
    cursor = 0.0
    for dur, text in zip(durations, captions):
        timed.append({"start": cursor, "end": cursor + dur, "text": text})
        cursor += dur
    ass = wd / "captions.ass"
    ass.write_text(build_ass(timed, width=width, height=height,
                             font=font, size=max(30, int(width * 0.055)),
                             split=False),
                   encoding="utf-8")

    from app.infrastructure.clippers.ffmpeg_clipper import burn_ass

    captioned = str(wd / "captioned.mp4")
    if not burn_ass(joined, str(ass), captioned, outro_text=outro_text):
        shutil.copyfile(joined, captioned)

    final = str(wd / "final.mp4")
    if music and music_volume > 0 and Path(music).is_file():
        tempo = "" if abs(speed - 1.0) < 1e-3 else f"atempo={speed:.3f},"
        mixed = _run([
            ff, "-y", "-i", captioned, "-stream_loop", "-1", "-i", music,
            "-filter_complex",
            f"[1:a]{tempo}volume={music_volume:.3f}[m];"
            f"[0:a][m]amix=inputs=2:duration=first:dropout_transition=2[a]",
            "-map", "0:v", "-map", "[a]", "-c:v", "copy",
            "-c:a", "aac", "-b:a", "160k", "-shortest", final], timeout=300)
        if not mixed:
            shutil.copyfile(captioned, final)
    else:
        shutil.copyfile(captioned, final)

    Path(dest).parent.mkdir(parents=True, exist_ok=True)
    shutil.copyfile(final, dest)
    _assert_audible(dest)
    return {"real": True, "duration": round(total, 2),
            "scenes": len(seg_paths), "width": width, "height": height,
            "fps": fps, "music": bool(music), "speed": speed}


def _has_audio_stream(path: str) -> bool:
    ffprobe = get_ffprobe_bin()
    if not ffprobe:
        return True  # volume check still runs below
    try:
        r = subprocess.run(
            [ffprobe, "-v", "error", "-select_streams", "a",
             "-show_entries", "stream=codec_type", "-of", "csv=p=0", path],
            capture_output=True, text=True, timeout=30)
        return "audio" in (r.stdout or "").lower()
    except Exception:
        return False


def _assert_audible(path: str) -> None:
    """Refuse to return a reel whose audio track is missing or silent."""
    from app.infrastructure.ai.tts import is_audible

    if not _has_audio_stream(path):
        raise RuntimeError(
            "reel render produced no audio stream; voice synthesis failed")
    if not is_audible(path):
        raise RuntimeError(
            "reel render produced a silent audio track; refusing to publish "
            "a mute reel (check the TTS provider/voice)")


def ffprobe_ok() -> bool:
    return get_ffprobe_bin() is not None
