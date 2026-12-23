"""Controlador FastAPI para o Search Service."""

from __future__ import annotations

import logging
from datetime import date
from typing import Annotated
from typing import Any
from typing import Literal

from fastapi import APIRouter
from fastapi import Depends
from fastapi import Path
from fastapi import Query
from fastapi import Response
from fastapi import Security
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel
from pydantic import Field
from pydantic import ValidationError
from pydantic import field_validator
from pydantic import model_validator

from search_service import audit
from search_service import metrics
from search_service.application.use_cases import ApplyChangeUseCase
from search_service.application.use_cases import BulkIndexDocumentsUseCase
from search_service.application.use_cases import IndexDocumentUseCase
from search_service.application.use_cases import QueryDocumentsUseCase
from search_service.application.use_cases import ReconcileUseCase
from search_service.auth import PROBLEM_MEDIA_TYPE
from search_service.auth import READ_SCOPE
from search_service.auth import WRITE_SCOPE
from search_service.auth import require_service_token
from search_service.config import DEFAULT_BULK_MAX_BYTES
from search_service.config import DEFAULT_BULK_MAX_ITEMS
from search_service.config import DEFAULT_MAX_BODY_BYTES
from search_service.config import DEFAULT_MAX_QUERY_STRING_BYTES
from search_service.config import Settings
from search_service.domain.highlight import query_terms
from search_service.domain.highlight import render_html
from search_service.domain.models import ChangeEvent
from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchFilters
from search_service.domain.models import TagRef
from search_service.domain.versions import parse_version
from search_service.infrastructure.repositories import SqliteSearchRepository
from search_service.rate_limit import enforce_token_rate_limit

logger = logging.getLogger(__name__)

# Field limits shared by the models and, through them, by openapi.yaml.
MAX_CONTENT_CHARS = 5_000_000
MAX_QUERY_CHARS = 512
MAX_TAG_FILTER_VALUES = 50
MAX_TAG_FILTER_CHARS = 128
MAX_DOCUMENT_ID_CHARS = 128
MAX_QUERY_TERMS = 32


class ProblemDetails(BaseModel):
    """RFC 9457 body of the 401/403/503 answers of the service token check."""

    type: str = Field(description="Stable URN identifying the problem.")
    title: str
    status: int
    detail: str


def _problem(description: str, challenge: bool = False) -> dict[str, Any]:
    response: dict[str, Any] = {
        "model": ProblemDetails,
        "description": description,
        "content": {PROBLEM_MEDIA_TYPE: {"schema": {"$ref": PROBLEM_REF}}},
    }
    if challenge:
        response["headers"] = {
            "WWW-Authenticate": {
                "description": (
                    'Bearer challenge: `Bearer realm="search-service"`, plus '
                    '`error="invalid_token"` for a wrong token or '
                    '`error="insufficient_scope", scope="..."` on a 403.'
                ),
                "schema": {"type": "string"},
            }
        }
    return response


def protected(scope: str) -> list[Any]:
    """Authenticate with ``scope``, then count the request for its token."""
    return [
        Security(require_service_token, scopes=[scope]),
        Depends(enforce_token_rate_limit),
    ]


PROBLEM_REF = "#/components/schemas/ProblemDetails"

# Router-level so every protected route documents the same auth outcomes; the
# scope each route needs is declared on the route itself.
router = APIRouter(
    responses={
        401: _problem("Token ausente ou inválido.", challenge=True),
        403: _problem(
            "Token válido, mas sem o escopo exigido pela operação.", challenge=True
        ),
        503: _problem(
            "Nenhum token configurado para o escopo exigido "
            "(SEARCH_SERVICE_READ_TOKEN, SEARCH_SERVICE_WRITE_TOKEN "
            "ou SEARCH_SERVICE_TOKEN)."
        ),
    },
)
_settings = Settings.from_env()
repo = SqliteSearchRepository(_settings.database_path, _settings.db_workers)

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

The text `q` is limited to 512 characters and 32 distinct terms (a longer one
is a `422`), and the whole query string to `SEARCH_MAX_QUERY_STRING_BYTES`
(`414`), so a single request cannot make the engine evaluate an arbitrarily
large expression.

Results are ordered by `score` descending, then `document_id` ascending, so
the order is stable and `offset`/`limit` pages never repeat or skip a row.
`total` counts every match, independent of `limit` and `offset`; an `offset`
at or beyond `total` returns an empty `results` list with the same `total`.
"""


BULK_DESCRIPTION = f"""
Upserts up to `SEARCH_BULK_MAX_ITEMS` documents in one transaction and reports
the outcome of each item, in request order. Every item behaves exactly like
`POST /api/v1/search/index`, so re-sending a batch is idempotent.

A single bad item never aborts the batch: it is reported with
`status: "failed"` and a `reason`, and the remaining items are written. The
response is `200` whenever the batch was processed, even if some items failed;
inspect `failed` and `results`. If the same `document_id` appears more than
once, the last occurrence wins.

An empty `documents` list is rejected with `422`. A batch with more items than
`SEARCH_BULK_MAX_ITEMS` (default {DEFAULT_BULK_MAX_ITEMS}), or a request body larger
than `SEARCH_BULK_MAX_BYTES` (default {DEFAULT_BULK_MAX_BYTES} bytes), is rejected
with `413` and nothing is written.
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
    document_id: str = Field(min_length=1, max_length=MAX_DOCUMENT_ID_CHARS)
    title: str = Field(min_length=1, max_length=512)
    content: str = Field(
        max_length=MAX_CONTENT_CHARS,
        description=f"Searchable text (OCR), up to {MAX_CONTENT_CHARS} characters.",
    )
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


EVENTS_DESCRIPTION = """
Change callback for live sync: the monolith sends one event per Paperless
change (`document.created`, `document.updated`, `document.deleted`).

`version` is the instant of the change in Paperless (the document `modified` for
create/update, the deletion time for delete), ISO-8601; a value without an
offset is read as UTC. An event is applied only when its version is newer than
what the service holds for the document, so delivery is idempotent and
tolerates reordering:

- redelivering an event, or delivering an old one late, returns `200` with
  `result: "ignored"` and `reason: "stale_version"` and leaves the index
  untouched; treat `applied` and `ignored` alike as acknowledged;
- `document.deleted` removes the projection and records a tombstone, which
  rejects older create/update events that arrive afterwards;
- a newer `document.created`/`document.updated` after a delete re-creates the
  document and clears the tombstone.

Create/update events must carry `document` (its `document_id` must match, and
its `modified`, if present, must be the same instant as `version`); a delete
event ignores `document`. Malformed events are rejected with `422` and change
nothing. Authentication is the same service bearer token as the other
endpoints.
"""


class ChangeEventRequest(BaseModel):
    """One document change sent by the monolith."""

    event_id: str | None = Field(
        default=None,
        max_length=128,
        description="Optional sender id, echoed back for tracing.",
    )
    type: Literal["document.created", "document.updated", "document.deleted"]
    document_id: str = Field(min_length=1, max_length=128)
    version: str = Field(
        min_length=1,
        max_length=64,
        description=(
            "ISO-8601 instant of the change in Paperless; compared as an instant."
        ),
    )
    document: IndexRequest | None = Field(
        default=None,
        description=(
            "Full projection, required for created/updated and ignored for deleted."
        ),
    )

    @field_validator("version")
    @classmethod
    def _version_is_an_instant(cls, value: str) -> str:
        if parse_version(value) is None:
            raise ValueError("version must be an ISO-8601 date-time")
        return value

    @model_validator(mode="after")
    def _upsert_carries_a_consistent_document(self) -> ChangeEventRequest:
        if self.type == "document.deleted":
            return self
        if self.document is None:
            raise ValueError(f"{self.type} requires a document")
        if self.document.document_id != self.document_id:
            raise ValueError("document.document_id must match document_id")
        if self.document.modified is not None and parse_version(
            self.document.modified
        ) != parse_version(self.version):
            raise ValueError("document.modified must be the same instant as version")
        return self

    def to_change(self) -> ChangeEvent:
        version = parse_version(self.version)
        assert version is not None  # guaranteed by the validator
        if self.type == "document.deleted":
            return ChangeEvent(
                kind="delete", document_id=self.document_id, version=version
            )
        assert self.document is not None  # guaranteed by the validator
        return ChangeEvent(
            kind="upsert",
            document_id=self.document_id,
            version=version,
            document=self.document.to_document(),
        )


class ChangeEventResponse(BaseModel):
    event_id: str | None = Field(default=None, description="The event_id sent, if any.")
    document_id: str
    type: str
    result: Literal["applied", "ignored"]
    reason: str | None = Field(
        default=None,
        description="Why the event was ignored, e.g. stale_version; null if applied.",
    )


RECONCILE_DESCRIPTION = """
Answers "what does the service know?" so the monolith can find what it missed.
Pages through every projection ordered by `document_id`, with its `version`
(the stored `modified`; null if it was never set) and `updated_at` (when the
service last wrote it, UTC). Deletions recorded by `document.deleted` events
appear with `deleted: true` and the deletion `version`, unless
`include_deleted=false`.

Paginate with the cursor: pass the previous `next_after` as `after` until
`next_after` is null. The cursor is the last `document_id` returned, so the walk
stays correct while documents are added or removed between pages. Diff the
result against Paperless: ids Paperless has but the listing lacks (or lists as
deleted, or with an older `version`) need a create/update event or a backfill;
live ids Paperless no longer has need a delete event.
"""


class ProjectionItem(BaseModel):
    document_id: str
    version: str | None = Field(
        default=None,
        description=(
            "Stored source version (modified); the deletion version if deleted."
        ),
    )
    updated_at: str = Field(
        description="When the service last wrote this entry, ISO-8601 UTC."
    )
    deleted: bool = Field(description="True for a tombstone left by a delete event.")


class ReconcileResponse(BaseModel):
    items: list[ProjectionItem]
    next_after: str | None = Field(
        default=None,
        description="Pass as `after` to get the next page; null on the last page.",
    )


class BulkIndexRequest(BaseModel):
    """Batch of documents; each item is validated on its own."""

    documents: list[Any] = Field(
        min_length=1,
        description=(
            "Documents to upsert, each shaped like the single index payload. "
            "Items are validated individually, so an invalid item is reported "
            "as failed without rejecting the rest. The maximum batch size is "
            "configured with SEARCH_BULK_MAX_ITEMS "
            f"(default {DEFAULT_BULK_MAX_ITEMS})."
        ),
        json_schema_extra={
            "items": {"$ref": "#/components/schemas/IndexRequest"},
            # The cap is configured at runtime, so it cannot be a fixed maxItems.
            "x-max-items-env": "SEARCH_BULK_MAX_ITEMS",
            "x-max-items-default": DEFAULT_BULK_MAX_ITEMS,
        },
    )


class BulkItemResult(BaseModel):
    """Outcome of one batch item, in the same position it was sent."""

    index: int = Field(description="Zero-based position of the item in the request.")
    document_id: str | None = Field(
        default=None,
        description="Item document_id, or null when it could not be read.",
    )
    status: Literal["indexed", "failed"]
    reason: str | None = Field(
        default=None,
        description="Why the item failed; null when it was indexed.",
    )


class BulkIndexResponse(BaseModel):
    total: int = Field(description="Number of items received.")
    indexed: int = Field(description="Items upserted successfully.")
    failed: int = Field(description="Items rejected; see their reason.")
    results: list[BulkItemResult]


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


# Raised by middleware before routing, so every protected route can answer it.
router.responses[414] = {
    "model": ErrorResponse,
    "description": (
        "The query string is longer than SEARCH_MAX_QUERY_STRING_BYTES "
        f"(default {DEFAULT_MAX_QUERY_STRING_BYTES} bytes); code "
        "query_string_too_long."
    ),
}

router.responses[429] = {
    "model": ErrorResponse,
    "description": (
        "Too many requests from this client address (SEARCH_RATE_LIMIT_IP_REQUESTS) "
        "or with this token (SEARCH_RATE_LIMIT_TOKEN_REQUESTS) in the current "
        "window; code rate_limited. Wait `Retry-After` seconds."
    ),
    "headers": {
        "Retry-After": {
            "description": "Seconds until the current window ends.",
            "schema": {"type": "integer", "minimum": 1},
        },
        "RateLimit-Limit": {
            "description": "Requests allowed per window by the exceeded budget.",
            "schema": {"type": "integer"},
        },
        "RateLimit-Remaining": {
            "description": "Always 0 on a 429.",
            "schema": {"type": "integer"},
        },
        "RateLimit-Reset": {
            "description": "Same as Retry-After.",
            "schema": {"type": "integer"},
        },
    },
}

BODY_TOO_LARGE: dict[int | str, dict[str, Any]] = {
    413: {
        "model": ErrorResponse,
        "description": (
            "The request body is larger than SEARCH_MAX_BODY_BYTES "
            f"(default {DEFAULT_MAX_BODY_BYTES} bytes); code payload_too_large. "
            "Nothing is read past the limit and nothing is written."
        ),
    }
}


@router.post(
    "/api/v1/search/index",
    dependencies=protected(WRITE_SCOPE),
    responses=BODY_TOO_LARGE,
    response_model=IndexResponse,
    summary="Indexa um documento para busca textual",
)
async def index_document(payload: IndexRequest) -> IndexResponse:
    use_case = IndexDocumentUseCase(repo)
    doc = payload.to_document()
    try:
        await use_case.execute(doc)
    except Exception:
        metrics.operation("index", "failure")
        raise
    metrics.operation("index", "success")
    audit.note([doc.document_id])
    return IndexResponse(status="indexed", document_id=doc.document_id)


def _describe_validation_error(error: ValidationError) -> str:
    """Compact, value-free summary: ``title: String should have at least 1...``."""
    problems = [
        f"{'.'.join(str(part) for part in item['loc'])}: {item['msg']}"
        for item in error.errors()
    ]
    return "; ".join(problems)[:500]


@router.post(
    "/api/v1/search/events",
    dependencies=protected(WRITE_SCOPE),
    responses=BODY_TOO_LARGE,
    response_model=ChangeEventResponse,
    summary="Recebe um evento de mudança de documento do monólito",
    description=EVENTS_DESCRIPTION,
)
async def receive_change_event(payload: ChangeEventRequest) -> ChangeEventResponse:
    try:
        result = await ApplyChangeUseCase(repo).execute(payload.to_change())
    except Exception:
        metrics.operation("change_event", "failure")
        raise
    metrics.operation("change_event", "success" if result.applied else "ignored")
    audit.note(
        [payload.document_id],
        event_type=payload.type,
        event_id=payload.event_id,
        applied=result.applied,
    )
    return ChangeEventResponse(
        event_id=payload.event_id,
        document_id=payload.document_id,
        type=payload.type,
        result="applied" if result.applied else "ignored",
        reason=result.reason,
    )


@router.get(
    "/api/v1/search/reconcile",
    dependencies=protected(WRITE_SCOPE),
    response_model=ReconcileResponse,
    summary="Lista o que o serviço conhece para o monólito reconciliar",
    description=RECONCILE_DESCRIPTION,
)
async def reconcile_projections(
    after: Annotated[
        str | None,
        Query(
            max_length=128,
            description="Cursor: the last document_id of the previous page.",
        ),
    ] = None,
    limit: Annotated[
        int,
        Query(ge=1, le=1000, description="Page size (1..1000)."),
    ] = 500,
    include_deleted: Annotated[
        bool,
        Query(description="Also list tombstones left by delete events."),
    ] = True,
) -> ReconcileResponse:
    page = await ReconcileUseCase(repo).execute(after, limit, include_deleted)
    audit.note(returned=len(page.items), limit=limit, paged=after is not None)
    return ReconcileResponse(
        items=[
            ProjectionItem(
                document_id=item.document_id,
                version=item.version,
                updated_at=item.updated_at,
                deleted=item.deleted,
            )
            for item in page.items
        ],
        next_after=page.next_after,
    )


@router.post(
    "/api/v1/search/index/bulk",
    dependencies=protected(WRITE_SCOPE),
    response_model=BulkIndexResponse,
    responses={
        413: {
            "model": ErrorResponse,
            "description": (
                "Too many items (code batch_too_large) or a body over "
                "SEARCH_BULK_MAX_BYTES (code payload_too_large); nothing is written."
            ),
        }
    },
    summary="Indexa vários documentos em um único lote",
    description=BULK_DESCRIPTION,
)
async def bulk_index_documents(
    payload: BulkIndexRequest,
) -> BulkIndexResponse | JSONResponse:
    limit = Settings.from_env().bulk_max_items
    if len(payload.documents) > limit:
        return JSONResponse(
            status_code=413,
            content={
                "code": "batch_too_large",
                "message": (
                    f"O lote tem {len(payload.documents)} documentos; "
                    f"o máximo é {limit}."
                ),
            },
        )

    results: list[BulkItemResult | None] = [None] * len(payload.documents)
    accepted: list[tuple[int, SearchDocument]] = []
    for position, raw in enumerate(payload.documents):
        document_id = raw.get("document_id") if isinstance(raw, dict) else None
        try:
            if not isinstance(raw, dict):
                raise ValueError("item must be a JSON object")
            accepted.append((position, IndexRequest.model_validate(raw).to_document()))
        except (ValidationError, ValueError) as error:
            reason = (
                _describe_validation_error(error)
                if isinstance(error, ValidationError)
                else str(error)
            )
            results[position] = BulkItemResult(
                index=position,
                document_id=document_id if isinstance(document_id, str) else None,
                status="failed",
                reason=reason,
            )

    outcomes = await BulkIndexDocumentsUseCase(repo).execute(
        [document for _, document in accepted]
    )
    for (position, document), outcome in zip(accepted, outcomes, strict=True):
        results[position] = BulkItemResult(
            index=position,
            document_id=document.document_id,
            status="indexed" if outcome.indexed else "failed",
            reason=outcome.error,
        )

    items = [result for result in results if result is not None]
    indexed = sum(1 for item in items if item.status == "indexed")
    metrics.operation("bulk_item", "success", indexed)
    metrics.operation("bulk_item", "failure", len(items) - indexed)
    audit.note(
        [item.document_id for item in items if item.document_id is not None],
        document_count=len(items),
        indexed=indexed,
        failed=len(items) - indexed,
    )
    return BulkIndexResponse(
        total=len(items),
        indexed=indexed,
        failed=len(items) - indexed,
        results=items,
    )


@router.delete(
    "/api/v1/search/index/{document_id}",
    dependencies=protected(WRITE_SCOPE),
    status_code=204,
    responses={404: {"model": ErrorResponse, "description": "Documento não indexado."}},
    summary="Remove uma projeção do índice para rollback",
)
async def delete_document(
    document_id: Annotated[str, Path(min_length=1, max_length=MAX_DOCUMENT_ID_CHARS)],
) -> Response:
    """Remove somente a projeção derivada, usado pelo rollback do backfill."""
    deleted = await repo.delete(document_id)
    metrics.operation("delete", "success" if deleted else "not_found")
    if not deleted:
        return JSONResponse(
            status_code=404,
            content={
                "code": "document_not_found",
                "message": "Documento não indexado.",
            },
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
    dependencies=protected(READ_SCOPE),
    response_model=SearchResponse,
    summary="Executa busca textual nos documentos indexados",
    description=QUERY_DESCRIPTION,
)
async def query_documents(
    q: Annotated[
        str,
        Query(
            min_length=1,
            max_length=MAX_QUERY_CHARS,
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
        list[Annotated[str, Field(max_length=MAX_TAG_FILTER_CHARS)]] | None,
        Query(
            max_length=MAX_TAG_FILTER_VALUES,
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
    if len(query_terms(q)) > MAX_QUERY_TERMS:
        raise RequestValidationError(
            [
                {
                    "type": "too_long",
                    "loc": ("query", "q"),
                    "msg": f"q has more than {MAX_QUERY_TERMS} distinct terms",
                    "input": q,
                }
            ]
        )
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
    page = await use_case.execute(q, limit=limit, filters=filters, offset=offset)
    metrics.query_matches.observe(page.total)
    logger.debug(
        "query executed",
        extra={
            "fields": {
                "q_chars": len(q),
                "terms": len(query_terms(q)),
                "title_only": title_only,
                "filters": sorted(
                    name
                    for name, value in (
                        ("tags", filters.tags),
                        ("correspondent", correspondent),
                        ("document_type", document_type),
                        ("created_after", created_after),
                        ("created_before", created_before),
                    )
                    if value
                ),
                "limit": limit,
                "offset": offset,
                "returned": len(page.hits),
                "total": page.total,
            }
        },
    )
    audit.note(
        q_chars=len(q),
        terms=len(query_terms(q)),
        limit=limit,
        offset=offset,
        returned=len(page.hits),
        total=page.total,
    )
    results = [
        SearchResult(
            document_id=hit.document_id,
            title=hit.title,
            score=hit.score,
            snippet=hit.snippet,
            highlights=Highlights(
                title=[HighlightRange(start=s, end=e) for s, e in hit.title_ranges],
                snippet=[HighlightRange(start=s, end=e) for s, e in hit.snippet_ranges],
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
