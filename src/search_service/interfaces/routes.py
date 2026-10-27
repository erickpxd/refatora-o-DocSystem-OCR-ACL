"""Controlador FastAPI para o Search Service."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Header
from fastapi import HTTPException
from fastapi import Query
from pydantic import BaseModel

from search_service.application.use_cases import IndexDocumentUseCase
from search_service.application.use_cases import QueryDocumentsUseCase
from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchHit
from search_service.infrastructure.repositories import InMemorySearchRepository

router = APIRouter()
repo = InMemorySearchRepository()


class IndexRequest(BaseModel):
    document_id: str
    title: str
    content: str
    tags: list[str] = []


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
