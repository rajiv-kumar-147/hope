"""TikTok video upload via Content Posting API v2 (FILE_UPLOAD, inbox flow).

Docs: https://developers.tiktok.com/docs/en/content-posting-api-reference-upload-video
Needs TIKTOK_ACCESS_TOKEN with video.upload scope (inbox upload lands in
the user's inbox to finish in the TikTok app — Direct Post needs
video.publish scope + audit instead).
No token -> honest error, never fake success.
"""

import httpx

from app.infrastructure.publishers.base import BasePublisher, ClipPayload, build_caption

_INIT_URL = "https://open.tiktokapis.com/v2/post/publish/inbox/video/init/"


class TiktokUploader(BasePublisher):
    platform = "tiktok"

    def __init__(self, token: str = "") -> None:
        self._token = token

    def _check_auth(self) -> None:
        if not self._token:
            raise RuntimeError("tiktok not configured (TIKTOK_ACCESS_TOKEN)")

    async def _do_upload(self, clip: ClipPayload, file_path: str) -> str:
        from pathlib import Path

        caption = build_caption(clip.title, clip.description, clip.hashtags)[:2200]
        size = Path(file_path).stat().st_size
        headers = {"Authorization": f"Bearer {self._token}",
                   "Content-Type": "application/json; charset=UTF-8"}
        async with httpx.AsyncClient(timeout=60) as c:
            init = await c.post(
                _INIT_URL,
                headers=headers,
                json={"post_info": {"title": caption, "privacy_level": "SELF_ONLY"},
                      "source_info": {"source": "FILE_UPLOAD",
                                      "video_size": size,
                                      "chunk_size": size,
                                      "total_chunk_count": 1}})
            init.raise_for_status()
            init_body = init.json()
            # TikTok returns HTTP 200 even on logic errors -> check error.code.
            if init_body.get("error", {}).get("code") != "ok":
                raise RuntimeError(f"tiktok init rejected: {str(init_body)[:300]}")
            data = init_body.get("data", {})
            put_url = data.get("upload_url", "")
            publish_id = data.get("publish_id", "")
            if not (put_url and publish_id):
                raise RuntimeError(f"tiktok init unclear: {str(data)[:200]}")
            with open(file_path, "rb") as f:
                put = await c.put(
                    put_url,
                    headers={"Content-Type": "video/mp4",
                             "Content-Length": str(size),
                             "Content-Range": f"bytes 0-{size - 1}/{size}"},
                    content=f.read())
                put.raise_for_status()
        return str(publish_id)
