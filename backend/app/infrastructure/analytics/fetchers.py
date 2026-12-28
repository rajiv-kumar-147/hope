"""Per-platform stats fetchers (best-effort, token-gated, never raise).

Each per-post fetcher returns {"views","likes","comments","shares","note"}.
- youtube: Data API videos.list statistics (works with plain YOUTUBE_API_KEY).
- facebook: Page video fields (`views`, likes/comments). The Graph API does
  not expose `shares` on a video object, so shares stay zero there.
- instagram: media fields like_count/comments_count (+video views if granted).
- tiktok/telegram: no stats API for inbox/channel posts -> zeros + note.
Any failure -> zeros + note (dashboard still works, scheduler retries later).

Facebook Page-level Insights are fetched separately through
``fetch_facebook_insights`` for the dashboard leaderboard and next-reel
feedback. Tokens are only sent as request parameters and are redacted from
error messages.
"""

from __future__ import annotations

from contextlib import asynccontextmanager
from datetime import datetime, timezone
import re

import httpx

_GRAPH = "https://graph.facebook.com/v26.0"
_FB_VIDEO_FIELDS = (
    "id,title,description,created_time,permalink_url,length,views,"
    "likes.summary(true),comments.summary(true)"
)
_FB_PAGE_FIELDS = "id,name,fan_count,followers_count,link,picture{url}"
_FB_PAGE_INSIGHT_METRICS = (
    "page_media_view", "page_video_views", "page_views_total",
    "page_post_engagements", "page_follows", "page_daily_follows_unique",
)
_FB_VIDEO_INSIGHT_METRICS = (
    "blue_reels_play_count", "post_video_avg_time_watched",
    "post_video_view_time",
)


def _zeros(note: str) -> dict:
    return {"views": 0, "likes": 0, "comments": 0, "shares": 0, "note": note[:200]}


def _to_int(v) -> int:
    try:
        return max(0, int(float(v or 0)))
    except (TypeError, ValueError):
        return 0


def _to_float(v) -> float:
    try:
        return max(0.0, float(v or 0))
    except (TypeError, ValueError):
        return 0.0


def _safe_error(exc, token: str = "") -> str:
    text = str(exc)
    if token:
        text = text.replace(token, "[redacted]")
    text = re.sub(r"access_token=[^&\s\"']+", "access_token=[redacted]", text)
    return text[:220]


def _response_error(response, token: str = "") -> str:
    text = response.text or ""
    if token:
        text = text.replace(token, "[redacted]")
    text = re.sub(r"access_token=[^&\s\"']+", "access_token=[redacted]", text)
    return f"HTTP {response.status_code}: {text[:220]}"


def _facebook_json(response, action: str, token: str) -> dict:
    if response.status_code >= 400:
        raise RuntimeError(
            f"facebook {action} failed ({_response_error(response, token)})")
    try:
        data = response.json()
    except Exception as exc:
        raise RuntimeError(
            f"facebook {action} returned invalid JSON: "
            f"{_safe_error(exc, token)}") from None
    if not isinstance(data, dict):
        raise RuntimeError(f"facebook {action} returned unexpected JSON")
    return data


@asynccontextmanager
async def _facebook_client(client=None, timeout: float = 25):
    if client is not None:
        yield client
    else:
        async with httpx.AsyncClient(timeout=timeout) as created:
            yield created


def _absolute_facebook_url(value) -> str:
    raw = str(value or "").strip()
    if not raw:
        return ""
    if raw.startswith(("http://", "https://")):
        return raw
    if raw.startswith("/"):
        return "https://www.facebook.com" + raw
    return "https://www.facebook.com/" + raw


def _parse_graph_time(value) -> datetime | None:
    raw = str(value or "").strip()
    if not raw:
        return None
    try:
        dt = datetime.fromisoformat(raw.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is not None:
        dt = dt.astimezone(timezone.utc).replace(tzinfo=None)
    return dt


def _parse_facebook_video(item: dict) -> dict:
    description = str(item.get("description") or "").strip()
    title = str(item.get("title") or "").strip()
    if not title and description:
        title = description.splitlines()[0].strip()[:160]
    return {
        "video_id": str(item.get("id") or ""),
        "title": title[:512],
        "description": description[:4000],
        "permalink_url": _absolute_facebook_url(item.get("permalink_url")),
        "created_time": _parse_graph_time(item.get("created_time")),
        "length_seconds": _to_float(item.get("length")),
        "views": _to_int(
            item.get("views") if item.get("views") is not None
            else item.get("video_views")),
        "likes": _to_int(
            ((item.get("likes") or {}).get("summary") or {}).get("total_count")),
        "comments": _to_int(
            ((item.get("comments") or {}).get("summary") or {}).get("total_count")),
        "shares": _to_int((item.get("shares") or {}).get("count")),
        "play_count": 0,
        "avg_watch_ms": 0,
        "view_time_ms": 0,
    }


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


async def fetch_facebook(object_id: str, token: str = "",
                          *, client=None) -> dict:
    """Fetch one Facebook video's public counters.

    Graph API v26 exposes ``views`` on video objects (not ``video_views``)
    and has no ``shares`` video field, so shares is always zero here.
    """
    if not token:
        return _zeros("facebook not configured (FACEBOOK_PAGE_TOKEN)")
    try:
        async with _facebook_client(client, timeout=20) as c:
            r = await c.get(
                f"{_GRAPH}/{object_id}",
                params={"access_token": token,
                        "fields": "views,likes.summary(true),"
                                  "comments.summary(true)"})
            d = _facebook_json(r, "video stats", token)
        return {"views": _to_int(d.get("views", d.get("video_views"))),
                "likes": _to_int(
                    ((d.get("likes") or {}).get("summary") or {}).get("total_count")),
                "comments": _to_int(
                    ((d.get("comments") or {}).get("summary") or {}).get("total_count")),
                "shares": _to_int(((d.get("shares") or {}).get("count"))),
                "note": ""}
    except Exception as exc:
        return _zeros(f"facebook fetch failed: {_safe_error(exc, token)}")


async def fetch_facebook_page(page_id: str, token: str,
                              *, client=None) -> dict:
    async with _facebook_client(client, timeout=20) as c:
        r = await c.get(
            f"{_GRAPH}/{page_id}",
            params={"access_token": token, "fields": _FB_PAGE_FIELDS})
        d = _facebook_json(r, "page", token)
    picture = (((d.get("picture") or {}).get("data") or {}).get("url") or "")
    return {
        "id": str(d.get("id") or page_id),
        "name": str(d.get("name") or ""),
        "followers": _to_int(d.get("followers_count")),
        "fans": _to_int(d.get("fan_count")),
        "link": _absolute_facebook_url(d.get("link")),
        "picture_url": str(picture),
    }


async def fetch_facebook_videos(page_id: str, token: str, *,
                                limit_per_page: int = 100,
                                max_pages: int = 10,
                                client=None) -> list[dict]:
    """Return all Page videos across Graph API cursor pages."""
    out: dict[str, dict] = {}
    after = ""
    seen_cursor = ""
    limit = max(1, min(100, int(limit_per_page or 100)))
    async with _facebook_client(client, timeout=25) as c:
        for _ in range(max(1, int(max_pages or 1))):
            params = {"access_token": token, "fields": _FB_VIDEO_FIELDS,
                      "limit": str(limit)}
            if after:
                params["after"] = after
            r = await c.get(f"{_GRAPH}/{page_id}/videos", params=params)
            d = _facebook_json(r, "videos", token)
            items = d.get("data") or []
            for item in items:
                parsed = _parse_facebook_video(item)
                if parsed["video_id"] and parsed["video_id"] not in out:
                    out[parsed["video_id"]] = parsed
            paging = d.get("paging") or {}
            after = str((paging.get("cursors") or {}).get("after") or "")
            if not items or not paging.get("next") or not after or after == seen_cursor:
                break
            seen_cursor = after
    return list(out.values())


async def fetch_facebook_page_insights(page_id: str, token: str, *,
                                       period_days: int = 7,
                                       client=None) -> dict:
    days = max(1, int(period_days or 7))
    if days in (7, 14, 28, 30):
        preset = f"last_{days}d"
    else:
        preset = "last_7d"
        days = 7
    params = {
        "access_token": token,
        "metric": ",".join(_FB_PAGE_INSIGHT_METRICS),
        "period": "day",
        "date_preset": preset,
    }
    async with _facebook_client(client, timeout=25) as c:
        r = await c.get(f"{_GRAPH}/{page_id}/insights", params=params)
        if r.status_code >= 400:
            # Some Page metrics can be unavailable for a token/Page. Retry
            # one metric at a time so one invalid metric cannot blank all.
            merged: list[dict] = []
            errors: list[str] = []
            for metric in _FB_PAGE_INSIGHT_METRICS:
                one = dict(params, metric=metric)
                rr = await c.get(f"{_GRAPH}/{page_id}/insights", params=one)
                try:
                    dd = _facebook_json(rr, f"page insights ({metric})", token)
                    merged.extend(dd.get("data") or [])
                except Exception as exc:
                    errors.append(_safe_error(exc, token))
            if not merged and errors:
                raise RuntimeError("; ".join(errors)[:300])
            d = {"data": merged}
        else:
            d = _facebook_json(r, "page insights", token)
    by_name: dict[str, list[dict]] = {}
    for entry in d.get("data") or []:
        name = str(entry.get("name") or "")
        values = []
        for row in entry.get("values") or []:
            value = row.get("value")
            if isinstance(value, dict):
                value = value.get("value", 0)
            values.append({
                "value": _to_int(value),
                "date": str(row.get("end_time") or "")[:10],
            })
        by_name[name] = values

    def _series(name: str) -> list[dict]:
        return [p for p in by_name.get(name, []) if p["date"]]

    def _total(name: str) -> int:
        return sum(p["value"] for p in by_name.get(name, []))

    daily_views = _series("page_media_view")
    daily_video_views = _series("page_video_views")
    return {
        "period_days": days,
        "period_views": _total("page_media_view"),
        "period_video_views": _total("page_video_views"),
        "period_page_views": _total("page_views_total"),
        "period_engagements": _total("page_post_engagements"),
        "period_new_follows": _total("page_daily_follows_unique"),
        "follows": (by_name.get("page_follows") or [{}])[-1].get("value", 0),
        "daily": {"views": daily_views, "video_views": daily_video_views},
    }


async def fetch_facebook_video_insights(video_id: str, token: str, *,
                                        client=None) -> dict:
    params = {
        "access_token": token,
        "metric": ",".join(_FB_VIDEO_INSIGHT_METRICS),
    }
    async with _facebook_client(client, timeout=25) as c:
        r = await c.get(f"{_GRAPH}/{video_id}/video_insights",
                        params=params)
        if r.status_code >= 400:
            # Per-video Insights availability varies by reel/video type.
            # Retry each metric alone and keep whatever the API returns.
            entries = []
            errors = []
            for metric in _FB_VIDEO_INSIGHT_METRICS:
                one = {"access_token": token, "metric": metric}
                rr = await c.get(f"{_GRAPH}/{video_id}/video_insights",
                                 params=one)
                try:
                    dd = _facebook_json(rr, f"video insights ({metric})", token)
                    entries.extend(dd.get("data") or [])
                except Exception as exc:
                    errors.append(_safe_error(exc, token))
            if not entries and errors:
                raise RuntimeError("; ".join(errors)[:300])
            d = {"data": entries}
        else:
            d = _facebook_json(r, "video insights", token)
    out = {"play_count": 0, "avg_watch_ms": 0, "view_time_ms": 0}
    for entry in d.get("data") or []:
        name = str(entry.get("name") or "")
        values = entry.get("values") or []
        raw = values[-1].get("value") if values else 0
        if isinstance(raw, dict):
            raw = raw.get("value", 0)
        value = _to_int(raw)
        if name == "blue_reels_play_count":
            out["play_count"] = value
        elif name == "post_video_avg_time_watched":
            out["avg_watch_ms"] = value
        elif name == "post_video_view_time":
            out["view_time_ms"] = value
    return out


async def fetch_facebook_insights(page_id: str, token: str, *,
                                  video_limit: int = 500,
                                  enrich_top: int = 12,
                                  period_days: int = 7,
                                  client=None) -> dict:
    """Fetch Page profile, paginated videos, Page insights and top-video
    Insights in one sync.

    Page profile/insights are best-effort if their fields are unavailable;
    the video list is required and raises with a token-redacted error.
    """
    if not (page_id and token):
        raise RuntimeError(
            "facebook insights not configured (FACEBOOK_PAGE_ID/TOKEN)")
    video_limit = max(1, int(video_limit or 500))
    max_pages = max(1, (video_limit + 99) // 100)
    notes: list[str] = []
    async with _facebook_client(client, timeout=30) as c:
        try:
            page = await fetch_facebook_page(page_id, token, client=c)
        except Exception as exc:
            page = {
                "id": str(page_id),
                "name": "",
                "followers": 0,
                "fans": 0,
                "link": f"https://www.facebook.com/{page_id}",
                "picture_url": "",
            }
            notes.append(
                f"page profile unavailable: {_safe_error(exc, token)}")

        videos = await fetch_facebook_videos(
            page_id, token, max_pages=max_pages, client=c)

        try:
            page_insights = await fetch_facebook_page_insights(
                page_id, token, period_days=period_days, client=c)
        except Exception as exc:
            page_insights = {
                "period_days": max(1, int(period_days or 7)),
                "period_views": 0,
                "period_video_views": 0,
                "period_page_views": 0,
                "period_engagements": 0,
                "period_new_follows": 0,
                "follows": 0,
                "daily": {"views": [], "video_views": []},
            }
            notes.append(
                f"page insights unavailable: {_safe_error(exc, token)}")

        ranked = sorted(
            videos,
            key=lambda v: (
                int(v.get("views") or 0),
                int(v.get("likes") or 0),
                int(v.get("comments") or 0),
                v.get("created_time") or datetime.min,
            ),
            reverse=True,
        )
        top_n = max(0, min(len(ranked), int(enrich_top or 0)))
        for video in ranked[:top_n]:
            try:
                detail = await fetch_facebook_video_insights(
                    video["video_id"], token, client=c)
                video.update(detail)
            except Exception:
                # Per-video insights are an enrichment; keep the video row.
                pass

    return {
        "page": page,
        "videos": ranked,
        "video_count": len(ranked),
        "total_video_views": sum(int(v.get("views") or 0) for v in ranked),
        "page_insights": page_insights,
        "note": " | ".join(notes)[:240],
        "fetched_at": datetime.utcnow(),
    }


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
