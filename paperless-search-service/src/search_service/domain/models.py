"""Search domain entities and repository port."""

from __future__ import annotations

from abc import ABC
from abc import abstractmethod
from dataclasses import dataclass
from dataclasses import field
from datetime import date
from datetime import datetime
from typing import Literal


@dataclass
class TagRef:
    """Structured Paperless tag: id when known plus the tag name."""

    id: int | None = None
    name: str = ""


@dataclass
class SearchDocument:
    """Search projection mirroring the Paperless document fields."""

    document_id: str
    title: str
    content: str
    tags: list[TagRef] = field(default_factory=list)
    correspondent: str | None = None
    document_type: str | None = None
    created: str | None = None
    added: str | None = None
    modified: str | None = None
    owner_id: int | None = None

    @property
    def tag_names(self) -> list[str]:
        return [tag.name for tag in self.tags if tag.name]


@dataclass
class SearchFilters:
    """Filter criteria combined with the free-text query using AND semantics.

    ``tags_match`` selects how several tag values relate to each other:
    ``"all"`` (every value must match, like the monolith ``tags__id__all``) or
    ``"any"`` (at least one value must match, like ``tags__id__in``).
    """

    tags: list[str] = field(default_factory=list)
    tags_match: str = "all"
    correspondent: str | None = None
    document_type: str | None = None
    created_after: date | None = None
    created_before: date | None = None
    title_only: bool = False


@dataclass
class SearchHit:
    """Ranked result carrying the metadata echoed back to the caller."""

    document_id: str
    title: str
    score: float
    snippet: str
    tags: list[TagRef] = field(default_factory=list)
    correspondent: str | None = None
    document_type: str | None = None
    created: str | None = None
    added: str | None = None
    modified: str | None = None
    owner_id: int | None = None
    # ``[start, end)`` match offsets, in code points, into ``title`` and
    # ``snippet`` (for highlighting) and the fields the query matched.
    title_ranges: list[tuple[int, int]] = field(default_factory=list)
    snippet_ranges: list[tuple[int, int]] = field(default_factory=list)
    matched_fields: list[str] = field(default_factory=list)


@dataclass
class SearchPage:
    """One page of ranked hits plus the size of the full match set.

    ``total`` counts every document matching the query and filters, not just
    the hits returned in this page, so callers can render "N results".
    """

    total: int
    hits: list[SearchHit] = field(default_factory=list)


@dataclass
class IndexOutcome:
    """Result of upserting one document as part of a batch."""

    document_id: str
    error: str | None = None

    @property
    def indexed(self) -> bool:
        return self.error is None


@dataclass
class ChangeEvent:
    """A document change coming from the source of truth.

    ``version`` is the instant of the change in Paperless (timezone-aware).
    ``document`` is required for ``upsert`` and ignored for ``delete``.
    """

    kind: Literal["upsert", "delete"]
    document_id: str
    version: datetime
    document: SearchDocument | None = None


@dataclass
class ChangeResult:
    """Whether an event changed the index and, if not, why."""

    applied: bool
    reason: str | None = None


@dataclass
class ProjectionRef:
    """What the service knows about one document, for reconcile diffs."""

    document_id: str
    version: str | None
    updated_at: str
    deleted: bool = False


@dataclass
class ProjectionPage:
    """A keyset page of projections ordered by ``document_id``."""

    items: list[ProjectionRef] = field(default_factory=list)
    next_after: str | None = None


class SearchIndexRepository(ABC):
    @abstractmethod
    async def index(self, doc: SearchDocument) -> None:
        """Adiciona ou atualiza documento no índice."""

    @abstractmethod
    async def index_many(self, docs: list[SearchDocument]) -> list[IndexOutcome]:
        """Upsert em lote: um resultado por documento, na ordem recebida.

        A falha de um documento não aborta os demais e reexecutar o lote tem o
        mesmo efeito de ``index`` (idempotente por ``document_id``). Se o mesmo
        ``document_id`` aparece mais de uma vez, a última ocorrência prevalece.
        """

    @abstractmethod
    async def apply_change(self, event: ChangeEvent) -> ChangeResult:
        """Aplica um evento de mudança somente se sua versão for mais nova.

        Idempotente e tolerante a reordenação: um evento com versão igual ou
        mais antiga que a projeção (ou que o tombstone) do documento é
        ignorado sem alterar o índice. Uma remoção grava um tombstone.
        """

    @abstractmethod
    async def list_projections(
        self, after: str | None, limit: int, include_deleted: bool = True
    ) -> ProjectionPage:
        """Lista ``document_id`` + versão por página (cursor ``after``).

        Ordenado por ``document_id``; os tombstones aparecem como removidos.
        Serve para o monólito comparar o que o serviço conhece com o Paperless.
        """

    @abstractmethod
    async def get(self, document_id: str) -> SearchDocument | None:
        """Recupera a projeção indexada ou ``None`` se não existir."""

    @abstractmethod
    async def search(
        self,
        query: str,
        limit: int = 10,
        filters: SearchFilters | None = None,
        offset: int = 0,
    ) -> SearchPage:
        """Executa busca textual com filtros (semântica AND) e conta o total.

        Retorna até ``limit`` hits a partir da posição ``offset`` na ordenação
        estável (score desc, ``document_id`` asc).
        """

    @abstractmethod
    async def delete(self, document_id: str) -> bool:
        """Remove um documento e informa se ele existia."""

    @abstractmethod
    async def ping(self) -> bool:
        """Verifica a integridade do storage de busca."""
