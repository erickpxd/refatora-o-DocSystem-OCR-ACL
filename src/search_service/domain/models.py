"""Search domain entities and repository port."""

from __future__ import annotations

from abc import ABC
from abc import abstractmethod
from dataclasses import dataclass
from dataclasses import field
from datetime import date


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


class SearchIndexRepository(ABC):
    @abstractmethod
    async def index(self, doc: SearchDocument) -> None:
        """Adiciona ou atualiza documento no índice."""

    @abstractmethod
    async def get(self, document_id: str) -> SearchDocument | None:
        """Recupera a projeção indexada ou ``None`` se não existir."""

    @abstractmethod
    async def search(
        self,
        query: str,
        limit: int = 10,
        filters: SearchFilters | None = None,
    ) -> list[SearchHit]:
        """Executa busca textual combinada com filtros (semântica AND)."""

    @abstractmethod
    async def delete(self, document_id: str) -> bool:
        """Remove um documento e informa se ele existia."""

    @abstractmethod
    async def ping(self) -> bool:
        """Verifica a integridade do storage de busca."""
