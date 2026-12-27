"""Persistence and no-repeat memory for AI reel ideas."""

from __future__ import annotations

from datetime import datetime, timedelta

from sqlalchemy import select

from app.core.config import get_settings
from app.infrastructure.db_models import (ReelEvaluation, ReelIdea,
                                          WorkflowJob)


class ReelIdeaUseCase:
    async def recent(self, db, user_id: str, limit: int = 30) -> list[ReelIdea]:
        rows = (await db.execute(
            select(ReelIdea).where(ReelIdea.user_id == str(user_id))
            .order_by(ReelIdea.created_at.desc()).limit(max(1, int(limit))))
        ).scalars().all()
        return list(rows)

    async def used_angle_ids(self, db, user_id: str, *,
                             cooldown_days: int = 0,
                             rejected_days: int = 0) -> set[str]:
        s = get_settings()
        cooldown = int(cooldown_days or getattr(
            s, "FACELESS_ANGLE_COOLDOWN_DAYS", 30))
        rejected = int(rejected_days or getattr(
            s, "FACELESS_REJECTED_ANGLE_DAYS", 45))
        now = datetime.utcnow()
        since = now - timedelta(days=max(1, cooldown))
        rows = (await db.execute(
            select(ReelIdea.angle_id).where(
                ReelIdea.user_id == str(user_id),
                ReelIdea.angle_id != "",
                ReelIdea.created_at >= since))).scalars().all()
        used = {str(x) for x in rows if x}
        reject_since = now - timedelta(days=max(cooldown, rejected))
        rejected_rows = (await db.execute(
            select(ReelIdea.angle_id).where(
                ReelIdea.user_id == str(user_id),
                ReelIdea.angle_id != "",
                ReelIdea.status == "rejected",
                ReelIdea.created_at >= reject_since))).scalars().all()
        used.update(str(x) for x in rejected_rows if x)
        return used

    @staticmethod
    def avoid_texts(rows: list[ReelIdea], limit: int = 30) -> list[str]:
        """Recent angles/titles/hooks the writer must not repeat."""
        out: list[str] = []
        seen: set[str] = set()
        for row in rows[:max(1, int(limit))]:
            for value in (row.angle, row.title, row.hook):
                text = (value or "").strip()
                if not text or text.lower() in seen:
                    continue
                seen.add(text.lower())
                out.append(text[:240])
        return out[:60]

    @staticmethod
    def reject_feedback(rows: list[ReelIdea], limit: int = 8) -> str:
        reasons = [(r.reason or "").strip() for r in rows[:limit]
                   if r.status == "rejected" and (r.reason or "").strip()]
        return " | ".join(reasons[-limit:])[:800]

    async def record(self, db, job: WorkflowJob, script: dict,
                     angle: dict | None = None,
                     status: str = "generated") -> ReelIdea:
        payload = job.payload or {}
        bank = angle or payload.get("angle") or {}
        if not isinstance(bank, dict):
            bank = {}
        angle_text = (script.get("angle") or bank.get("text")
                      or payload.get("angle_text") or payload.get("topic")
                      or job.movie_title or "")
        row = (await db.execute(
            select(ReelIdea).where(ReelIdea.job_id == job.id))).scalars().first()
        if row is None:
            row = ReelIdea(user_id=str(job.user_id), job_id=job.id)
            db.add(row)
        row.niche = str(payload.get("niche") or "")[:128]
        row.language = str(payload.get("language") or "hi")[:16]
        row.pillar = str(bank.get("pillar")
                         or script.get("angle_pillar")
                         or payload.get("angle_pillar") or "")[:32]
        row.angle_id = str(bank.get("id") or script.get("angle_id")
                           or payload.get("angle_id") or "")[:128]
        row.angle = str(angle_text or "")[:2000]
        row.archetype = str(script.get("angle_archetype")
                            or bank.get("archetype")
                            or payload.get("angle_archetype") or "")[:32]
        row.emotion = str(script.get("angle_emotion")
                          or bank.get("emotion")
                          or payload.get("angle_emotion") or "")[:32]
        row.audience = str(script.get("angle_audience")
                           or bank.get("audience")
                           or payload.get("angle_audience") or "")[:64]
        row.title = str(script.get("title") or "")[:512]
        row.hook = str(script.get("hook") or "")[:1000]
        provider = str(script.get("provider") or "")
        ideation = str(script.get("ideation_provider") or "")
        row.provider = (f"{ideation}>{provider}" if ideation and ideation != provider
                        else provider)[:64]
        row.status = status[:32]
        row.updated_at = datetime.utcnow()
        await db.commit()
        await db.refresh(row)
        return row

    async def record_evaluation(self, db, job: WorkflowJob, script: dict,
                                *, clip_id: str = "") -> ReelEvaluation:
        """Persist the score belonging to the exact script being rendered."""
        row = (await db.execute(
            select(ReelEvaluation).where(ReelEvaluation.job_id == job.id)
        )).scalars().first()
        if row is None:
            row = ReelEvaluation(user_id=str(job.user_id), job_id=job.id)
            db.add(row)
        row.clip_id = str(clip_id or row.clip_id or "")[:32]
        row.quality_score = float(script.get("quality_score") or 0)
        row.hook_score = float(script.get("hook_score") or 0)
        row.rubric_json = dict(script.get("rubric") or {})
        row.candidates_json = list(script.get("candidate_scores") or [])[:4]
        row.hook_formula = str(script.get("hook_formula") or "")[:64]
        row.archetype = str(script.get("angle_archetype") or "")[:32]
        row.provider = str(script.get("provider") or "")[:64]
        row.prompt_version = str(script.get("prompt_version") or "")[:64]
        row.candidate_rank = int(script.get("candidate_rank") or 1)
        row.rewritten = bool(script.get("rewritten"))
        row.updated_at = datetime.utcnow()
        await db.commit()
        await db.refresh(row)
        return row

    async def mark(self, db, job_id: str, status: str, *,
                   reason: str = "", clip_id: str = "") -> None:
        if not job_id:
            return
        row = (await db.execute(
            select(ReelIdea).where(ReelIdea.job_id == str(job_id)))
        ).scalars().first()
        if row is None:
            return
        row.status = status[:32]
        if reason:
            row.reason = reason[:2000]
        if clip_id:
            row.clip_id = str(clip_id)[:32]
        row.updated_at = datetime.utcnow()
        await db.commit()

    async def list_recent(self, db, user_id: str,
                          limit: int = 12) -> list[ReelIdea]:
        return await self.recent(db, user_id, limit)
