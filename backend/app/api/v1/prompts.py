"""Prompts endpoints (myidea.md §8).

POST /prompts/from-trend {trend:{id,title,overview,source}, style, ratio}
POST /prompts/enhance {prompt_id?, raw, trend_context, style, ratio}
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_db, get_prompts_uc, ok
from app.application.usecases.prompts import prompt_out
from app.core.config import get_settings

router = APIRouter(tags=["prompts"])


class TrendIn(BaseModel):
    id: str = ""
    title: str = ""
    overview: str = ""
    source: str = ""


class FromTrendIn(BaseModel):
    trend: TrendIn
    style: str = ""
    ratio: str = "9:16"


class EnhanceIn(BaseModel):
    prompt_id: str = ""
    raw: str = ""
    trend_context: str = ""
    style: str = "Cinematic"
    ratio: str = "9:16"


@router.post("/prompts/from-trend")
async def from_trend(body: FromTrendIn, db: AsyncSession = Depends(get_db),
                     uc=Depends(get_prompts_uc)):
    try:
        row, extra = await uc.from_trend(
            db, trend=body.trend.model_dump(), style=body.style,
            ratio=body.ratio, user_id=get_settings().DEFAULT_USER_ID)
        return ok({"prompt": prompt_out(row), **extra})
    except Exception as exc:
        return fail("from_trend_failed", str(exc)[:500])


@router.post("/prompts/enhance")
async def enhance(body: EnhanceIn, db: AsyncSession = Depends(get_db),
                  uc=Depends(get_prompts_uc)):
    try:
        row, got = await uc.enhance(
            db, prompt_id=body.prompt_id, raw=body.raw,
            trend_context=body.trend_context, style=body.style,
            ratio=body.ratio, user_id=get_settings().DEFAULT_USER_ID)
        return ok({"prompt": prompt_out(row), "enhanced": got["enhanced"],
                   "shot_list": got.get("shot_list", []),
                   "viral_keywords": got.get("viral_keywords", []),
                   "llm": got.get("provider", "template"),
                   **({"fallback_reason": got["fallback_reason"]}
                      if "fallback_reason" in got else {})})
    except Exception as exc:
        return fail("enhance_failed", str(exc)[:500])
