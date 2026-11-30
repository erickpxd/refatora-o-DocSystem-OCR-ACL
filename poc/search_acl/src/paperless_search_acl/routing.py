"""Roteador de buscas: decide entre Search Service e índice legado.

Responsável por toda a decisão da Issue 9:

* **flag desligada / configuração inválida** → ``legacy()`` sem HTTP
  (comportamento idêntico ao monólito puro);
* **consulta roteável** → ``GET /api/v1/search/query`` com retries via
  ``SearchServiceClient``; IDs ordenados voltam para o ``UnifiedSearchViewSet``,
  que continua cortando páginas com ``TantivyRelevanceList`` e intersectando
  com o queryset visível do usuário (permissões **nunca** saem do monólito);
* **falha do serviço após retries** → fallback para ``legacy()``
  (evento ``search.routing.fallback_triggered``); com
  ``SEARCH_ACL_FALLBACK_ENABLED=false`` o erro propaga como erro explícito;
* **resposta vazia** → fallback opcional (``SEARCH_ACL_FALLBACK_ON_EMPTY``),
  cobrindo índice ainda não sincronizado e campos que o serviço não indexa
  (``correspondent``/``document_type``).

Cache por thread: a ``search_ids`` sempre consulta o serviço (frescor), mas a
resposta é guardada por ~10 s na mesma thread para que o ``highlight_hits`` da
mesma requisição não repita a chamada nem divergir da listagem. Falhas também
são lembradas: o highlight cai direto no legado sem repetir retries.
"""

from __future__ import annotations

import logging
import threading
import time
from collections.abc import Callable
from typing import Final

from paperless_search_acl import tracing
from paperless_search_acl.client import SearchClientError, SearchServiceClient
from paperless_search_acl.config import (
    SearchAclConfigurationError,
    SearchAclSettings,
    read_enabled_flag,
)
from paperless_search_acl.contracts import ServiceSearchHit
from paperless_search_acl.observability import log_event, new_trace_id
from paperless_search_acl.policy import normalize_mode, should_route
from paperless_search_acl.shaping import (
    build_search_hits,
    extract_ordered_ids,
    index_by_document_id,
)

_CACHE_TTL_SECONDS: Final = 10.0

# Marcador gravado no cache: o highlight da mesma requisição usa o legado em
# vez de repetir a chamada HTTP (falha do serviço ou fallback por vazio).
_USE_LEGACY: Final = object()


class _ThreadQueryCache:
    """Cache single-entry (consulta, modo) por thread, com TTL curto."""

    def __init__(self) -> None:
        self._local = threading.local()

    @staticmethod
    def _key(query: str, search_mode: object) -> tuple[str, str]:
        return (str(query), normalize_mode(search_mode))

    def remember(
        self,
        query: str,
        search_mode: object,
        value: list[ServiceSearchHit] | object,
    ) -> None:
        self._local.entry = (
            self._key(query, search_mode),
            time.monotonic(),
            value,
        )

    def recall(
        self,
        query: str,
        search_mode: object,
    ) -> list[ServiceSearchHit] | object | None:
        """Retorna os hits guardados, ``_USE_LEGACY`` ou ``None`` (expirado/ausente)."""
        entry = getattr(self._local, "entry", None)
        if entry is None:
            return None
        key, stamp, value = entry
        if key != self._key(query, search_mode):
            return None
        if time.monotonic() - stamp > _CACHE_TTL_SECONDS:
            return None
        return value


class SearchRouter:
    """Aplica a política de roteamento com fallback para o índice legado."""

    def __init__(
        self,
        *,
        settings_loader: Callable[[], SearchAclSettings] = (
            lambda: SearchAclSettings.from_env()
        ),
        client_factory: Callable[[SearchAclSettings], SearchServiceClient]
        | None = None,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._settings_loader = settings_loader
        self._client_factory = client_factory or SearchServiceClient
        self._clock = clock
        self._cache = _ThreadQueryCache()
        self._trace = threading.local()
        self._client: SearchServiceClient | None = None
        self._client_key: SearchAclSettings | None = None
        self._client_lock = threading.Lock()

    # ------------------------------------------------------------------ setup

    def _start_trace(self) -> str:
        """Novo ``trace_id`` para a requisição (thread) corrente."""
        trace_id = new_trace_id()
        self._trace.current = trace_id
        return trace_id

    def _current_trace(self) -> str:
        """``trace_id`` da requisição corrente; gera um se ainda não houver.

        A listagem (``route_search_ids``) abre o trace e os highlights da mesma
        requisição (``route_highlight_hits``) o reutilizam, então os dois
        passos aparecem sob o mesmo identificador nos logs.
        """
        return getattr(self._trace, "current", None) or self._start_trace()

    def _load_settings(self, trace_id: str) -> SearchAclSettings | None:
        """Carrega a configuração; ``None`` = seguir legado (nunca quebrar)."""
        if not read_enabled_flag():
            return None
        try:
            return self._settings_loader()
        except SearchAclConfigurationError as exc:
            log_event(
                logging.ERROR,
                "search.routing.config_error",
                trace_id=trace_id,
                error_code="search_config_invalid",
                error_message=str(exc),
            )
            return None

    def _client_for(self, settings: SearchAclSettings) -> SearchServiceClient:
        """Cliente reutilizado enquanto a configuração não mudar."""
        with self._client_lock:
            if self._client is None or self._client_key != settings:
                if self._client is not None:
                    self._client.close()
                self._client = self._client_factory(settings)
                self._client_key = settings
            return self._client

    # --------------------------------------------------------------- rotas

    @staticmethod
    def _log_legacy(
        query: str,
        search_mode: object,
        *,
        reason: str,
        trace_id: str,
    ) -> None:
        """Registra (DEBUG) por que a consulta não foi ao serviço."""
        log_event(
            logging.DEBUG,
            "search.routing.legacy",
            trace_id=trace_id,
            reason=reason,
            search_mode=normalize_mode(search_mode),
            query_length=len(str(query)),
        )

    def route_search_ids(
        self,
        *,
        query: str,
        search_mode: object,
        sort_field: str | None,
        limit: int | None,
        legacy: Callable[[], list[int]],
    ) -> list[int]:
        """Roteia (ou não) a busca de IDs, com fallback para o legado."""
        trace_id = self._start_trace()
        settings = self._load_settings(trace_id)
        if settings is None:
            self._log_legacy(
                query,
                search_mode,
                reason="disabled_or_config_error",
                trace_id=trace_id,
            )
            return legacy()
        if not should_route(
            query,
            search_mode=search_mode,
            sort_field=sort_field,
        ):
            self._log_legacy(
                query,
                search_mode,
                reason="not_routable",
                trace_id=trace_id,
            )
            return legacy()

        with tracing.span(
            "search.route",
            trace_id=trace_id,
            attributes={
                "search.mode": normalize_mode(search_mode),
                "search.query_length": len(str(query)),
                "search.phase": "ids",
            },
        ) as route_span:
            return self._route_ids_via_service(
                settings=settings,
                trace_id=trace_id,
                query=query,
                search_mode=search_mode,
                limit=limit,
                legacy=legacy,
                route_span=route_span,
            )

    def _route_ids_via_service(
        self,
        *,
        settings: SearchAclSettings,
        trace_id: str,
        query: str,
        search_mode: object,
        limit: int | None,
        legacy: Callable[[], list[int]],
        route_span: tracing.SpanHandle,
    ) -> list[int]:
        started = self._clock()
        try:
            hits = self._client_for(settings).query(
                str(query),
                _effective_limit(limit, settings),
                trace_id=trace_id,
            )
        except SearchClientError as exc:
            route_span.set_attribute("search.outcome", "fallback_service_error")
            route_span.set_attribute("search.attempts", exc.attempts)
            route_span.set_error(exc.error_code)
            self._cache.remember(query, search_mode, _USE_LEGACY)
            log_event(
                logging.WARNING,
                "search.routing.fallback_triggered",
                trace_id=trace_id,
                reason="service_error",
                error_code=exc.error_code,
                error_message=str(exc),
                http_status=exc.http_status,
                attempts=exc.attempts,
                latency_ms=_elapsed_ms(started, self._clock()),
                search_mode=normalize_mode(search_mode),
                query_length=len(str(query)),
            )
            if settings.fallback_enabled:
                return legacy()
            raise

        ordered_ids = extract_ordered_ids(hits)
        if not ordered_ids and settings.fallback_on_empty and settings.fallback_enabled:
            # Serviço sem resposta útil (índice vazio/desatualizado ou campo
            # não indexado): devolve ao legado para não "sumir" resultados, e
            # lembra o highlight de ir ao legado junto.
            route_span.set_attribute("search.outcome", "fallback_empty_result")
            self._cache.remember(query, search_mode, _USE_LEGACY)
            log_event(
                logging.INFO,
                "search.routing.fallback_triggered",
                trace_id=trace_id,
                reason="empty_result",
                error_code=None,
                http_status=200,
                attempts=1,
                latency_ms=_elapsed_ms(started, self._clock()),
                search_mode=normalize_mode(search_mode),
                query_length=len(str(query)),
            )
            return legacy()

        self._cache.remember(query, search_mode, hits)
        route_span.set_attribute("search.outcome", "routed")
        route_span.set_attribute("search.result_count", len(ordered_ids))
        log_event(
            logging.INFO,
            "search.routing.request_routed",
            trace_id=trace_id,
            result_count=len(ordered_ids),
            http_status=200,
            attempts=1,
            latency_ms=_elapsed_ms(started, self._clock()),
            search_mode=normalize_mode(search_mode),
            query_length=len(str(query)),
        )
        return ordered_ids

    def route_highlight_hits(
        self,
        *,
        query: str,
        doc_ids: list[int],
        search_mode: object,
        rank_start: int,
        legacy: Callable[[], list[dict]],
    ) -> list[dict]:
        """Roteia (ou não) a geração de hits/highlights da página."""
        if not doc_ids:
            # Espelha o atalho do legado: nada a destacar, sem HTTP.
            return legacy()

        trace_id = self._current_trace()
        settings = self._load_settings(trace_id)
        if settings is None:
            self._log_legacy(
                query,
                search_mode,
                reason="disabled_or_config_error",
                trace_id=trace_id,
            )
            return legacy()
        if not should_route(
            query,
            search_mode=search_mode,
            sort_field=None,
        ):
            self._log_legacy(
                query,
                search_mode,
                reason="not_routable",
                trace_id=trace_id,
            )
            return legacy()

        hits = self._cache.recall(query, search_mode)
        if hits is _USE_LEGACY:
            # A listagem desta requisição já caiu no legado (falha ou vazio):
            # highlights legados mantêm a página consistente.
            return legacy()
        if hits is None:
            with tracing.span(
                "search.route",
                trace_id=trace_id,
                attributes={
                    "search.mode": normalize_mode(search_mode),
                    "search.query_length": len(str(query)),
                    "search.phase": "highlight",
                },
            ) as route_span:
                started = self._clock()
                try:
                    hits = self._client_for(settings).query(
                        str(query),
                        _effective_limit(None, settings),
                        trace_id=trace_id,
                    )
                except SearchClientError as exc:
                    route_span.set_attribute("search.outcome", "fallback_service_error")
                    route_span.set_error(exc.error_code)
                    self._cache.remember(query, search_mode, _USE_LEGACY)
                    log_event(
                        logging.WARNING,
                        "search.routing.fallback_triggered",
                        trace_id=trace_id,
                        reason="service_error",
                        error_code=exc.error_code,
                        error_message=str(exc),
                        http_status=exc.http_status,
                        attempts=exc.attempts,
                        latency_ms=_elapsed_ms(started, self._clock()),
                        search_mode=normalize_mode(search_mode),
                        query_length=len(str(query)),
                        phase="highlight",
                    )
                    if settings.fallback_enabled:
                        return legacy()
                    raise
                route_span.set_attribute("search.outcome", "routed")
                self._cache.remember(query, search_mode, hits)

        assert isinstance(hits, list)
        return build_search_hits(
            str(query),
            doc_ids,
            index_by_document_id(hits),
            rank_start=rank_start,
        )


def _effective_limit(limit: int | None, settings: SearchAclSettings) -> int:
    if limit is None:
        return settings.max_results
    return max(1, min(limit, settings.max_results))


def _elapsed_ms(started: float, finished: float) -> int:
    return max(0, round((finished - started) * 1000))


_default_router: SearchRouter | None = None
_default_router_lock = threading.Lock()


def get_default_router() -> SearchRouter:
    """Roteador singleton usado pela ``AppConfig`` em produção."""
    global _default_router
    with _default_router_lock:
        if _default_router is None:
            _default_router = SearchRouter()
        return _default_router
