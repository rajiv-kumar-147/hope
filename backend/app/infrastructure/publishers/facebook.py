"""Facebook Page video upload via Graph API.

Docs: https://developers.facebook.com/docs/graph-api/reference/page/videos
Video uploads go to the graph-video.facebook.com host
(POST /{page-id}/videos, params: file_url|source + title + description).
Local /media files aren't publicly reachable, so file_url needs a public
video_url (R2_PUBLIC_BASE_URL); otherwise the file is posted as `source`.
Needs a Page token (CREATE_CONTENT task + pages_manage_posts etc.).
Anything unconfigured -> honest error, never fake success.
"""

import httpx

from app.infrastructure.publishers.base import BasePublisher, ClipPayload, build_caption

_GRAPH_VERSION = "v26.0"
_VIDEO_HOST = "https://graph-video.facebook.com"


class FacebookUploader(BasePublisher):
    platform = "facebook"

    def __init__(self, page_id: str = "", token: str = "") -> None:
        self._page = page_id
        self._token = token

    def _check_auth(self) -> None:
        if not (self._page and self._token):
            raise RuntimeError("facebook not configured (FACEBOOK_PAGE_ID/TOKEN)")

    async def _do_upload(self, clip: ClipPayload, file_path: str) -> str:
        caption = build_caption(clip.title, clip.description, clip.hashtags)
        url = f"{_VIDEO_HOST}/{_GRAPH_VERSION}/{self._page}/videos"
        async with httpx.AsyncClient(timeout=60) as c:
            if clip.video_url.startswith("http"):
                r = await c.post(
                    url,
                    data={"access_token": self._token, "file_url": clip.video_url,
                          "title": (clip.title or "Untitled")[:200],
                          "description": caption})
            else:
                with open(file_path, "rb") as f:
                    r = await c.post(
                        url,
                        data={"access_token": self._token,
                              "title": (clip.title or "Untitled")[:200],
                              "description": caption},
                        files={"source": ("clip.mp4", f, "video/mp4")})
            r.raise_for_status()
            data = r.json()
        post_id = data.get("id") or data.get("post_id") or ""
        if not post_id:
            raise RuntimeError(f"facebook upload unclear: {str(data)[:200]}")
        return str(post_id)
