"""Cliente HTTP síncrono (com retry) usado pelo worker Celery do Paperless-ngx.

Política de resiliência
-----------------------
* **Retentativas** (até ``OCR_ACL_MAX_ATTEMPTS``, backoff exponencial) apenas
  para falhas *transitórias*: erro/timeout de **conexão**, HTTP 429/500/502/503
  ou envelope de erro com ``retryable=true``.
* **Sem retentativa** para timeout de **leitura** e HTTP 504: o serviço
  provavelmente ainda está processando; repetir multiplicaria a carga de CPU.
  O parser trata esse caso com fallback imediato.
* **Sem retentativa** para erros determinísticos: 4xx, autenticação recusada,
  resposta fora do contrato ou checksum divergente.
"""

from __future__ import annotations

import hashlib
import logging
import secrets
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from typing import Final
from urllib.parse import urlsplit

import httpx
from pydantic import ValidationError

from paperless_ocr_acl import tracing
from paperless_ocr_acl.config import AclSettings
from paperless_ocr_acl.contracts import (
    CONTRACT_VERSION,
    ErrorEnvelope,
    OcrOptions,
    OcrResult,
    ProblemDetail,
)
from paperless_ocr_acl.observability import log_event

USER_AGENT: Final = "paperless-ocr-acl/0.2.0"
RETRYABLE_STATUS: Final = frozenset({429, 500, 502, 503})


class AclClientError(RuntimeError):
    """Erro base sanitizado da chamada à ACL.

    Attributes:
        error_code: código estável usado em logs e métricas.
        retryable: se a falha é transitória e pode ser repetida.
        http_status: status HTTP recebido, quando houve resposta.
        attempts: número de tentativas realizadas até a falha final.
    """

    default_code: str = "acl_error"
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


class AclTimeoutError(AclClientError):
    """Timeout de leitura/escrita ou HTTP 504: não é repetido."""

    default_code = "ocr_timeout"


class AclServiceUnavailableError(AclClientError):
    """Serviço inacessível ou com falha transitória (retentável)."""

    default_code = "ocr_unavailable"
    default_retryable = True


class AclAuthenticationError(AclClientError):
    """Token recusado pelo serviço (401/403)."""

    default_code = "ocr_auth_rejected"


class AclResponseError(AclClientError):
    """Resposta fora do contrato ou erro 4xx determinístico."""

    default_code = "ocr_invalid_response"


class OcrAclClient:
    """Cliente do contrato OCR v1 compartilhado pelo mock e pelo ocr-service."""

    def __init__(
        self,
        settings: AclSettings,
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

    def process(self, document_path: Path, options: OcrOptions) -> OcrResult:
        """Envia o documento ao serviço OCR, repetindo falhas transitórias.

        Raises:
            AclClientError: falha final (com ``attempts`` preenchido).
        """
        input_sha256 = _sha256(document_path)
        max_attempts = self._settings.max_attempts
        target = urlsplit(self._settings.endpoint).netloc

        for attempt in range(1, max_attempts + 1):
            started = self._clock()
            try:
                result = self._attempt(document_path, options, input_sha256, attempt)
            except AclClientError as exc:
                exc.attempts = attempt
                will_retry = exc.retryable and attempt < max_attempts
                log_event(
                    logging.WARNING,
                    "acl.ocr.attempt_failed",
                    trace_id=options.request_id,
                    document_type=options.mime_type,
                    latency_ms=_elapsed_ms(started, self._clock()),
                    http_status=exc.http_status,
                    error_code=exc.error_code,
                    attempt=attempt,
                    max_attempts=max_attempts,
                    will_retry=will_retry,
                    target=target,
                )
                if not will_retry:
                    raise
                self._sleep(self._backoff_seconds(attempt))
                continue

            log_event(
                logging.INFO,
                "acl.ocr.attempt_succeeded",
                trace_id=options.request_id,
                document_type=options.mime_type,
                latency_ms=_elapsed_ms(started, self._clock()),
                http_status=200,
                error_code=None,
                attempt=attempt,
                max_attempts=max_attempts,
                target=target,
            )
            return result

        # O laço sempre retorna ou propaga; manter o mypy satisfeito.
        raise AssertionError("unreachable")  # pragma: no cover

    def _backoff_seconds(self, attempt: int) -> float:
        return self._settings.retry_backoff_seconds * (2 ** (attempt - 1))

    def _attempt(
        self,
        document_path: Path,
        options: OcrOptions,
        input_sha256: str,
        attempt: int = 1,
    ) -> OcrResult:
        trace_id = options.request_id
        with tracing.span(
            "ocr.acl.request",
            trace_id=trace_id,
            kind="client",
            attributes={
                "http.request.method": "POST",
                "server.address": urlsplit(self._settings.endpoint).netloc,
                "ocr.attempt": attempt,
                "ocr.document_type": options.mime_type,
            },
        ) as request_span:
            try:
                return self._send(document_path, options, input_sha256, request_span)
            except AclClientError as exc:
                if exc.http_status:
                    request_span.set_attribute(
                        "http.response.status_code", exc.http_status
                    )
                request_span.set_error(exc.error_code)
                raise

    def _send(
        self,
        document_path: Path,
        options: OcrOptions,
        input_sha256: str,
        request_span: tracing.SpanHandle,
    ) -> OcrResult:
        headers = {
            "Authorization": f"Bearer {self._settings.token}",
            "X-Contract-Version": CONTRACT_VERSION,
            "X-Request-ID": options.request_id,
            "Accept": "application/json, application/problem+json",
            "User-Agent": USER_AGENT,
        }
        # Com tracing, o traceparent é o do span desta tentativa; sem ele, o
        # sintético derivado do request_id (UUID).
        traceparent = request_span.traceparent() or _traceparent(options.request_id)
        if traceparent is not None:
            headers["traceparent"] = traceparent

        try:
            with document_path.open("rb") as document:
                response = self._client.post(
                    self._settings.endpoint,
                    headers=headers,
                    data={"options": options.model_dump_json()},
                    files={
                        "file": (
                            options.filename,
                            document,
                            options.mime_type,
                        ),
                    },
                )
        except httpx.ConnectTimeout as exc:
            raise AclServiceUnavailableError(
                "Timeout de conexão com o serviço OCR.",
                error_code="ocr_connect_timeout",
            ) from exc
        except httpx.TimeoutException as exc:
            raise AclTimeoutError("Timeout ao chamar o serviço OCR.") from exc
        except httpx.RequestError as exc:
            raise AclServiceUnavailableError(
                "Serviço OCR indisponível ou inacessível.",
            ) from exc

        request_span.set_attribute("http.response.status_code", response.status_code)
        self._raise_for_status(response)
        return self._parse_success(response, options, input_sha256)

    def _raise_for_status(self, response: httpx.Response) -> None:
        status = response.status_code
        if status == 200:
            return
        problem = _problem_detail(response)
        code = problem.code if problem else None
        message = f"Serviço OCR respondeu com HTTP {status}."

        if status in {401, 403}:
            raise AclAuthenticationError(
                "Autenticação do serviço OCR recusada.",
                http_status=status,
                error_code=code,
            )
        if status == 504:
            raise AclTimeoutError(message, http_status=status, error_code=code)
        if status in RETRYABLE_STATUS:
            raise AclServiceUnavailableError(
                message,
                http_status=status,
                error_code=code,
                retryable=problem.retryable if problem else True,
            )
        if status >= 500:
            raise AclServiceUnavailableError(
                message,
                http_status=status,
                error_code=code,
                retryable=problem.retryable if problem else False,
            )
        raise AclResponseError(message, http_status=status, error_code=code)

    def _parse_success(
        self,
        response: httpx.Response,
        options: OcrOptions,
        input_sha256: str,
    ) -> OcrResult:
        media_type = response.headers.get("content-type", "").split(";", 1)[0]
        if media_type != "application/json":
            raise AclResponseError(
                "Serviço OCR respondeu com Content-Type incompatível.",
                http_status=response.status_code,
            )
        if len(response.content) > self._settings.max_response_bytes:
            raise AclResponseError(
                "Resposta do serviço OCR excedeu o limite.",
                http_status=response.status_code,
                error_code="ocr_response_too_large",
            )

        try:
            result = OcrResult.model_validate_json(response.content)
        except (ValidationError, ValueError) as exc:
            raise AclResponseError(
                "Resposta do serviço OCR é inválida.",
                http_status=response.status_code,
            ) from exc

        if result.request_id != options.request_id:
            raise AclResponseError(
                "request_id divergente na resposta OCR.",
                http_status=response.status_code,
            )
        if result.input_sha256 != input_sha256:
            raise AclResponseError(
                "Checksum de entrada divergente na resposta OCR.",
                http_status=response.status_code,
                error_code="ocr_checksum_mismatch",
            )

        return result


def _traceparent(request_id: str) -> str | None:
    """``traceparent`` W3C derivado do ``request_id`` (UUID), se for um UUID.

    O ``trace_id`` dos logs da ACL é o próprio ``request_id``; o trace id do
    W3C é o mesmo UUID sem hífens, então o serviço OCR (com OpenTelemetry)
    entra na mesma trace e os logs continuam correlacionáveis pelo UUID.
    """
    try:
        trace_id = uuid.UUID(request_id).hex
    except ValueError:
        return None
    return f"00-{trace_id}-{secrets.token_hex(8)}-01"


def _problem_detail(response: httpx.Response) -> ProblemDetail | None:
    """Extrai o ``ProblemDetail`` do envelope de erro, se for válido."""
    try:
        return ErrorEnvelope.model_validate_json(response.content).error
    except (ValidationError, ValueError):
        return None


def _elapsed_ms(started: float, finished: float) -> int:
    return max(0, round((finished - started) * 1000))


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
