"""Search domain entities and repository port."""

from __future__ import annotations

from abc import ABC
from abc import abstractmethod
from dataclasses import dataclass
from dataclasses import field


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
class SearchHit:
    document_id: str
    title: str
    score: float
    snippet: str


class SearchIndexRepository(ABC):
    @abstractmethod
    async def index(self, doc: SearchDocument) -> None:
        """Adiciona ou atualiza documento no índice."""

    @abstractmethod
    async def get(self, document_id: str) -> SearchDocument | None:
        """Recupera a projeção indexada ou ``None`` se não existir."""

    @abstractmethod
    async def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        """Executa busca textual."""

    @abstractmethod
    async def delete(self, document_id: str) -> bool:
        """Remove um documento e informa se ele existia."""

    @abstractmethod
    async def ping(self) -> bool:
        """Verifica a integridade do storage de busca."""
