"""BasePublisher — Template Method (myidea.md §4.3).

publish() defines the steps: auth -> validate -> upload -> confirm.
Subclasses override only _check_auth() and _do_upload().
NEVER fakes success: done requires a real 2xx from the platform.
"""

from dataclasses import dataclass


@dataclass
class ClipPayload:
    clip_id: str
    title: str
    description: str
    hashtags: list[str]
    video_url: str  # /media/... local or http(s)


def build_caption(title: str, description: str, hashtags: list[str]) -> str:
    tags = " ".join(f"#{t}" for t in hashtags if t)
    parts = [p for p in [title, description] if (p or "").strip()]
    text = "\n\n".join(parts)
    return f"{text}\n\n{tags}".strip() if tags else text
