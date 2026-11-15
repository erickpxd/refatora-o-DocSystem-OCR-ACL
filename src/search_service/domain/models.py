"""Entidades e interfaces de repositório do Domínio de Busca."""

from __future__ import annotations

from abc import ABC
from abc import abstractmethod
from dataclasses import dataclass
from dataclasses import field


@dataclass
class SearchDocument:
    document_id: str
    title: str
    content: str
    tags: list[str] = field(default_factory=list)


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
    async def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        """Executa busca textual."""

    @abstractmethod
    async def delete(self, document_id: str) -> bool:
        """Remove um documento e informa se ele existia."""

    @abstractmethod
    async def ping(self) -> bool:
        """Verifica a integridade do storage de busca."""
