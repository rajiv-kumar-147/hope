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
    duration_seconds: float = 0.0
    thumbnail_url: str = ""  # public thumbnail URL (http(s)) if available
    thumbnail_path: str = ""  # local thumbnail file for direct upload


def build_caption(title: str, description: str, hashtags: list[str]) -> str:
    tags = " ".join(f"#{t}" for t in hashtags if t)
    parts = [p for p in [title, description] if (p or "").strip()]
    text = "\n\n".join(parts)
    return f"{text}\n\n{tags}".strip() if tags else text


class BasePublisher:
    platform = "base"

    async def publish(self, clip: ClipPayload, file_path: str) -> str:
        """Returns external_post_id on real success, else raises."""
        self._check_auth()
        self._validate(clip, file_path)
        return await self._do_upload(clip, file_path)

    def _check_auth(self) -> None:
        raise NotImplementedError

    def _validate(self, clip: ClipPayload, file_path: str) -> None:
        if not (clip.title or "").strip():
            raise RuntimeError("clip not packaged: run POST /clips/{id}/package first")
        if not file_path:
            raise RuntimeError("clip file not resolvable")

    async def _do_upload(self, clip: ClipPayload, file_path: str) -> str:
        raise NotImplementedError
