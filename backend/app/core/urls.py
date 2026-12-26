"""Small URL/caption helpers shared by reel and Telegram pipelines."""

from __future__ import annotations


def absolute_url(url: str) -> str:
    """Turn a Facebook-relative post URL into a clickable absolute URL."""
    value = (url or "").strip()
    if value.startswith("/"):
        return "https://www.facebook.com" + value
    return value


def watch_full_lines(url: str) -> list[str]:
    """End-card lines: heading, full-video URL, and a caption hint."""
    full = absolute_url(url)
    if not full:
        return ["WATCH FULL VIDEO", "LINK IN CAPTION"]
    return ["WATCH FULL VIDEO", full, "LINK IN CAPTION"]
