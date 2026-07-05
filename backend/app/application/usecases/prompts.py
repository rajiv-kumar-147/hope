"""Prompts use-case: from-trend prefill + LLM enhance (myidea.md §5 Module 3)."""

from datetime import datetime

from sqlalchemy import select

from app.infrastructure.db_models import Prompt
from app.infrastructure.llm.factory import EnhanceFactory, keywords_of


class PromptsUseCase:
    def __init__(self, enhancer: EnhanceFactory) -> None:
        self._enhancer = enhancer

    async def from_trend(self, db, *, trend: dict, style: str = "",
                         ratio: str = "9:16", user_id: str = "local") -> tuple[Prompt, dict]:
        title = (trend.get("title") or "Untitled")[:200]
        overview = (trend.get("overview") or "")[:300]
        source = trend.get("source") or ""
        trend_id = str(trend.get("id") or "")[:128]
        suggestion = f"{title} — viral {style or 'cinematic'} remake" + (
            f": {overview[:120]}" if overview else "")
        keywords = keywords_of(title, overview)
        if ratio not in ("16:9", "9:16", "1:1"):
            ratio = "9:16"
        row = Prompt(user_id=user_id, trend_id=trend_id, raw=suggestion,
                     enhanced="", style=style[:64], ratio=ratio)
        db.add(row)
        await db.commit()
        await db.refresh(row)
        return row, {"suggestion": suggestion, "keywords": keywords, "source": source}

    async def enhance(self, db, *, prompt_id: str = "", raw: str = "",
                      trend_context: str = "", style: str = "Cinematic",
                      ratio: str = "9:16", user_id: str = "local") -> tuple[Prompt, dict]:
        style = (style or "Cinematic")[:64]
        if ratio not in ("16:9", "9:16", "1:1"):
            ratio = "9:16"
        row = None
        if prompt_id:
            row = (await db.execute(select(Prompt).where(Prompt.id == prompt_id))).scalars().first()
            if row is None:
                raise ValueError("prompt not found")
            if raw.strip():
                row.raw = raw[:2000]
        if row is None:
            if not raw.strip():
                raise ValueError("raw prompt is empty")
            row = Prompt(user_id=user_id, trend_id="", raw=raw[:2000],
                         enhanced="", style=style, ratio=ratio)
            db.add(row)
        got = await self._enhancer.enhance(row.raw, trend_context, style)
        row.enhanced = got["enhanced"][:2000]
        row.style = style
        row.ratio = ratio
        row.created_at = row.created_at  # keep original timestamp
        await db.commit()
        await db.refresh(row)
        return row, got


def prompt_out(row: Prompt) -> dict:
    return {"id": row.id, "trend_id": row.trend_id, "raw": row.raw,
            "enhanced": row.enhanced, "style": row.style, "ratio": row.ratio}
