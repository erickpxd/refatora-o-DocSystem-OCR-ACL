"""Casos de uso para indexação e consulta textual."""

from __future__ import annotations

from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchFilters
from search_service.domain.models import SearchHit
from search_service.domain.models import SearchIndexRepository


class IndexDocumentUseCase:
    def __init__(self, repo: SearchIndexRepository) -> None:
        self._repo = repo

    async def execute(self, doc: SearchDocument) -> None:
        await self._repo.index(doc)


class QueryDocumentsUseCase:
    def __init__(self, repo: SearchIndexRepository) -> None:
        self._repo = repo

    async def execute(
        self,
        query: str,
        limit: int = 10,
        filters: SearchFilters | None = None,
    ) -> list[SearchHit]:
        return await self._repo.search(query, limit, filters)
