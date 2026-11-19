"""Controlador FastAPI para o Search Service."""

from __future__ import annotations

from datetime import date
from typing import Annotated
from typing import Literal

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
from search_service.domain.highlight import render_html
from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchFilters
from search_service.domain.models import TagRef
from search_service.infrastructure.repositories import SqliteSearchRepository

router = APIRouter(dependencies=[Depends(require_service_token)])
repo = SqliteSearchRepository(Settings.from_env().database_path)

QUERY_DESCRIPTION = """
Free-text terms plus optional filters, combined with **AND semantics**:
a document is returned only when every supplied filter accepts it *and* the
text query matches it. Text terms are matched case- and accent-insensitively as
word prefixes over the searchable text (title, content, tag names,
correspondent and document type), or over the title alone when
`title_only=true`. A document matches when it contains any term, and results
are ranked by BM25 relevance, so rarer terms and documents matching more terms
rank first; matches in the title, tags, correspondent and document type weigh
more than matches in the body.

Tag values may be repeated (`?tags=a&tags=b`) or comma-separated
(`?tags=a,b`), matching the monolith `ObjectFilter` style; each value matches
a tag by id (numeric) or by name (case-insensitive). Date bounds are inclusive
and mirror the monolith `created__date__gte` / `created__date__lte`; documents
without a `created` date are excluded by any date filter.

Results are ordered by `score` descending, then `document_id` ascending, so
the order is stable and `offset`/`limit` pages never repeat or skip a row.
`total` counts every match, independent of `limit` and `offset`; an `offset`
at or beyond `total` returns an empty `results` list with the same `total`.
"""


class TagPayload(BaseModel):
    """Structured tag as sent by the monolith backfill (id + name)."""

    id: int | None = None
    name: str = Field(min_length=1, max_length=128)


class TagReference(BaseModel):
    """Structured tag echoed back in query results."""

    id: int | None = None
    name: str = ""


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


class HighlightRange(BaseModel):
    """Half-open ``[start, end)`` match range, in Unicode code points."""

    start: int
    end: int


class Highlights(BaseModel):
    """Match ranges into the ``title`` and ``snippet`` strings of a result."""

    title: list[HighlightRange] = Field(default_factory=list)
    snippet: list[HighlightRange] = Field(default_factory=list)


class SearchResult(BaseModel):
    """Result row with the metadata needed to render a monolith-like list."""

    document_id: str
    title: str
    score: float
    snippet: str
    highlights: Highlights = Field(default_factory=Highlights)
    title_html: str = Field(
        default="",
        description=(
            "HTML-escaped title with matches wrapped in <em>; safe for innerHTML."
        ),
    )
    snippet_html: str = Field(
        default="",
        description=(
            "HTML-escaped snippet with matches wrapped in <em>; safe for innerHTML."
        ),
    )
    matched_fields: list[str] = Field(
        default_factory=list,
        description=(
            "Fields that matched the query: title, content, tags, "
            "correspondent, document_type."
        ),
    )
    tags: list[TagReference] = Field(default_factory=list)
    correspondent: str | None = None
    document_type: str | None = None
    created: str | None = None
    added: str | None = None
    modified: str | None = None
    owner_id: int | None = None


class SearchResponse(BaseModel):
    total: int = Field(
        description=(
            "Number of documents matching the query and filters, "
            "independent of limit and offset."
        ),
    )
    limit: int = Field(description="Page size applied to this response.")
    offset: int = Field(description="Number of ranked matches skipped.")
    results: list[SearchResult]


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


def _split_tag_values(values: list[str] | None) -> list[str]:
    """Accepts repeated and comma-separated tag values (monolith style)."""
    return [
        value.strip()
        for raw in values or []
        for value in raw.split(",")
        if value.strip()
    ]


@router.get(
    "/api/v1/search/query",
    response_model=SearchResponse,
    description=QUERY_DESCRIPTION,
)
async def query_documents(
    q: Annotated[
        str,
        Query(
            min_length=1,
            description=(
                "Free-text terms; case- and accent-insensitive word prefixes "
                "matched over the searchable text (title, content, tag names, "
                "correspondent and document type) or over the title alone when "
                "title_only=true."
            ),
        ),
    ],
    limit: Annotated[
        int,
        Query(ge=1, le=100, description="Maximum number of results (1..100)."),
    ] = 10,
    offset: Annotated[
        int,
        Query(
            ge=0,
            description=(
                "Number of ranked matches to skip before the page starts "
                "(>= 0). An offset at or beyond total yields no results."
            ),
        ),
    ] = 0,
    tags: Annotated[
        list[str] | None,
        Query(
            description=(
                "Tag filter, repeatable and/or comma-separated. Each value "
                "matches a tag by id (numeric) or by name (case-insensitive)."
            ),
        ),
    ] = None,
    tags_match: Annotated[
        Literal["all", "any"],
        Query(
            description=(
                "How several tag values combine: 'all' requires every value "
                "(monolith tags__id__all), 'any' requires at least one "
                "(monolith tags__id__in)."
            ),
        ),
    ] = "all",
    correspondent: Annotated[
        str | None,
        Query(
            max_length=256,
            description=(
                "Correspondent filter: case-insensitive exact match on the "
                "indexed correspondent name."
            ),
        ),
    ] = None,
    document_type: Annotated[
        str | None,
        Query(
            max_length=256,
            description=(
                "Document type filter: case-insensitive exact match on the "
                "indexed document type name."
            ),
        ),
    ] = None,
    created_after: Annotated[
        date | None,
        Query(
            description=(
                "Inclusive lower bound for the document created date "
                "(YYYY-MM-DD), like the monolith created__date__gte. "
                "Documents without a created date are excluded."
            ),
        ),
    ] = None,
    created_before: Annotated[
        date | None,
        Query(
            description=(
                "Inclusive upper bound for the document created date "
                "(YYYY-MM-DD), like the monolith created__date__lte. "
                "Documents without a created date are excluded."
            ),
        ),
    ] = None,
    title_only: Annotated[
        bool,
        Query(
            description=(
                "Restricts the free-text match to the title (monolith title "
                "search mode); filters still apply."
            ),
        ),
    ] = False,
) -> SearchResponse:
    use_case = QueryDocumentsUseCase(repo)
    filters = SearchFilters(
        tags=_split_tag_values(tags),
        tags_match=tags_match,
        correspondent=correspondent,
        document_type=document_type,
        created_after=created_after,
        created_before=created_before,
        title_only=title_only,
    )
    page = await use_case.execute(
        q, limit=limit, filters=filters, offset=offset
    )
    results = [
        SearchResult(
            document_id=hit.document_id,
            title=hit.title,
            score=hit.score,
            snippet=hit.snippet,
            highlights=Highlights(
                title=[HighlightRange(start=s, end=e) for s, e in hit.title_ranges],
                snippet=[
                    HighlightRange(start=s, end=e) for s, e in hit.snippet_ranges
                ],
            ),
            title_html=render_html(hit.title, hit.title_ranges),
            snippet_html=render_html(hit.snippet, hit.snippet_ranges),
            matched_fields=hit.matched_fields,
            tags=[TagReference(id=tag.id, name=tag.name) for tag in hit.tags],
            correspondent=hit.correspondent,
            document_type=hit.document_type,
            created=hit.created,
            added=hit.added,
            modified=hit.modified,
            owner_id=hit.owner_id,
        )
        for hit in page.hits
    ]
    return SearchResponse(
        total=page.total,
        limit=limit,
        offset=offset,
        results=results,
    )
