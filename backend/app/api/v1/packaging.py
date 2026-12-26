"""Packaging endpoint (myidea.md §5 Module 5).

POST /clips/{clip_id}/package {platform} -> packaged clip + provider used.
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_db, get_packaging_uc, ok

router = APIRouter(tags=["packaging"])


class PackageIn(BaseModel):
    platform: str = "youtube"
    full_url: str = ""
    series: str = ""
    part: int = 0


@router.post("/clips/{clip_id}/package")
async def package_clip(clip_id: str, body: PackageIn,
                       db: AsyncSession = Depends(get_db),
                       uc=Depends(get_packaging_uc)):
    try:
        clip, got = await uc.package_clip(
            db, clip_id, body.platform, full_url=body.full_url,
            series=body.series, part=body.part)
        return ok({"clip": clip, "title": got["title"],
                   "description": got["description"],
                   "hashtags": got["hashtags"], "cta": got["cta"],
                   "best_post_time": got["best_post_time"],
                   "part": got.get("part", 0),
                   "full_url": got.get("full_url", ""),
                   "llm": got.get("provider", "template")})
    except Exception as exc:
        return fail("package_failed", str(exc)[:500])
