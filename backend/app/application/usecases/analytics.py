"""Analytics use-case: refresh snapshots + dashboard summary (myidea.md §5 Module 7).

Summary answers: best clip, best platform, best post time — computed from
the latest snapshot per scheduled_post (no extra tables needed).
"""

from collections import defaultdict
from datetime import datetime, timedelta
import random

from sqlalchemy import select

from app.infrastructure.analytics import fetchers
from app.infrastructure.db_models import (Analytics, FacebookPageSnapshot,
                                          FacebookVideoInsight,
                                          ReelEvaluation, ScheduledPost)

RECENT_DAYS = 7
REFRESH_CAP = 20
FACEBOOK_SYNC_STALE_HOURS = 6
FACEBOOK_MIN_EVIDENCE_VIDEOS = 3


def _ranks(values: list[float]) -> list[float]:
    """Average ranks for Spearman correlation, including ties."""
    order = sorted(range(len(values)), key=lambda i: values[i])
    out = [0.0] * len(values)
    pos = 0
    while pos < len(order):
        end = pos + 1
        while end < len(order) and values[order[end]] == values[order[pos]]:
            end += 1
        rank = (pos + 1 + end) / 2
        for i in order[pos:end]:
            out[i] = rank
        pos = end
    return out


def _spearman(xs: list[float], ys: list[float]) -> float | None:
    if len(xs) < 3 or len(xs) != len(ys):
        return None
    rx, ry = _ranks(xs), _ranks(ys)
    mx, my = sum(rx) / len(rx), sum(ry) / len(ry)
    num = sum((x - mx) * (y - my) for x, y in zip(rx, ry))
    dx = sum((x - mx) ** 2 for x in rx)
    dy = sum((y - my) ** 2 for y in ry)
    if not dx or not dy:
        return None
    return round(num / ((dx * dy) ** 0.5), 3)


def row_out(a: Analytics) -> dict:
    return {"id": a.id, "scheduled_post_id": a.scheduled_post_id,
            "clip_id": a.clip_id, "platform": a.platform,
            "views": a.views, "likes": a.likes,
            "comments": a.comments, "shares": a.shares,
            "note": a.note,
            "fetched_at": a.fetched_at.isoformat() if a.fetched_at else ""}


def _fb_display_title(v: FacebookVideoInsight) -> str:
    title = (v.title or "").strip()
    if title:
        return title[:160]
    desc = (v.description or "").strip()
    if desc:
        return desc.splitlines()[0][:160]
    return f"Facebook video {v.video_id}"


def _fb_hook_sentence(v: FacebookVideoInsight) -> str:
    text = (v.description or "").strip() or (v.title or "").strip()
    first = text.splitlines()[0].strip() if text else ""
    for sep in (".", "!", "?", "।"):
        if sep in first:
            first = first.split(sep, 1)[0].strip()
            break
    return first[:140]


def facebook_video_out(v: FacebookVideoInsight) -> dict:
    avg_watch_s = round(float(v.avg_watch_ms or 0) / 1000.0, 2)
    total_watch_s = round(float(v.view_time_ms or 0) / 1000.0, 1)
    engagement = int(v.likes or 0) + int(v.comments or 0) + int(v.shares or 0)
    return {
        "video_id": v.video_id,
        "title": _fb_display_title(v),
        "description": v.description or "",
        "permalink_url": v.permalink_url or "",
        "created_time": v.created_time.isoformat() if v.created_time else "",
        "length_seconds": round(float(v.length_seconds or 0), 1),
        "views": int(v.views or 0),
        "likes": int(v.likes or 0),
        "comments": int(v.comments or 0),
        "shares": int(v.shares or 0),
        "engagement": engagement,
        "play_count": int(v.play_count or 0),
        "avg_watch_seconds": avg_watch_s,
        "total_watch_seconds": total_watch_s,
        "fetched_at": v.fetched_at.isoformat() if v.fetched_at else "",
    }


def page_snapshot_out(s: FacebookPageSnapshot) -> dict:
    return {
        "page_id": s.page_id,
        "page_name": s.page_name,
        "followers": int(s.followers or 0),
        "fans": int(s.fans or 0),
        "page_link": s.page_link or "",
        "picture_url": s.picture_url or "",
        "video_count": int(s.video_count or 0),
        "total_video_views": int(s.total_video_views or 0),
        "period_days": int(s.period_days or 7),
        "period_views": int(s.period_views or 0),
        "period_video_views": int(s.period_video_views or 0),
        "period_page_views": int(s.period_page_views or 0),
        "period_engagements": int(s.period_engagements or 0),
        "period_new_follows": int(s.period_new_follows or 0),
        "daily": s.daily_json or {},
        "note": s.note or "",
        "fetched_at": s.fetched_at.isoformat() if s.fetched_at else "",
    }


def _facebook_recommendation(snapshot: FacebookPageSnapshot | None,
                             videos: list[FacebookVideoInsight]) -> dict:
    """Evidence-based next-reel hint from observed Facebook videos."""
    positive = [v for v in videos if int(v.views or 0) > 0]
    if snapshot is None or len(positive) < FACEBOOK_MIN_EVIDENCE_VIDEOS:
        return {
            "available": False,
            "title": "",
            "suggested_topic": "",
            "suggested_hook": "",
            "evidence": "",
            "reasons": [],
            "message": (
                "Not enough observed Facebook video views yet "
                f"({len(positive)} of {FACEBOOK_MIN_EVIDENCE_VIDEOS} required). "
                "Sync Facebook insights after the Page has view data."
            ),
        }
    ranked = sorted(
        positive,
        key=lambda v: (int(v.views or 0), int(v.likes or 0),
                       int(v.comments or 0)),
        reverse=True,
    )
    top = ranked[0]
    runners_up = [v for v in ranked[1:4] if v.video_id != top.video_id]
    avg_watch_top = float(top.avg_watch_ms or 0) / 1000.0
    reasons = [
        f"Top observed video has {int(top.views or 0)} views "
        f"({int(top.likes or 0)} likes, {int(top.comments or 0)} comments).",
    ]
    if avg_watch_top > 0:
        reasons.append(
            f"Its average watch time is {avg_watch_top:.1f}s"
            + (f" on a {float(top.length_seconds):.0f}s video."
               if float(top.length_seconds or 0) > 0 else "."))
    if runners_up:
        reasons.append(
            "Other watched performers: "
            + "; ".join(
                f"'{_fb_display_title(v)[:60]}' ({int(v.views or 0)} views)"
                for v in runners_up[:2]) + ".")
    return {
        "available": True,
        "title": _fb_display_title(top),
        "suggested_topic": _fb_display_title(top)[:120],
        "suggested_hook": _fb_hook_sentence(top),
        "evidence": f"{len(positive)} Facebook videos with observed views",
        "reasons": reasons,
        "message": (
            "Use the best-performing theme/framing above as inspiration for the "
            "next reel, but create a fresh script and angle. Observed views are "
            "evidence, not a view guarantee."
        ),
        "top_video": facebook_video_out(top),
    }


class AnalyticsUseCase:
    async def learning_summary(self, db, user_id: str = "local",
                               platform: str = "",
                               min_results: int = 8) -> dict:
        """Compare generated quality scores with mature post performance.

        Raw views are never compared across platforms. Each sample uses view
        velocity and engagement, then is ranked only against its platform.
        """
        post_q = select(ScheduledPost).where(
            ScheduledPost.user_id == str(user_id),
            ScheduledPost.status == "done")
        if platform:
            post_q = post_q.where(ScheduledPost.platform == platform)
        posts = list((await db.execute(post_q.limit(2000))).scalars().all())
        if not posts:
            return {"enabled": False, "mature_results": 0,
                    "minimum_results": int(min_results)}
        post_map = {p.id: p for p in posts}
        snaps = list((await db.execute(
            select(Analytics).where(
                Analytics.scheduled_post_id.in_(list(post_map)))
            .order_by(Analytics.fetched_at.desc()).limit(5000)
        )).scalars().all())
        latest: dict[str, Analytics] = {}
        for snap in snaps:
            latest.setdefault(snap.scheduled_post_id, snap)
        clip_ids = {p.clip_id for p in posts if p.clip_id}
        evaluations = list((await db.execute(
            select(ReelEvaluation).where(
                ReelEvaluation.clip_id.in_(clip_ids))
        )).scalars().all()) if clip_ids else []
        by_clip = {e.clip_id: e for e in evaluations}
        samples: list[dict] = []
        for post_id, snap in latest.items():
            post = post_map.get(post_id)
            evaluation = by_clip.get(post.clip_id) if post else None
            if post is None or evaluation is None:
                continue
            note = str(snap.note or "").lower()
            if any(marker in note for marker in (
                    "dry_run", "not configured", "fetch failed", "no stats")):
                continue
            published_at = post.updated_at or post.created_at
            age_hours = max(0.0, (
                snap.fetched_at - published_at).total_seconds() / 3600)
            if age_hours < 24:
                continue
            velocity = float(snap.views) / max(age_hours, 1.0)
            engagement = (float(snap.likes) + 2 * float(snap.comments)
                          + 3 * float(snap.shares)) / max(float(snap.views), 1.0)
            samples.append({
                "platform": post.platform,
                "quality": float(evaluation.quality_score),
                "velocity": round(velocity, 4),
                "engagement": round(engagement, 6),
                "raw_performance": velocity * (1 + min(engagement, 1.0) * 10),
                "hook_formula": evaluation.hook_formula or "unknown",
                "archetype": evaluation.archetype or "unknown",
            })
        # Convert performance to a within-platform percentile-like rank.
        grouped: dict[str, list[dict]] = defaultdict(list)
        for sample in samples:
            grouped[sample["platform"]].append(sample)
        for rows in grouped.values():
            ranks = _ranks([r["raw_performance"] for r in rows])
            denom = max(1, len(rows) - 1)
            for row, rank in zip(rows, ranks):
                row["performance"] = (0.5 if len(rows) == 1 else round(
                    (rank - 1) / denom, 4))
        ready = len(samples) >= max(1, int(min_results))
        result = {"enabled": ready, "mature_results": len(samples),
                  "minimum_results": int(min_results), "spearman": None,
                  "selected_archetype": "", "best_hook_formula": "",
                  "best_archetype": ""}
        if not ready:
            return result
        result["spearman"] = _spearman(
            [r["quality"] for r in samples],
            [r["performance"] for r in samples])
        med = sorted(r["performance"] for r in samples)[len(samples) // 2]
        for field, result_key in (("hook_formula", "best_hook_formula"),
                                  ("archetype", "best_archetype")):
            stats: dict[str, list[float]] = defaultdict(list)
            for sample in samples:
                stats[sample[field]].append(sample["performance"])
            if stats:
                result[result_key] = max(
                    stats, key=lambda key: sum(stats[key]) / len(stats[key]))
        # Thompson sampling favors winners while continuing to explore.
        arms: dict[str, list[int]] = defaultdict(lambda: [0, 0])
        for sample in samples:
            arm = arms[sample["archetype"]]
            arm[0 if sample["performance"] >= med else 1] += 1
        if arms:
            result["selected_archetype"] = max(
                arms, key=lambda name: random.betavariate(
                    1 + arms[name][0], 1 + arms[name][1]))
        return result

    async def learning_brief(self, db, user_id: str = "local",
                             platform: str = "",
                             min_results: int = 8) -> str:
        data = await self.learning_summary(
            db, user_id, platform, min_results=min_results)
        parts: list[str] = []
        if data.get("enabled"):
            correlation = data.get("spearman")
            correlation_text = ("unknown" if correlation is None
                                else f"{float(correlation):.2f}")
            parts.append((
                f"Channel evidence from {data['mature_results']} mature {platform or 'platform'} "
                f"posts: favor archetype '{data['selected_archetype']}' while still "
                f"testing alternatives; strongest observed hook formula is "
                f"'{data['best_hook_formula']}'. Internal quality-score Spearman "
                f"correlation with platform-normalized performance is "
                f"{correlation_text}. Treat this as audience evidence, not a view guarantee."
            ))
        if not platform or platform == "facebook":
            fb = await self.facebook_learning_brief(db)
            if fb:
                parts.append(fb)
        return "\n".join(parts)[:1200]

    async def sync_facebook_insights(self, db, *, period_days: int = 7,
                                     video_limit: int = 500,
                                     enrich_top: int = 12) -> dict:
        """Fetch Page + video Insights from Graph API and persist them."""
        from app.core.config import get_settings

        s = get_settings()
        page_id = str(getattr(s, "FACEBOOK_PAGE_ID", "") or "").strip()
        token = str(getattr(s, "FACEBOOK_PAGE_TOKEN", "") or "").strip()
        if not page_id or not token:
            raise ValueError(
                "facebook insights are not configured "
                "(set FACEBOOK_PAGE_ID and FACEBOOK_PAGE_TOKEN)")
        data = await fetchers.fetch_facebook_insights(
            page_id, token, video_limit=video_limit, enrich_top=enrich_top,
            period_days=period_days)
        page = data.get("page") or {}
        page_insights = data.get("page_insights") or {}
        now = data.get("fetched_at") or datetime.utcnow()
        snapshot = FacebookPageSnapshot(
            page_id=str(page.get("id") or page_id),
            page_name=str(page.get("name") or "")[:256],
            followers=int(page.get("followers") or 0),
            fans=int(page.get("fans") or 0),
            page_link=str(page.get("link") or "")[:2000],
            picture_url=str(page.get("picture_url") or "")[:2000],
            video_count=int(data.get("video_count") or 0),
            total_video_views=int(data.get("total_video_views") or 0),
            period_days=int(page_insights.get("period_days") or period_days),
            period_views=int(page_insights.get("period_views") or 0),
            period_video_views=int(page_insights.get("period_video_views") or 0),
            period_page_views=int(page_insights.get("period_page_views") or 0),
            period_engagements=int(page_insights.get("period_engagements") or 0),
            period_new_follows=int(page_insights.get("period_new_follows") or 0),
            daily_json=page_insights.get("daily") or {},
            note=str(data.get("note") or "")[:256],
            fetched_at=now,
        )
        db.add(snapshot)
        existing = {
            v.video_id: v for v in (await db.execute(
                select(FacebookVideoInsight).where(
                    FacebookVideoInsight.page_id == page_id))).scalars().all()
        }
        for item in data.get("videos") or []:
            vid = str(item.get("video_id") or "")
            if not vid:
                continue
            row = existing.get(vid)
            if row is None:
                row = FacebookVideoInsight(page_id=page_id, video_id=vid)
                existing[vid] = row
                db.add(row)
            row.title = str(item.get("title") or "")[:512]
            row.description = str(item.get("description") or "")
            row.permalink_url = str(item.get("permalink_url") or "")
            row.created_time = item.get("created_time")
            row.length_seconds = float(item.get("length_seconds") or 0)
            row.views = int(item.get("views") or 0)
            row.likes = int(item.get("likes") or 0)
            row.comments = int(item.get("comments") or 0)
            row.shares = int(item.get("shares") or 0)
            row.play_count = int(item.get("play_count") or 0)
            row.avg_watch_ms = int(item.get("avg_watch_ms") or 0)
            row.view_time_ms = int(item.get("view_time_ms") or 0)
            row.fetched_at = now
        await db.commit()
        return {
            "page_id": snapshot.page_id,
            "page_name": snapshot.page_name,
            "video_count": snapshot.video_count,
            "total_video_views": snapshot.total_video_views,
            "period_days": snapshot.period_days,
            "period_views": snapshot.period_views,
            "period_video_views": snapshot.period_video_views,
            "note": snapshot.note,
            "fetched_at": snapshot.fetched_at.isoformat(),
        }

    async def facebook_overview(self, db, *, limit: int = 50) -> dict:
        """Latest Page snapshot + ranked videos + next-reel suggestion."""
        snapshot = (await db.execute(
            select(FacebookPageSnapshot)
            .order_by(FacebookPageSnapshot.fetched_at.desc()).limit(1)
        )).scalars().first()
        count = max(1, min(200, int(limit or 50)))
        videos = list((await db.execute(
            select(FacebookVideoInsight)
            .order_by(FacebookVideoInsight.views.desc(),
                      FacebookVideoInsight.likes.desc(),
                      FacebookVideoInsight.comments.desc(),
                      FacebookVideoInsight.created_time.desc())
            .limit(count)
        )).scalars().all())
        return {
            "configured": bool(
                getattr(self._settings_or_default(), "FACEBOOK_PAGE_ID", "")
                and getattr(self._settings_or_default(),
                            "FACEBOOK_PAGE_TOKEN", "")),
            "has_data": snapshot is not None,
            "page": page_snapshot_out(snapshot) if snapshot else None,
            "videos": [facebook_video_out(v) for v in videos],
            "total_tracked_videos": len(videos),
            "recommendation": _facebook_recommendation(snapshot, videos),
        }

    @staticmethod
    def _settings_or_default():
        from app.core.config import get_settings
        return get_settings()

    async def facebook_learning_brief(
            self, db, *, min_videos: int = FACEBOOK_MIN_EVIDENCE_VIDEOS,
            top_n: int = 3) -> str:
        """Short observed-performance brief for script generation feedback."""
        snapshot = (await db.execute(
            select(FacebookPageSnapshot)
            .order_by(FacebookPageSnapshot.fetched_at.desc()).limit(1)
        )).scalars().first()
        videos = list((await db.execute(
            select(FacebookVideoInsight)
            .order_by(FacebookVideoInsight.views.desc(),
                      FacebookVideoInsight.likes.desc(),
                      FacebookVideoInsight.comments.desc())
            .limit(50)
        )).scalars().all())
        positive = [v for v in videos if int(v.views or 0) > 0]
        if snapshot is None or len(positive) < max(1, int(min_videos)):
            return ""
        top = positive[:max(1, int(top_n))]
        examples = "; ".join(
            f"'{_fb_display_title(v)[:90]}' ({int(v.views or 0)} views"
            + (f", {float(v.avg_watch_ms or 0) / 1000:.1f}s avg watch"
               if int(v.avg_watch_ms or 0) > 0 else "")
            + ")"
            for v in top)
        rec = _facebook_recommendation(snapshot, videos)
        hook = (f" Reuse the opening pattern "
                f"'{rec['suggested_hook'][:100]}' as inspiration for a fresh hook."
                if rec.get("suggested_hook") else "")
        return (
            f"Facebook Page observed performance ({len(positive)} videos with "
            f"views, {snapshot.period_days}-day Page views "
            f"{snapshot.period_views}): top videos: {examples}.{hook} "
            "Create a fresh angle/script rather than copying the old video; "
            "this is observed audience evidence, not a view guarantee."
        )[:900]

    async def refresh_post(self, db, post_id: str) -> Analytics:
        from app.core.config import get_settings

        post = (await db.execute(
            select(ScheduledPost).where(ScheduledPost.id == post_id))).scalars().first()
        if post is None:
            raise ValueError("post not found")
        if post.status != "done" or not post.external_post_id:
            raise ValueError(f"post not published yet (status={post.status})")
        stats = await fetchers.fetch_for_post(
            post.platform, post.external_post_id, get_settings())
        row = Analytics(scheduled_post_id=post.id, clip_id=post.clip_id,
                        platform=post.platform, views=stats["views"],
                        likes=stats["likes"], comments=stats["comments"],
                        shares=stats["shares"], note=stats["note"])
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return row

    async def refresh_recent(self, db, now: datetime | None = None) -> dict:
        """Scheduler entry: refresh done posts from the last 7 days (cap 20)."""
        now = now or datetime.utcnow()
        cutoff = now - timedelta(days=RECENT_DAYS)
        rows = (await db.execute(
            select(ScheduledPost).where(
                ScheduledPost.status == "done",
                ScheduledPost.updated_at >= cutoff)
            .order_by(ScheduledPost.updated_at.desc())
            .limit(REFRESH_CAP))).scalars().all()
        ok = failed = 0
        for post in rows:
            try:
                from app.core.config import get_settings

                stats = await fetchers.fetch_for_post(
                    post.platform, post.external_post_id, get_settings())
                db.add(Analytics(
                    scheduled_post_id=post.id, clip_id=post.clip_id,
                    platform=post.platform, views=stats["views"],
                    likes=stats["likes"], comments=stats["comments"],
                    shares=stats["shares"], note=stats["note"]))
                ok += 1
            except Exception:
                failed += 1
        await db.commit()
        out: dict = {"refreshed": len(rows), "ok": ok, "failed": failed,
                     "facebook_synced": False}
        try:
            import os

            from app.core.config import get_settings

            settings = get_settings()
            scheduler_enabled = os.getenv(
                "SKIP_SCHEDULER", "").strip().lower() not in (
                    "1", "true", "yes")
            if (scheduler_enabled
                    and getattr(settings, "FACEBOOK_PAGE_ID", "")
                    and getattr(settings, "FACEBOOK_PAGE_TOKEN", "")):
                latest = (await db.execute(
                    select(FacebookPageSnapshot)
                    .order_by(FacebookPageSnapshot.fetched_at.desc())
                    .limit(1))).scalars().first()
                stale = (latest is None or (now - latest.fetched_at)
                         >= timedelta(hours=FACEBOOK_SYNC_STALE_HOURS))
                if stale:
                    await self.sync_facebook_insights(db)
                    out["facebook_synced"] = True
        except Exception as exc:
            out["facebook_error"] = str(exc)[:200]
        return out

    async def summary(self, db, clip_id: str = "") -> dict:
        """Dashboard: totals + best clip/platform/hour from latest snapshot/post."""
        q = select(Analytics).order_by(Analytics.fetched_at.desc())
        if clip_id:
            q = q.where(Analytics.clip_id == clip_id)
        snaps = list((await db.execute(q.limit(2000))).scalars().all())
        latest: dict[str, Analytics] = {}
        for s in snaps:  # rows are newest-first; keep first per post
            latest.setdefault(s.scheduled_post_id, s)
        totals = {"views": 0, "likes": 0, "comments": 0, "shares": 0,
                  "posts": len(latest)}
        by_clip: dict[str, int] = defaultdict(int)
        by_platform: dict[str, int] = defaultdict(int)
        by_hour: dict[int, int] = defaultdict(int)
        for s in latest.values():
            totals["views"] += s.views
            totals["likes"] += s.likes
            totals["comments"] += s.comments
            totals["shares"] += s.shares
            by_clip[s.clip_id] += s.views
            by_platform[s.platform] += s.views
        if not clip_id:
            posts = (await db.execute(
                select(ScheduledPost).where(
                    ScheduledPost.status == "done").limit(2000))).scalars().all()
            for p in posts:
                try:
                    by_hour[p.run_at.hour] += 1
                except Exception:
                    pass
        best_clip = max(by_clip, key=by_clip.get) if by_clip else ""
        best_platform = max(by_platform, key=by_platform.get) if by_platform else ""
        best_hour = max(by_hour, key=by_hour.get) if by_hour else None
        learning = {}
        if not clip_id:
            try:
                from app.core.config import get_settings

                settings = get_settings()
                learning = await self.learning_summary(
                    db, getattr(settings, "DEFAULT_USER_ID", "local"),
                    min_results=int(getattr(
                        settings, "FACELESS_LEARNING_MIN_RESULTS", 8)))
            except Exception:
                learning = {}
        facebook = None
        if not clip_id:
            try:
                facebook = await self.facebook_overview(db)
            except Exception as exc:
                facebook = {
                    "configured": False, "has_data": False, "page": None,
                    "videos": [], "total_tracked_videos": 0,
                    "recommendation": {
                        "available": False, "message":
                        f"Facebook insights unavailable: {str(exc)[:160]}"},
                }
        return {"totals": totals,
                "best_clip_id": best_clip,
                "best_platform": best_platform,
                "best_post_hour": best_hour,
                "best_post_time": f"{best_hour:02d}:00" if best_hour is not None else "",
                "reel_learning": learning,
                "facebook_insights": facebook,
                "snapshots": [row_out(s) for s in latest.values()]}
