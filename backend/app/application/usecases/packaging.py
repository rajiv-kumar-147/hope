"""Packaging use-case: clip -> viral title/caption/hashtags (myidea.md §5 Module 5).

Context comes from the clip + its master video + prompt (no transcript in
V1). Result is written back to the clip row so publish can use it as-is.
"""

from sqlalchemy import select

from app.application.usecases.clips import clip_out
from app.infrastructure.db_models import Clip, MasterVideo, Prompt
from app.infrastructure.packaging.packager import PLATFORMS, Packager


class PackagingUseCase:
    def __init__(self, packager: Packager) -> None:
        self._packager = packager

    async def package_clip(self, db, clip_id: str,
                           platform: str = "youtube") -> tuple[dict, dict]:
        platform = (platform or "youtube").lower()
        if platform not in PLATFORMS:
            platform = "youtube"
        clip = (await db.execute(select(Clip).where(Clip.id == clip_id))).scalars().first()
        if clip is None:
            raise ValueError("clip not found")
        context = clip.title
        mv = (await db.execute(
            select(MasterVideo).where(MasterVideo.id == clip.master_video_id))).scalars().first()
        if mv is not None:
            prompt = (await db.execute(
                select(Prompt).where(Prompt.id == mv.prompt_id))).scalars().first()
            if prompt is not None:
                context = " | ".join([clip.title, prompt.enhanced or prompt.raw])[:600]
        got = await self._packager.package(clip.title or "Viral clip", context, platform)
        clip.title = got["title"][:512]
        clip.description = got["description"]
        clip.hashtags = ",".join(got["hashtags"])
        await db.commit()
        await db.refresh(clip)
        return clip_out(clip), got
