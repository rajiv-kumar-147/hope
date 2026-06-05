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
