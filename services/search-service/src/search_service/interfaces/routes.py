"""Controlador FastAPI para o Search Service."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Query
from pydantic import BaseModel
from pydantic import Field

from search_service.application.use_cases import IndexDocumentUseCase
from search_service.application.use_cases import QueryDocumentsUseCase
from search_service.auth import require_service_token
from search_service.config import Settings
from search_service.domain.models import SearchDocument
from search_service.infrastructure.repositories import SqliteSearchRepository

router = APIRouter(dependencies=[Depends(require_service_token)])
repo = SqliteSearchRepository(Settings.from_env().database_path)


class IndexRequest(BaseModel):
    document_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=512)
    content: str
    tags: list[str] = Field(default_factory=list, max_length=100)


class IndexResponse(BaseModel):
    status: str
    document_id: str


class SearchResponse(BaseModel):
    total: int
    results: list[dict[str, object]]


@router.post("/api/v1/search/index", response_model=IndexResponse)
async def index_document(payload: IndexRequest) -> IndexResponse:
    use_case = IndexDocumentUseCase(repo)
    doc = SearchDocument(
        document_id=payload.document_id,
        title=payload.title,
        content=payload.content,
        tags=payload.tags,
    )
    await use_case.execute(doc)
    return IndexResponse(status="indexed", document_id=doc.document_id)


@router.get("/api/v1/search/query", response_model=SearchResponse)
async def query_documents(
    q: Annotated[str, Query(min_length=1)],
    limit: Annotated[int, Query(ge=1, le=100)] = 10,
) -> SearchResponse:
    use_case = QueryDocumentsUseCase(repo)
    hits = await use_case.execute(q, limit=limit)
    formatted = [
        {
            "document_id": h.document_id,
            "title": h.title,
            "score": h.score,
            "snippet": h.snippet,
        }
        for h in hits
    ]
    return SearchResponse(total=len(formatted), results=formatted)
