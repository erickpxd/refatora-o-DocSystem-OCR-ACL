"""Implementação em memória do repositório de busca."""

from __future__ import annotations

import re
from search_service.domain.models import SearchDocument
from search_service.domain.models import SearchHit
from search_service.domain.models import SearchIndexRepository


class InMemorySearchRepository(SearchIndexRepository):
    def __init__(self) -> None:
        self._docs: dict[str, SearchDocument] = {}

    async def index(self, doc: SearchDocument) -> None:
        self._docs[doc.document_id] = doc

    async def search(self, query: str, limit: int = 10) -> list[SearchHit]:
        terms = [t.lower() for t in re.findall(r"\w+", query)]
        if not terms:
            return []

        hits: list[SearchHit] = []
        for doc in self._docs.values():
            full = f"{doc.title} {doc.content} {' '.join(doc.tags)}".lower()
            matches = sum(full.count(t) for t in terms)
            if matches > 0:
                # Gera snippet aproximado
                pos = full.find(terms[0])
                start = max(0, pos - 30)
                end = min(len(doc.content), pos + 100)
                snippet = "..." + doc.content[start:end].replace("\n", " ") + "..."
                hits.append(
                    SearchHit(
                        document_id=doc.document_id,
                        title=doc.title,
                        score=float(matches),
                        snippet=snippet,
                    )
                )

        hits.sort(key=lambda h: h.score, reverse=True)
        return hits[:limit]

    async def ping(self) -> bool:
        return True
