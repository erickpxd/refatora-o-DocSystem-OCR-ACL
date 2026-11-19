"""Casos de uso para indexação e consulta textual."""

from __future__ import annotations

from search_service.domain.models import ChangeEvent
from search_service.domain.models import ChangeResult
from search_service.domain.models import IndexOutcome
from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchFilters
from search_service.domain.models import SearchIndexRepository
from search_service.domain.models import SearchPage


class IndexDocumentUseCase:
    def __init__(self, repo: SearchIndexRepository) -> None:
        self._repo = repo

    async def execute(self, doc: SearchDocument) -> None:
        await self._repo.index(doc)


class BulkIndexDocumentsUseCase:
    def __init__(self, repo: SearchIndexRepository) -> None:
        self._repo = repo

    async def execute(self, docs: list[SearchDocument]) -> list[IndexOutcome]:
        if not docs:
            return []
        return await self._repo.index_many(docs)


class ApplyChangeUseCase:
    def __init__(self, repo: SearchIndexRepository) -> None:
        self._repo = repo

    async def execute(self, event: ChangeEvent) -> ChangeResult:
        return await self._repo.apply_change(event)


class QueryDocumentsUseCase:
    def __init__(self, repo: SearchIndexRepository) -> None:
        self._repo = repo

    async def execute(
        self,
        query: str,
        limit: int = 10,
        filters: SearchFilters | None = None,
        offset: int = 0,
    ) -> SearchPage:
        return await self._repo.search(query, limit, filters, offset)
