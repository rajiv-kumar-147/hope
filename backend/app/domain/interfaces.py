"""Ports (interfaces). Adapters live in app/infrastructure."""

from typing import Protocol

from app.domain.entities import TrendItem


class TrendingProvider(Protocol):
    async def fetch_trending(self, region: str, limit: int) -> list[TrendItem]: ...


class SearchProvider(Protocol):
    async def search(self, query: str, region: str, limit: int) -> list[TrendItem]: ...
