"""Telegram endpoints (myidea.md §5 Module 2).

POST /telegram/friend/search  {query, bot?} -> job (awaiting_selection + options)
POST /telegram/friend/select  {job_id, option_key} -> job (done + source_id)
POST /telegram/channel/fetch  {file_id, title?} -> job (done + source_id)
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, Field
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.v1.deps import fail, get_channel_uc, get_db, get_friend_uc, ok
from app.core.config import get_settings

router = APIRouter(tags=["telegram"])


class FriendSearchIn(BaseModel):
    query: str = Field(min_length=1, max_length=200)
    bot: str = ""


class FriendSelectIn(BaseModel):
    job_id: str
    option_key: str


class ChannelFetchIn(BaseModel):
    file_id: str = Field(min_length=1, max_length=512)
    title: str = Field(default="", max_length=512)


def _job_out(job) -> dict:
    return {"id": job.id, "type": job.type, "status": job.status,
            "progress": job.progress, "payload": job.payload,
            "result": job.result, "error": job.error,
            "checkpoint": job.checkpoint}


@router.post("/telegram/friend/search")
async def friend_search(body: FriendSearchIn, db: AsyncSession = Depends(get_db),
                        uc=Depends(get_friend_uc)):
    try:
        s = get_settings()
        job = await uc.search(db, body.query, body.bot or s.FRIEND_BOT_USERNAME, s.DEFAULT_USER_ID)
        return ok(_job_out(job))
    except Exception as exc:
        return fail("friend_search_failed", str(exc)[:1000])


@router.post("/telegram/friend/select")
async def friend_select(body: FriendSelectIn, db: AsyncSession = Depends(get_db),
                        uc=Depends(get_friend_uc)):
    try:
        job = await uc.select(db, body.job_id, body.option_key)
        return ok(_job_out(job))
    except Exception as exc:
        return fail("friend_select_failed", str(exc)[:1000])


@router.post("/telegram/channel/fetch")
async def channel_fetch(body: ChannelFetchIn, db: AsyncSession = Depends(get_db),
                        uc=Depends(get_channel_uc)):
    try:
        s = get_settings()
        job = await uc.fetch(db, body.file_id, body.title, s.DEFAULT_USER_ID)
        return ok(_job_out(job))
    except Exception as exc:
        return fail("channel_fetch_failed", str(exc)[:1000])
