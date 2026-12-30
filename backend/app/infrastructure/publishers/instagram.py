"""Instagram Reels upload via Graph API (2-step: container -> publish).

Docs: https://developers.facebook.com/docs/instagram-platform/content-publishing
Requires a PUBLIC http(s) video_url (Meta fetches it) + IG professional
account id + token. Statuses: IN_PROGRESS / FINISHED / ERROR / EXPIRED.
Local /media URLs are rejected with a clear message, never fake success.
"""

import asyncio

import httpx

from app.infrastructure.publishers.base import BasePublisher, ClipPayload, build_caption

_GRAPH_VERSION = "v26.0"
_GRAPH_HOST = "https://graph.facebook.com"


class InstagramUploader(BasePublisher):
    platform = "instagram"

    def __init__(self, user_id: str = "", token: str = "") -> None:
        self._user = user_id
        self._token = token

    def _check_auth(self) -> None:
        if not (self._user and self._token):
            raise RuntimeError("instagram not configured (INSTAGRAM_USER_ID/TOKEN)")

    def _validate(self, clip: ClipPayload, file_path: str) -> None:
        super()._validate(clip, file_path)
        if not clip.video_url.startswith("http"):
            raise RuntimeError(
                "instagram needs a public video URL "
                "(set R2_PUBLIC_BASE_URL so clips upload to R2)")

    async def _do_upload(self, clip: ClipPayload, file_path: str) -> str:
        caption = build_caption(clip.title, clip.description, clip.hashtags)
        data = {"access_token": self._token, "media_type": "REELS",
                "video_url": clip.video_url, "caption": caption}
        if clip.thumbnail_url.startswith("http"):
            data["cover_url"] = clip.thumbnail_url
        async with httpx.AsyncClient(timeout=30) as c:
            r = await c.post(
                f"{_GRAPH_HOST}/{_GRAPH_VERSION}/{self._user}/media",
                data=data)
            r.raise_for_status()
            creation_id = r.json().get("id", "")
            if not creation_id:
                raise RuntimeError("instagram container creation failed")
            status = "IN_PROGRESS"
            for _ in range(10):  # wait for Meta to fetch the video
                await asyncio.sleep(6)
                s = await c.get(
                    f"{_GRAPH_HOST}/{_GRAPH_VERSION}/{creation_id}",
                    params={"access_token": self._token, "fields": "status_code"})
                s.raise_for_status()
                status = s.json().get("status_code", "")
                if status == "FINISHED":
                    break
                if status in ("ERROR", "EXPIRED"):
                    raise RuntimeError(
                        f"instagram container {status.lower()}: "
                        "Meta could not fetch the video (check public URL)")
            if status != "FINISHED":
                raise RuntimeError(
                    "instagram container not ready after 60s; retry later")
            p = await c.post(
                f"{_GRAPH_HOST}/{_GRAPH_VERSION}/{self._user}/media_publish",
                data={"access_token": self._token, "creation_id": creation_id})
            p.raise_for_status()
            media_id = p.json().get("id", "")
        if not media_id:
            raise RuntimeError("instagram publish unclear")
        return str(media_id)
