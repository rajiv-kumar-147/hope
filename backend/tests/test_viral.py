"""Viral reel assets: energy window, hook overlay, two-line thumbnail."""

import asyncio
import subprocess
from pathlib import Path

from app.infrastructure.clippers import ffmpeg_clipper
from app.infrastructure.clippers.strategies import EnergyStrategy


def test_energy_strategy_picks_loudest_window(monkeypatch):
    def fake_volume(src, start, length):
        return -30.0 + (start / 10.0)  # louder toward the end of the part

    monkeypatch.setattr(ffmpeg_clipper, "window_mean_volume", fake_volume)
    wins = asyncio.run(
        EnergyStrategy().pick(750.0, 35.0, 1, source_path=__file__))
    assert len(wins) == 1
    # Latest sampled start wins, capped just before the end of the part.
    assert wins[0].start >= 660
    assert round(wins[0].end - wins[0].start, 2) == 35.0
    assert wins[0].label == "energy-hook"


def test_hook_overlay_and_two_line_thumbnail(tmp_path):
    ff = ffmpeg_clipper.get_ffmpeg_bin()
    if not ff:
        import pytest

        pytest.skip("ffmpeg not available")

    base = tmp_path / "base.mp4"
    subprocess.run([
        ff, "-y",
        "-f", "lavfi", "-i", "color=c=0x223344:s=720x1280:d=4:r=24",
        "-f", "lavfi", "-i", "sine=frequency=440:sample_rate=44100:duration=4",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "28",
        "-pix_fmt", "yuv420p", "-c:a", "aac", "-b:a", "96k",
        "-shortest", str(base),
    ], check=True, capture_output=True)

    hooked = tmp_path / "hooked.mp4"
    assert ffmpeg_clipper.add_hook_overlay(
        str(base), str(hooked), "PART 01 | WAIT FOR THE END", 2.4, "9:16")
    assert hooked.is_file() and hooked.stat().st_size > 2048
    assert abs(ffmpeg_clipper.probe_duration(str(hooked), 0) - 4.0) < 0.4

    def yellow_pixels(at: float) -> int:
        raw = subprocess.run(
            [ff, "-v", "error", "-ss", str(at), "-i", str(hooked),
             "-frames:v", "1", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
            capture_output=True, check=True).stdout
        return sum(
            1 for i in range(0, len(raw) - 3, 3)
            if raw[i] > 180 and raw[i + 1] > 180 and raw[i + 2] < 140)

    # Headline is burned over the opening seconds, then disappears.
    assert yellow_pixels(0.6) > 100
    assert yellow_pixels(3.0) < 20

    # Audio survives the hook pass; mute reels must never ship.
    from app.infrastructure.reels.ffmpeg_reel import _assert_audible

    _assert_audible(str(hooked))

    # End card joins a 24fps reel with a 30fps card without stretching the
    # video stream (old concat path produced more video than audio).
    carded = tmp_path / "carded.mp4"
    assert ffmpeg_clipper.append_end_card(
        str(hooked), str(carded),
        ["WATCH FULL VIDEO", "https://www.facebook.com/reel/123/",
         "LINK IN CAPTION"], 2.0, 720, 1280)
    assert abs(ffmpeg_clipper.probe_duration(str(carded), 0) - 6.0) < 0.5
    _assert_audible(str(carded))

    thumb = ffmpeg_clipper.grab_thumbnail(
        str(base), 1.5, str(tmp_path / "thumb.jpg"),
        "PART 01 | FULL VIDEO IN CAPTION", "9:16")
    assert thumb and Path(thumb).is_file()
    assert Path(thumb).stat().st_size > 1024
