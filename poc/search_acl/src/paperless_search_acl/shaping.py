"""Conversão dos hits do Search Service para o formato ``SearchHit`` do legado.

O ``UnifiedSearchViewSet`` do Paperless monta a resposta da API a partir de
dicts com a assinatura do ``SearchHit`` (TypedDict): ``id`` (int), ``score``
(float), ``rank`` (int) e ``highlights`` (``{"content": html}``). Este módulo
produz exatamente esse formato a partir do contrato do serviço, preservando:

* **IDs inteiros** — o serviço devolve ``document_id`` string; IDs não
  numéricos são descartados (projeção corrompida já teria acionado o fallback
  no cliente) e duplicatas são removidas preservando a ordem;
* **Paginação** — a ordem do serviço vira a ordem exibida; o monólito corta as
  páginas com ``TantivyRelevanceList``, como no legado;
* **Highlights** — o ``snippet`` em texto puro do serviço é escapado (os docs
  são renderizados via ``innerHtml`` na UI) e os termos da consulta são
  envoltos em ``<b>``, exatamente a tag que o snippet do Tantivy emite — a UI
  estiliza ``b``/``.match`` (amarelo) em ``document-card-large``.
"""

from __future__ import annotations

import html
import re
from typing import Any
from typing import Final

from paperless_search_acl.contracts import ServiceSearchHit

_WORD_RE: Final = re.compile(r"\w+", re.UNICODE)


def extract_ordered_ids(hits: list[ServiceSearchHit]) -> list[int]:
    """Converte ``document_id`` em int, descartando inválidos e duplicatas."""
    ordered: list[int] = []
    seen: set[int] = set()
    for hit in hits:
        try:
            doc_id = int(hit.document_id)
        except ValueError:
            continue
        if doc_id in seen:
            continue
        seen.add(doc_id)
        ordered.append(doc_id)
    return ordered


def index_by_document_id(
    hits: list[ServiceSearchHit],
) -> dict[int, ServiceSearchHit]:
    """Indexa os hits por ID inteiro (último hit vence em duplicatas)."""
    by_id: dict[int, ServiceSearchHit] = {}
    for hit in hits:
        try:
            by_id[int(hit.document_id)] = hit
        except ValueError:
            continue
    return by_id


def build_highlight(query: str, snippet: str) -> dict[str, str]:
    """Gera o ``highlights["content"]`` HTML a partir do snippet do serviço.

    O snippet é sempre escapado; termos ``\\w+`` da consulta aparecem
    envolvidos em ``<b>`` — as mesmas tags do Tantivy, que a UI estiliza como
    realce amarelo.
    """
    if not snippet:
        return {}
    terms = sorted(
        {term for term in _WORD_RE.findall(str(query)) if term},
        key=len,
        reverse=True,
    )
    if not terms:
        return {"content": html.escape(snippet)}

    pattern = re.compile(
        "|".join(re.escape(term) for term in terms),
        re.IGNORECASE | re.UNICODE,
    )
    parts: list[str] = []
    cursor = 0
    for match in pattern.finditer(snippet):
        parts.append(html.escape(snippet[cursor : match.start()]))
        parts.append("<b>")
        parts.append(html.escape(match.group()))
        parts.append("</b>")
        cursor = match.end()
    parts.append(html.escape(snippet[cursor:]))
    return {"content": "".join(parts)}


def build_search_hits(
    query: str,
    doc_ids: list[int],
    hits_by_id: dict[int, ServiceSearchHit],
    *,
    rank_start: int = 1,
) -> list[dict[str, Any]]:
    """Monta os ``SearchHit`` da página, na ordem de ``doc_ids``.

    IDs sem hit no serviço (resposta divergente entre chamadas) recebem um stub
    com ``score=0.0`` e sem highlights — o documento visível nunca some da
    página (mesmo padrão dos stubs do ``TantivyRelevanceList``).
    """
    hits: list[dict[str, Any]] = []
    for offset, doc_id in enumerate(doc_ids):
        service_hit = hits_by_id.get(doc_id)
        highlights = (
            build_highlight(query, service_hit.snippet) if service_hit else {}
        )
        hits.append(
            {
                "id": doc_id,
                "score": service_hit.score if service_hit else 0.0,
                "rank": rank_start + offset,
                "highlights": highlights,
            },
        )
    return hits
