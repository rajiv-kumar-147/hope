"""Facebook Page Reels upload via Graph API.

Reels use the resumable /video_reels flow:
  start -> upload binary to rupload URL -> finish with video_state=PUBLISHED.
Clips longer than FACEBOOK_LONG_VIDEO_SECONDS go directly to the normal Page
/videos endpoint so 10-15 minute clips appear in the Videos section.
A fallback to /videos is also available when explicitly enabled; otherwise a
short Reels failure is surfaced instead of silently creating a normal video.

Docs:
  https://developers.facebook.com/docs/video-api/guides/reels-publishing
  https://developers.facebook.com/docs/graph-api/reference/page/videos
Needs a Page token with pages_manage_posts/publish_video permissions.
"""

from pathlib import Path

import httpx

from app.infrastructure.publishers.base import BasePublisher, ClipPayload, build_caption

_GRAPH_VERSION = "v26.0"
_GRAPH = "https://graph.facebook.com"
_VIDEO_HOST = "https://graph-video.facebook.com"
# Simple multipart uploads are rejected with 413 once the file is large
# (roughly >100 MB). Page videos must use the resumable start/transfer/finish
# flow instead. 8 MB chunks keep memory flat on the 1 GB worker.
_UPLOAD_CHUNK = 8 * 1024 * 1024


def _check(response, action: str) -> None:
    """Raise with Facebook's error body, not just the HTTP status.

    ``raise_for_status`` hides the Graph API ``error.message`` (for example a
    wrong chunk parameter), which makes 400s impossible to diagnose.
    """
    if response.status_code >= 400:
        raise RuntimeError(
            f"facebook {action} failed (HTTP {response.status_code}): "
            f"{response.text[:500]}")


class FacebookUploader(BasePublisher):
    platform = "facebook"

    def __init__(self, page_id: str = "", token: str = "",
                 reels: bool = True, reels_fallback: bool = False,
                 long_video_seconds: int = 90) -> None:
        self._page = page_id
        self._token = token
        self._reels = bool(reels)
        self._fallback = bool(reels_fallback)
        self._long_seconds = max(0, int(long_video_seconds or 0))
        self.last_was_video = False

    def _is_long(self, clip: ClipPayload) -> bool:
        return bool(self._long_seconds
                    and clip.duration_seconds > self._long_seconds)

    def _check_auth(self) -> None:
        if not (self._page and self._token):
            raise RuntimeError("facebook not configured (FACEBOOK_PAGE_ID/TOKEN)")

    async def _do_upload(self, clip: ClipPayload, file_path: str) -> str:
        caption = build_caption(clip.title, clip.description, clip.hashtags)
        self.last_was_video = False
        if self._reels and not self._is_long(clip):
            try:
                return await self._upload_reel(clip, file_path, caption)
            except Exception:
                if not self._fallback:
                    raise
        self.last_was_video = True
        return await self._upload_video(clip, file_path, caption)

    async def _upload_reel(self, clip: ClipPayload, file_path: str,
                           caption: str) -> str:
        path = Path(file_path)
        if not path.is_file():
            raise RuntimeError("reel file not found")
        size = path.stat().st_size
        if size <= 0:
            raise RuntimeError("reel file is empty")

        endpoint = f"{_GRAPH}/{_GRAPH_VERSION}/{self._page}/video_reels"
        async with httpx.AsyncClient(timeout=600) as c:
            start = await c.post(endpoint, data={
                "access_token": self._token,
                "upload_phase": "start",
                "file_size": str(size),
            })
            start.raise_for_status()
            data = start.json()
            video_id = str(data.get("video_id") or "")
            upload_url = data.get("upload_url") or ""
            if not video_id or not upload_url:
                raise RuntimeError(
                    f"facebook reels start unclear: {str(data)[:300]}")

            content = path.read_bytes()
            upload = await c.post(
                upload_url,
                headers={
                    "Authorization": f"OAuth {self._token}",
                    "offset": "0",
                    "file_size": str(len(content)),
                    "Content-Type": "application/octet-stream",
                },
                content=content,
            )
            upload.raise_for_status()

            finish = await c.post(endpoint, data={
                "access_token": self._token,
                "upload_phase": "finish",
                "video_id": video_id,
                "video_state": "PUBLISHED",
                "description": caption,
            })
            finish.raise_for_status()
            result = finish.json()
        if result.get("success") is False:
            raise RuntimeError(f"facebook reels finish failed: {str(result)[:300]}")
        return video_id

    async def _upload_video(self, clip: ClipPayload, file_path: str,
                            caption: str) -> str:
        url = f"{_VIDEO_HOST}/{_GRAPH_VERSION}/{self._page}/videos"
        title = (clip.title or "Untitled")[:200]
        async with httpx.AsyncClient(timeout=600) as c:
            if clip.video_url.startswith("http"):
                # Let Facebook fetch the file itself. This path is not subject
                # to the simple-upload body limit.
                r = await c.post(
                    url,
                    data={"access_token": self._token,
                          "file_url": clip.video_url,
                          "title": title,
                          "description": caption})
                _check(r, "file upload")
                data = r.json()
            else:
                data = await self._resumable_video_upload(
                    c, url, file_path, title, caption)
        post_id = data.get("id") or data.get("post_id") or ""
        if not post_id:
            raise RuntimeError(f"facebook upload unclear: {str(data)[:200]}")
        return str(post_id)

    async def _resumable_video_upload(self, c, url: str, file_path: str,
                                      title: str, caption: str) -> dict:
        """Upload a large Page video with upload_phase start/transfer/finish.

        A single multipart POST to /videos is capped by Facebook and returns
        HTTP 413 for 100+ MB movie parts. The resumable flow has no such cap.
        """
        path = Path(file_path)
        if not path.is_file():
            raise RuntimeError("video file not found")
        size = path.stat().st_size
        if size <= 0:
            raise RuntimeError("video file is empty")

        start = await c.post(url, data={
            "access_token": self._token,
            "upload_phase": "start",
            "file_size": str(size),
        })
        _check(start, "upload start")
        session = start.json()
        session_id = str(session.get("upload_session_id") or "")
        video_id = str(session.get("video_id") or "")
        if not session_id:
            raise RuntimeError(
                f"facebook upload start unclear: {str(session)[:300]}")
        offset = int(session.get("start_offset") or 0)
        # Never send more than our own chunk size; the advertised end_offset
        # is a server-side boundary, not a chunk-size request.
        end = min(size, offset + _UPLOAD_CHUNK,
                  int(session.get("end_offset") or size))
        if end <= offset:
            end = min(size, offset + _UPLOAD_CHUNK)

        with path.open("rb") as f:
            while offset < size:
                f.seek(offset)
                chunk = f.read(max(1, min(end, size) - offset))
                if not chunk:
                    break
                transfer = await c.post(url, data={
                    "access_token": self._token,
                    "upload_phase": "transfer",
                    "upload_session_id": session_id,
                    "start_offset": str(offset),
                }, files={"video_file_chunk": (
                    "chunk.mp4", chunk, "application/octet-stream")})
                _check(transfer, "upload chunk")
                body = transfer.json()
                if body.get("success") is False or body.get("error"):
                    raise RuntimeError(
                        f"facebook upload chunk failed: {str(body)[:300]}")
                new_offset = int(body.get("start_offset")
                                 or (offset + len(chunk)))
                new_end = int(body.get("end_offset") or size)
                if new_offset <= offset:
                    raise RuntimeError("facebook upload stalled")
                offset = new_offset
                end = min(size, offset + _UPLOAD_CHUNK,
                          max(new_offset, new_end))

        finish = await c.post(url, data={
            "access_token": self._token,
            "upload_phase": "finish",
            "upload_session_id": session_id,
            "title": title,
            "description": caption,
        })
        _check(finish, "upload finish")
        result = finish.json()
        if result.get("success") is False or result.get("error"):
            raise RuntimeError(
                f"facebook upload finish failed: {str(result)[:300]}")
        # finish returns {"success": true}; the video id is issued by start.
        if video_id:
            result["id"] = video_id
        return result
