"""Contrato HTTP consumido do Search Service (``GET /api/v1/search/query``).

Espelha o contrato versionado do repositório irmão ``paperless-search-service``:

* requisição: ``?q=<texto>&limit=<1..100>`` com ``Authorization: Bearer``;
* resposta: ``{"total": int, "results": [{"document_id": str, "title": str,
  "score": float, "snippet": str}]}``.

O ``total`` do serviço é hoje igual a ``len(results)`` (issue conhecida do lado
do serviço); este pacote ignora ``total`` e trabalha apenas com ``results``,
tornando a ACL imune a essa limitação. Campos desconhecidos extras são
ignorados (evolução compatível do contrato).
"""

from __future__ import annotations

from pydantic import BaseModel
from pydantic import Field

CONTRACT_VERSION = "1"


class ServiceSearchHit(BaseModel):
    """Um resultado retornado pelo Search Service."""

    document_id: str = Field(min_length=1, max_length=128)
    title: str = ""
    score: float = 0.0
    snippet: str = ""


class QueryResponse(BaseModel):
    """Envelope de sucesso da consulta."""

    total: int = 0
    results: list[ServiceSearchHit] = Field(default_factory=list)
