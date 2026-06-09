"""YouTube Shorts upload via Data API v3 (videos.insert).

Docs: https://developers.google.com/youtube/v3/docs/videos/insert
Direct upload uses uploadType=multipart with a multipart/RELATED body
(metadata JSON first, video bytes second) — plain multipart/form-data is
rejected, so the body is built manually. Scope: youtube.upload.
NOTE: unverified API projects (created after 28 Jul 2020) are restricted
to private uploads until audited — the API still returns a video id.
Needs YOUTUBE_ACCESS_TOKEN (OAuth). No token -> honest error.
"""

import uuid

import httpx

from app.infrastructure.publishers.base import BasePublisher, ClipPayload, build_caption


def build_multipart_related(metadata: dict, video_bytes: bytes) -> tuple[bytes, str]:
    """Build a multipart/related body. Returns (body, content_type)."""
    import json

    boundary = f"hope{uuid.uuid4().hex}"
    body = (
        f'--{boundary}\r\nContent-Type: application/json; charset=UTF-8\r\n\r\n'
        .encode() + json.dumps(metadata).encode() +
        f'\r\n--{boundary}\r\nContent-Type: video/mp4\r\n\r\n'.encode() +
        video_bytes + f'\r\n--{boundary}--\r\n'.encode()
    )
    return body, f'multipart/related; boundary="{boundary}"'


class YoutubeUploader(BasePublisher):
    platform = "youtube"

    def __init__(self, token: str = "") -> None:
        self._token = token

    def _check_auth(self) -> None:
        if not self._token:
            raise RuntimeError("youtube not configured (YOUTUBE_ACCESS_TOKEN)")

    async def _do_upload(self, clip: ClipPayload, file_path: str) -> str:
        caption = build_caption(clip.title, clip.description, clip.hashtags)
        meta = {"snippet": {"title": (clip.title[:100] or "Untitled"),
                            "description": caption[:5000],
                            "categoryId": "22"},
                "status": {"privacyStatus": "public",
                           "madeForKids": False,
                           "selfDeclaredMadeForKids": False}}

        with open(file_path, "rb") as f:
            video_bytes = f.read()
        body, content_type = build_multipart_related(meta, video_bytes)
        async with httpx.AsyncClient(timeout=120) as c:
            r = await c.post(
                "https://www.googleapis.com/upload/youtube/v3/videos",
                headers={"Authorization": f"Bearer {self._token}",
                         "Content-Type": content_type,
                         "Content-Length": str(len(body))},
                params={"uploadType": "multipart", "part": "snippet,status"},
                content=body)
            r.raise_for_status()
            vid = r.json().get("id", "")
        if not vid:
            raise RuntimeError("youtube upload unclear")
        return str(vid)
