"""Per-platform stats fetchers (best-effort, token-gated, never raise).

Each fetcher returns {"views","likes","comments","shares","note"}.
- youtube: Data API videos.list statistics (works with plain YOUTUBE_API_KEY).
- facebook: Page video fields (needs page token; insights need extra perms).
- instagram: media fields like_count/comments_count (+video views if granted).
- tiktok/telegram: no stats API for inbox/channel posts -> zeros + note.
Any failure -> zeros + note (dashboard still works, scheduler retries later).
"""

import httpx


def _zeros(note: str) -> dict:
    return {"views": 0, "likes": 0, "comments": 0, "shares": 0, "note": note[:200]}


def _to_int(v) -> int:
    try:
        return max(0, int(v or 0))
    except (TypeError, ValueError):
        return 0


async def fetch_youtube(video_id: str, api_key: str = "", token: str = "") -> dict:
    if not (api_key or token):
        return _zeros("youtube not configured (YOUTUBE_API_KEY)")
    try:
        headers = {"Authorization": f"Bearer {token}"} if token else {}
        params = {"part": "statistics", "id": video_id}
        if api_key:
            params["key"] = api_key
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get("https://www.googleapis.com/youtube/v3/videos",
                            headers=headers, params=params)
            r.raise_for_status()
            items = r.json().get("items", [])
            if not items:
                return _zeros("youtube video not found")
            s = items[0].get("statistics", {})
            return {"views": _to_int(s.get("viewCount")),
                    "likes": _to_int(s.get("likeCount")),
                    "comments": _to_int(s.get("commentCount")),
                    "shares": 0, "note": ""}
    except Exception as exc:
        return _zeros(f"youtube fetch failed: {str(exc)[:150]}")


async def fetch_facebook(object_id: str, token: str = "") -> dict:
    if not token:
        return _zeros("facebook not configured (FACEBOOK_PAGE_TOKEN)")
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(
                f"https://graph.facebook.com/v26.0/{object_id}",
                params={"access_token": token,
                        "fields": "video_views,likes.summary(true),"
                                  "comments.summary(true),shares"})
            r.raise_for_status()
            d = r.json()
            return {"views": _to_int(d.get("video_views")),
                    "likes": _to_int((d.get("likes") or {}).get("summary", {})
                                     .get("total_count")),
                    "comments": _to_int((d.get("comments") or {}).get("summary", {})
                                        .get("total_count")),
                    "shares": _to_int((d.get("shares") or {}).get("count")),
                    "note": ""}
    except Exception as exc:
        return _zeros(f"facebook fetch failed: {str(exc)[:150]}")


async def fetch_instagram(media_id: str, token: str = "") -> dict:
    if not token:
        return _zeros("instagram not configured (INSTAGRAM_ACCESS_TOKEN)")
    try:
        async with httpx.AsyncClient(timeout=15) as c:
            r = await c.get(
                f"https://graph.facebook.com/v26.0/{media_id}",
                params={"access_token": token,
                        "fields": "like_count,comments_count,video_views"})
            r.raise_for_status()
            d = r.json()
            return {"views": _to_int(d.get("video_views")),
                    "likes": _to_int(d.get("like_count")),
                    "comments": _to_int(d.get("comments_count")),
                    "shares": 0, "note": ""}
    except Exception as exc:
        return _zeros(f"instagram fetch failed: {str(exc)[:150]}")


async def fetch_tiktok(_publish_id: str) -> dict:
    return _zeros("tiktok has no stats API for inbox uploads")


async def fetch_telegram(_message_id: str) -> dict:
    return _zeros("telegram Bot API exposes no post view counts")


async def fetch_for_post(platform: str, external_id: str, settings) -> dict:
    """Dispatch by platform. dry_run/inbox ids -> zeros + note."""
    if not external_id or external_id == "dry_run":
        return _zeros("dry_run post has no platform stats")
    if platform == "youtube":
        return await fetch_youtube(external_id, settings.YOUTUBE_API_KEY,
                                   settings.YOUTUBE_ACCESS_TOKEN)
    if platform == "facebook":
        return await fetch_facebook(external_id, settings.FACEBOOK_PAGE_TOKEN)
    if platform == "instagram":
        return await fetch_instagram(external_id, settings.INSTAGRAM_ACCESS_TOKEN)
    if platform == "tiktok":
        return await fetch_tiktok(external_id)
    if platform == "telegram":
        return await fetch_telegram(external_id)
    return _zeros(f"unknown platform: {platform}")
