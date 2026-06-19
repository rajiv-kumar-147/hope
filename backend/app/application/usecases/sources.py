"""Sources use-case: manual select / upload / URL (myidea.md §5 Module 2)."""

from app.core.storage import Storage
from app.infrastructure.db_models import Source


class SourcesUseCase:
    def __init__(self, storage: Storage) -> None:
        self._storage = storage

    async def create(self, db, *, type: str, title: str, video_url: str = "",
                     metadata: dict | None = None, telegram_file_id: str = "",
                     thumbnail: str = "", score: int = 0,
                     user_id: str = "local") -> Source:
        if type not in ("movie", "youtube", "upload", "telegram", "ai_generated"):
            raise ValueError(f"unknown source type: {type}")
        src = Source(user_id=user_id, type=type, title=title or "Untitled",
                     metadata_json=metadata or {}, video_url=video_url,
                     telegram_file_id=telegram_file_id, thumbnail=thumbnail,
                     virality_score=score)
        db.add(src)
        await db.commit()
        await db.refresh(src)
        return src

    async def upload_bytes(self, filename: str, data: bytes, content_type: str = "video/mp4") -> str:
        if len(data) > 200 * 1024 * 1024:
            raise ValueError("file too large for free tier (max 200MB)")
        return await self._storage.put_bytes(filename, data, content_type)
