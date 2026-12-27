"""Analytics use-case: refresh snapshots + dashboard summary (myidea.md §5 Module 7).

Summary answers: best clip, best platform, best post time — computed from
the latest snapshot per scheduled_post (no extra tables needed).
"""

from collections import defaultdict
from datetime import datetime, timedelta
import random

from sqlalchemy import select

from app.infrastructure.analytics import fetchers
from app.infrastructure.db_models import (Analytics, ReelEvaluation,
                                          ScheduledPost)

RECENT_DAYS = 7
REFRESH_CAP = 20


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
        if not data.get("enabled"):
            return ""
        correlation = data.get("spearman")
        correlation_text = ("unknown" if correlation is None
                            else f"{float(correlation):.2f}")
        return (
            f"Channel evidence from {data['mature_results']} mature {platform or 'platform'} "
            f"posts: favor archetype '{data['selected_archetype']}' while still "
            f"testing alternatives; strongest observed hook formula is "
            f"'{data['best_hook_formula']}'. Internal quality-score Spearman "
            f"correlation with platform-normalized performance is "
            f"{correlation_text}. Treat this as audience evidence, not a view guarantee."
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
        return {"refreshed": len(rows), "ok": ok, "failed": failed}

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
        return {"totals": totals,
                "best_clip_id": best_clip,
                "best_platform": best_platform,
                "best_post_hour": best_hour,
                "best_post_time": f"{best_hour:02d}:00" if best_hour is not None else "",
                "reel_learning": learning,
                "snapshots": [row_out(s) for s in latest.values()]}
