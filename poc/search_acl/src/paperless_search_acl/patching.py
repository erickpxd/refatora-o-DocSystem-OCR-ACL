"""Instalação (monkeypatch) do roteador sobre ``TantivyBackend``.

O Paperless não expõe hook de extensão para o backend de busca — diferente do
parser OCR, selecionado por entry point. A costura escolhida (Issue 9) é
envelopar os dois métodos de **leitura** da classe:

* ``search_ids`` — usado pelo ``UnifiedSearchViewSet`` (``?text=``,
  ``?title_search=``, ``?query=``), pelo ``GlobalSearchView``, pela seleção de
  documentos do bulk edit e pela IA;
* ``highlight_hits`` — usado pelo ``UnifiedSearchViewSet`` para montar
  ``__search_hit__`` (score/highlights/rank) da página.

Os métodos são envelopados na **classe**, e não em ``get_backend()``, porque a
busca dos métodos acontece na chamada (``instance.search_ids``): todos os call
sites do monólito são cobertos, independente de como importaram a função.
Escritas do índice (``batch_update``, ``add_or_update``, ``remove``,
``rebuild``), ``autocomplete`` e ``more_like_this_ids`` permanecem 100%
legados — CRUD e recursos sem contrato no serviço.

A instalação é idempotente (segunda chamada é no-op) e os métodos originais
ficam disponíveis em ``_search_acl_orig_*`` para comparação nos testes.
"""

from __future__ import annotations

from collections.abc import Callable
from functools import wraps
from typing import Any

from paperless_search_acl.middleware import force_legacy_search
from paperless_search_acl.routing import SearchRouter, get_default_router

ORIGINAL_ATTR = "_search_acl_orig_"
PATCHED_FLAG = "_search_acl_patched"


def _resolve_default_search_mode() -> Any:
    """Reproduz o padrão ``SearchMode.QUERY`` do legado sem importar Django.

    Chamadores que omitem ``search_mode`` recebem o mesmo default do método
    original. Se o Paperless não estiver importável (testes unitários com uma
    classe falsa), cai em ``"query"`` — equivalente funcional.
    """
    try:
        from documents.search import SearchMode
    except Exception:  # pragma: no cover - só sem o ambiente Paperless
        return "query"
    return SearchMode.QUERY


def install_search_routing(
    backend_cls: type,
    *,
    router: SearchRouter | None = None,
) -> bool:
    """Envelopeia ``search_ids``/``highlight_hits`` da classe informada.

    Args:
        backend_cls: a classe ``TantivyBackend`` (ou uma classe falsa nos
            testes).
        router: roteador a usar; o padrão é o singleton de produção.

    Returns:
        ``True`` se a instalação ocorreu; ``False`` se já estava instalada.
    """
    if backend_cls.__dict__.get(PATCHED_FLAG):
        return False

    router = router or get_default_router()
    original_search_ids: Callable = backend_cls.search_ids
    original_highlight_hits: Callable = backend_cls.highlight_hits

    @wraps(original_search_ids)
    def search_ids(
        self: Any,
        query: str,
        user: Any,
        *,
        sort_field: str | None = None,
        sort_reverse: bool = False,
        search_mode: Any = None,
        limit: int | None = None,
    ) -> list[int]:
        mode = (
            search_mode if search_mode is not None else _resolve_default_search_mode()
        )
        if force_legacy_search.get():
            return original_search_ids(
                self,
                query,
                user,
                sort_field=sort_field,
                sort_reverse=sort_reverse,
                search_mode=mode,
                limit=limit,
            )
        return router.route_search_ids(
            query=query,
            search_mode=mode,
            sort_field=sort_field,
            limit=limit,
            legacy=lambda: original_search_ids(
                self,
                query,
                user,
                sort_field=sort_field,
                sort_reverse=sort_reverse,
                search_mode=mode,
                limit=limit,
            ),
        )

    @wraps(original_highlight_hits)
    def highlight_hits(
        self: Any,
        query: str,
        doc_ids: list[int],
        *,
        search_mode: Any = None,
        rank_start: int = 1,
    ) -> list[dict]:
        mode = (
            search_mode if search_mode is not None else _resolve_default_search_mode()
        )
        if force_legacy_search.get():
            return original_highlight_hits(
                self, query, doc_ids, search_mode=mode, rank_start=rank_start
            )
        return router.route_highlight_hits(
            query=query,
            doc_ids=list(doc_ids),
            search_mode=mode,
            rank_start=rank_start,
            legacy=lambda: original_highlight_hits(
                self,
                query,
                doc_ids,
                search_mode=mode,
                rank_start=rank_start,
            ),
        )

    backend_cls.search_ids = search_ids
    backend_cls.highlight_hits = highlight_hits
    setattr(backend_cls, f"{ORIGINAL_ATTR}search_ids", original_search_ids)
    setattr(backend_cls, f"{ORIGINAL_ATTR}highlight_hits", original_highlight_hits)
    setattr(backend_cls, PATCHED_FLAG, True)
    return True
