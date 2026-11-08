"""Contrato comum aos backends de busca (Ports & Adapters / Clean Architecture)."""
from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Optional


@dataclass
class SearchQuery:
    q: str = ""
    mode: str = "hybrid"  # fulltext | semantic | hybrid
    tags: list = field(default_factory=list)
    correspondent: Optional[str] = None
    document_type: Optional[str] = None
    created_from: Optional[str] = None  # YYYY-MM-DD
    created_to: Optional[str] = None
    user_id: Optional[int] = None  # identidade propagada pelo IAM do Paperless (None = superusuário)
    page: int = 1
    page_size: int = 10

    @property
    def offset(self) -> int:
        return (self.page - 1) * self.page_size


class SearchBackend(ABC):
    name: str

    @abstractmethod
    def setup(self, reset: bool = False) -> None: ...

    @abstractmethod
    def upsert(self, docs: list) -> dict:
        """Aplica documentos (com `version` e `embedding`). Versões antigas são descartadas
        (idempotência + tolerância a eventos fora de ordem). Retorna {'applied': n, 'stale': n}."""

    @abstractmethod
    def fulltext(self, query: SearchQuery, limit: int, offset: int) -> tuple: ...

    @abstractmethod
    def semantic(self, query: SearchQuery, vector: list, k: int) -> list: ...

    @abstractmethod
    def suggest(self, prefix: str, user_id: Optional[int], limit: int) -> list: ...

    @abstractmethod
    def versions(self) -> dict:
        """{id: (version, deleted)} — usado pela reconciliação."""

    @abstractmethod
    def purge(self, ids: list) -> None: ...

    @abstractmethod
    def refresh(self) -> None: ...

    @abstractmethod
    def get(self, doc_id: int) -> Optional[dict]: ...

