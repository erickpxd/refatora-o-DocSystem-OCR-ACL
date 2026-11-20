"""Cliente HTTP síncrono (com retry) da ACL de busca.

Política de resiliência (idêntica em espírito à ACL de OCR):

* **Retentativas** (até ``SEARCH_ACL_MAX_ATTEMPTS``, backoff exponencial) apenas
  para falhas *transitórias*: erro/timeout de **conexão**, HTTP 429/500/502/503;
* **Sem retentativa** para timeout de **leitura** e HTTP 504 — o serviço já
  recebeu a carga; repetir multiplicaria a busca;
* **Sem retentativa** para erros determinísticos: 4xx (inclusive 422 do
  contrato ``limit``), autenticação recusada (401/403) ou resposta fora do
  contrato.

O consumidor (``SearchRouter``) converte a falha final em fallback para o
índice legado — a UI nunca quebra por indisponibilidade do serviço.
"""

from __future__ import annotations

import json
import logging
import time
from collections.abc import Callable
from typing import Final
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from paperless_search_acl import tracing
from paperless_search_acl.config import SERVICE_MAX_LIMIT, SearchAclSettings
from paperless_search_acl.contracts import QueryResponse, ServiceSearchHit
from paperless_search_acl.observability import log_event, new_trace_id, traceparent

USER_AGENT: Final = "paperless-search-acl/0.1.0"
RETRYABLE_STATUS: Final = frozenset({429, 500, 502, 503})


class SearchClientError(RuntimeError):
    """Erro base sanitizado da chamada ao Search Service.

    Attributes:
        error_code: código estável usado em logs e métricas.
        retryable: se a falha é transitória e pode ser repetida.
        http_status: status HTTP recebido, quando houve resposta.
        attempts: número de tentativas realizadas até a falha final.
    """

    default_code: str = "search_error"
    default_retryable: bool = False

    def __init__(
        self,
        message: str,
        *,
        http_status: int | None = None,
        error_code: str | None = None,
        retryable: bool | None = None,
    ) -> None:
        super().__init__(message)
        self.http_status = http_status
        self.error_code = error_code or self.default_code
        self.retryable = self.default_retryable if retryable is None else retryable
        self.attempts = 1


class SearchTimeoutError(SearchClientError):
    """Timeout de leitura/escrita ou HTTP 504: não é repetido."""

    default_code = "search_timeout"


class SearchUnavailableError(SearchClientError):
    """Serviço inacessível ou com falha transitória (retentável)."""

    default_code = "search_unavailable"
    default_retryable = True


class SearchAuthenticationError(SearchClientError):
    """Token recusado pelo serviço (401/403)."""

    default_code = "search_auth_rejected"


class SearchResponseError(SearchClientError):
    """Resposta fora do contrato ou erro 4xx determinístico."""

    default_code = "search_invalid_response"


class SearchServiceClient:
    """Cliente do contrato de consulta v1 do Search Service."""

    def __init__(
        self,
        settings: SearchAclSettings,
        *,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
        clock: Callable[[], float] = time.perf_counter,
    ) -> None:
        self._settings = settings
        self._sleep = sleep
        self._clock = clock
        timeout = httpx.Timeout(
            settings.timeout_seconds,
            connect=settings.connect_timeout_seconds,
        )
        self._client = httpx.Client(
            timeout=timeout,
            follow_redirects=False,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def query(
        self,
        text: str,
        limit: int,
        trace_id: str | None = None,
    ) -> list[ServiceSearchHit]:
        """Consulta o serviço, repetindo falhas transitórias.

        Args:
            text: consulta do usuário (já validada pela política de roteamento).
            limit: máximo de resultados desejado (limitado ao contrato).
            trace_id: identificador de correlação (32 hexadecimais); gerado
                quando ausente. Vai em ``X-Request-ID`` e ``traceparent`` e em
                todos os eventos de log desta chamada.

        Returns:
            Hits em ordem de relevância do serviço.

        Raises:
            SearchClientError: falha final (com ``attempts`` preenchido).
        """
        effective_limit = max(1, min(limit, SERVICE_MAX_LIMIT))
        trace_id = trace_id or new_trace_id()
        max_attempts = self._settings.max_attempts
        target = urlsplit(self._settings.endpoint).netloc

        for attempt in range(1, max_attempts + 1):
            started = self._clock()
            try:
                hits = self._attempt(text, effective_limit, trace_id, attempt)
            except SearchClientError as exc:
                exc.attempts = attempt
                will_retry = exc.retryable and attempt < max_attempts
                log_event(
                    logging.WARNING,
                    "search.acl.attempt_failed",
                    trace_id=trace_id,
                    latency_ms=_elapsed_ms(started, self._clock()),
                    http_status=exc.http_status,
                    error_code=exc.error_code,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    will_retry=will_retry,
                    query_length=len(text),
                    target=target,
                )
                if not will_retry:
                    raise
                self._sleep(self._backoff_seconds(attempt))
                continue

            log_event(
                logging.INFO,
                "search.acl.attempt_succeeded",
                trace_id=trace_id,
                latency_ms=_elapsed_ms(started, self._clock()),
                http_status=200,
                error_code=None,
                attempt=attempt,
                max_attempts=max_attempts,
                query_length=len(text),
                result_count=len(hits),
                target=target,
            )
            return hits

        # O laço sempre retorna ou propaga; mantém o mypy satisfeito.
        raise AssertionError("unreachable")  # pragma: no cover

    def _backoff_seconds(self, attempt: int) -> float:
        return self._settings.retry_backoff_seconds * (2 ** (attempt - 1))

    def _attempt(
        self,
        text: str,
        limit: int,
        trace_id: str,
        attempt: int = 1,
    ) -> list[ServiceSearchHit]:
        with tracing.span(
            "search.acl.request",
            trace_id=trace_id,
            kind="client",
            attributes={
                "http.request.method": "GET",
                "server.address": urlsplit(self._settings.endpoint).netloc,
                "search.attempt": attempt,
                "search.limit": limit,
                "search.query_length": len(text),
            },
        ) as request_span:
            try:
                return self._send(text, limit, trace_id, request_span)
            except SearchClientError as exc:
                request_span.set_attribute(
                    "http.response.status_code", exc.http_status or 0
                )
                request_span.set_error(exc.error_code)
                raise

    def _send(
        self,
        text: str,
        limit: int,
        trace_id: str,
        request_span: tracing.SpanHandle,
    ) -> list[ServiceSearchHit]:
        headers = {
            "Authorization": f"Bearer {self._settings.token}",
            # Correlação com os logs e traces do Search Service. Com tracing, o
            # traceparent é o do span desta tentativa (o serviço vira filho dele).
            "X-Request-ID": trace_id,
            "traceparent": request_span.traceparent() or traceparent(trace_id),
            "Accept": "application/json",
            "User-Agent": USER_AGENT,
        }
        try:
            response = self._client.get(
                self._settings.endpoint,
                params={"q": text, "limit": limit},
                headers=headers,
            )
        except httpx.ConnectTimeout as exc:
            raise SearchUnavailableError(
                "Timeout de conexão com o Search Service.",
                error_code="search_connect_timeout",
            ) from exc
        except httpx.TimeoutException as exc:
            raise SearchTimeoutError(
                "Timeout ao consultar o Search Service.",
            ) from exc
        except httpx.RequestError as exc:
            raise SearchUnavailableError(
                "Search Service indisponível ou inacessível.",
            ) from exc

        request_span.set_attribute("http.response.status_code", response.status_code)
        self._raise_for_status(response)
        return self._parse_success(response)

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == 200:
            return
        code = _error_code(response)
        message = f"Search Service respondeu com HTTP {status}."

        if status in {401, 403}:
            raise SearchAuthenticationError(
                "Autenticação do Search Service recusada.",
                http_status=status,
                error_code=code,
            )
        if status == 504:
            raise SearchTimeoutError(message, http_status=status, error_code=code)
        if status in RETRYABLE_STATUS:
            raise SearchUnavailableError(
                message,
                http_status=status,
                error_code=code,
            )
        if status >= 500:
            raise SearchUnavailableError(
                message,
                http_status=status,
                error_code=code,
                retryable=False,
            )
        raise SearchResponseError(message, http_status=status, error_code=code)

    def _parse_success(self, response: httpx.Response) -> list[ServiceSearchHit]:
        media_type = response.headers.get("content-type", "").split(";", 1)[0]
        if media_type != "application/json":
            raise SearchResponseError(
                "Search Service respondeu com Content-Type incompatível.",
                http_status=response.status_code,
            )
        if len(response.content) > self._settings.max_response_bytes:
            raise SearchResponseError(
                "Resposta do Search Service excedeu o limite.",
                http_status=response.status_code,
                error_code="search_response_too_large",
            )

        try:
            payload = QueryResponse.model_validate_json(response.content)
        except (ValidationError, ValueError) as exc:
            raise SearchResponseError(
                "Resposta do Search Service é inválida.",
                http_status=response.status_code,
            ) from exc

        # document_id deve ser numérico (ID legado do Paperless). Um valor não
        # conversível indica projeção corrompida: tratar como resposta inválida
        # aciona o fallback em vez de propagar ValueError para a UI.
        for hit in payload.results:
            if not hit.document_id.isdigit():
                raise SearchResponseError(
                    "Search Service retornou document_id não numérico.",
                    http_status=response.status_code,
                    error_code="search_invalid_document_id",
                )
        return payload.results


def _error_code(response: httpx.Response) -> str | None:
    """Extrai o ``code`` do corpo de erro, se o formato for reconhecido."""
    try:
        body = json.loads(response.content)
    except (ValueError, TypeError):
        return None
    code = body.get("code") if isinstance(body, dict) else None
    return code if isinstance(code, str) else None


def _elapsed_ms(started: float, finished: float) -> int:
    return max(0, round((finished - started) * 1000))
