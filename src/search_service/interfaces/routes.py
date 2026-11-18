"""Controlador FastAPI para o Search Service."""

from __future__ import annotations

from typing import Annotated

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Query
from fastapi import Response
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from pydantic import Field

from search_service.application.use_cases import IndexDocumentUseCase
from search_service.application.use_cases import QueryDocumentsUseCase
from search_service.auth import require_service_token
from search_service.config import Settings
from search_service.domain.models import SearchDocument
from search_service.domain.models import TagRef
from search_service.infrastructure.repositories import SqliteSearchRepository

router = APIRouter(dependencies=[Depends(require_service_token)])
repo = SqliteSearchRepository(Settings.from_env().database_path)


class TagPayload(BaseModel):
    """Structured tag as sent by the monolith backfill (id + name)."""

    id: int | None = None
    name: str = Field(min_length=1, max_length=128)


class IndexRequest(BaseModel):
    document_id: str = Field(min_length=1, max_length=128)
    title: str = Field(min_length=1, max_length=512)
    content: str
    tags: list[str | TagPayload] = Field(default_factory=list, max_length=100)
    correspondent: str | None = Field(default=None, max_length=256)
    document_type: str | None = Field(default=None, max_length=256)
    created: str | None = Field(default=None, max_length=32)
    added: str | None = Field(default=None, max_length=64)
    modified: str | None = Field(default=None, max_length=64)
    owner_id: int | None = None

    def to_document(self) -> SearchDocument:
        tags = [
            TagRef(id=tag.id, name=tag.name)
            if isinstance(tag, TagPayload)
            else TagRef(name=tag)
            for tag in self.tags
        ]
        return SearchDocument(
            document_id=self.document_id,
            title=self.title,
            content=self.content,
            tags=tags,
            correspondent=self.correspondent,
            document_type=self.document_type,
            created=self.created,
            added=self.added,
            modified=self.modified,
            owner_id=self.owner_id,
        )


class IndexResponse(BaseModel):
    status: str
    document_id: str


class SearchResponse(BaseModel):
    total: int
    results: list[dict[str, object]]


class ErrorResponse(BaseModel):
    code: str
    message: str


@router.post("/api/v1/search/index", response_model=IndexResponse)
async def index_document(payload: IndexRequest) -> IndexResponse:
    use_case = IndexDocumentUseCase(repo)
    doc = payload.to_document()
    await use_case.execute(doc)
    return IndexResponse(status="indexed", document_id=doc.document_id)


@router.delete(
    "/api/v1/search/index/{document_id}",
    status_code=204,
    responses={404: {"model": ErrorResponse}},
)
async def delete_document(document_id: str) -> Response:
    """Remove somente a projeção derivada, usado pelo rollback do backfill."""
    if not await repo.delete(document_id):
        return JSONResponse(
            status_code=404,
            content={"code": "document_not_found", "message": "Documento não indexado."},
        )
    return Response(status_code=204)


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
