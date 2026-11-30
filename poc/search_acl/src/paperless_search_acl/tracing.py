"""Spans OpenTelemetry opcionais da ACL de busca (desligados sem endpoint).

O monólito não tem OpenTelemetry, então sem este módulo o Jaeger mostrava o
span do Search Service como filho de um span que ninguém exportou (trace sem
raiz). Com um endpoint OTLP configurado, a ACL passa a exportar a raiz
(``search.route``) e uma tentativa HTTP por chamada (``search.acl.request``), e
o ``traceparent`` enviado ao serviço é o do span real da tentativa.

Configuração — as variáveis padrão do OpenTelemetry:

* ``OTEL_EXPORTER_OTLP_ENDPOINT`` (ou ``..._TRACES_ENDPOINT``): sem valor, **tudo
  é no-op** (nenhum SDK é carregado) e a ACL segue enviando só o ``traceparent``
  sintético de antes;
* ``OTEL_SERVICE_NAME`` (padrão ``paperless-search-acl``),
  ``OTEL_TRACES_SAMPLER``/``..._ARG``;
* ``OTEL_SDK_DISABLED=true`` e ``OTEL_TRACES_EXPORTER=none`` desligam.

O SDK é uma dependência opcional (``pip install paperless-search-acl[otel]``).
Se o endpoint está configurado mas o SDK não está instalado, a ACL registra um
aviso uma única vez e continua sem spans.

Política de atributos: só identificadores e contagens — nunca o texto da
consulta, cabeçalhos ou tokens.
"""

from __future__ import annotations

import logging
import os
import threading
from collections.abc import Iterator
from contextlib import contextmanager
from contextvars import ContextVar
from typing import Any, Final

from paperless_search_acl.observability import SERVICE_NAME, log_event

TRACER_NAME: Final = "paperless_search_acl"

_lock = threading.Lock()
_state: dict[str, Any] = {"initialised": False, "tracer": None, "provider": None}
# trace id que o próximo span RAIZ deve usar: o da ACL (o mesmo dos logs).
_pending_trace_id: ContextVar[int | None] = ContextVar("pending_trace_id", default=None)


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


def endpoint() -> str:
    return _env("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or _env(
        "OTEL_EXPORTER_OTLP_ENDPOINT"
    )


def enabled() -> bool:
    """Há endpoint e nenhuma chave de desligamento."""
    if _env("OTEL_SDK_DISABLED").lower() == "true":
        return False
    if _env("OTEL_TRACES_EXPORTER").lower() == "none":
        return False
    return bool(endpoint())


def _parse_trace_id(trace_id: str) -> int | None:
    try:
        value = int(trace_id.replace("-", ""), 16)
    except ValueError:
        return None
    return value if 0 < value < 1 << 128 else None


def _build_tracer() -> Any:
    try:
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )
        from opentelemetry.sdk.resources import Resource
        from opentelemetry.sdk.trace import TracerProvider
        from opentelemetry.sdk.trace.export import BatchSpanProcessor
        from opentelemetry.sdk.trace.id_generator import IdGenerator, RandomIdGenerator
        from opentelemetry.sdk.trace.sampling import ALWAYS_ON, ParentBased
    except ImportError:
        log_event(
            logging.WARNING,
            "search.tracing.unavailable",
            trace_id=None,
            error_code="otel_not_installed",
            error_message=(
                "OTEL_EXPORTER_OTLP_ENDPOINT está definido, mas o SDK do "
                "OpenTelemetry não está instalado (extra [otel]); sem spans."
            ),
        )
        return None

    class AclIdGenerator(IdGenerator):
        """Span raiz usa o trace id da ACL; o resto é aleatório."""

        def __init__(self) -> None:
            self._random = RandomIdGenerator()

        def generate_span_id(self) -> int:
            return self._random.generate_span_id()

        def generate_trace_id(self) -> int:
            return _pending_trace_id.get() or self._random.generate_trace_id()

    attributes = {}
    if not _env("OTEL_SERVICE_NAME") and "service.name" not in os.getenv(
        "OTEL_RESOURCE_ATTRIBUTES", ""
    ):
        attributes["service.name"] = SERVICE_NAME
    # Sampler em branco faria o SDK avisar; o padrão respeita o pai (traceparent).
    sampler = None if _env("OTEL_TRACES_SAMPLER") else ParentBased(ALWAYS_ON)
    provider = TracerProvider(
        resource=Resource.create(attributes),
        sampler=sampler,
        id_generator=AclIdGenerator(),
    )
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    _state["provider"] = provider
    return provider.get_tracer(TRACER_NAME)


def get_tracer() -> Any:
    """Tracer (criado na primeira chamada, por processo) ou ``None``."""
    if not _state["initialised"]:
        with _lock:
            if not _state["initialised"]:
                _state["tracer"] = _build_tracer() if enabled() else None
                _state["initialised"] = True
    return _state["tracer"]


def reset(tracer: Any = None) -> None:
    """Instala (ou limpa) o tracer; usado em testes e na recarga de config."""
    with _lock:
        _state["tracer"] = tracer
        _state["provider"] = None
        _state["initialised"] = tracer is not None


def flush(timeout_millis: int = 5000) -> bool:
    """Envia os spans pendentes (o exportador em lote roda em outra thread).

    Útil ao fim de uma tarefa Celery curta e nos testes; sem tracing é no-op.
    """
    provider = _state["provider"]
    return True if provider is None else bool(provider.force_flush(timeout_millis))


class SpanHandle:
    """Operações sobre o span corrente; todas são no-op sem tracing."""

    def __init__(self, span: Any = None) -> None:
        self._span = span

    @property
    def recording(self) -> bool:
        return self._span is not None and self._span.is_recording()

    def set_attribute(self, key: str, value: Any) -> None:
        if self.recording:
            self._span.set_attribute(key, value)

    def set_error(self, code: str | None) -> None:
        if not self.recording:
            return
        from opentelemetry.trace import Status, StatusCode

        self._span.set_attribute("error.type", code or "error")
        self._span.set_status(Status(StatusCode.ERROR))

    def traceparent(self) -> str | None:
        """``traceparent`` do span real, ou ``None`` (use o sintético)."""
        if not self.recording:
            return None
        context = self._span.get_span_context()
        flags = int(context.trace_flags)
        return f"00-{context.trace_id:032x}-{context.span_id:016x}-{flags:02x}"


@contextmanager
def span(
    name: str,
    *,
    trace_id: str,
    kind: str = "internal",
    attributes: dict[str, Any] | None = None,
) -> Iterator[SpanHandle]:
    """Span com o trace id da ACL: raiz se não há span ativo nesse trace."""
    tracer = get_tracer()
    if tracer is None:
        yield SpanHandle()
        return

    from opentelemetry import trace

    wanted = _parse_trace_id(trace_id)
    active = trace.get_current_span().get_span_context()
    token = None
    if wanted is not None and not (active.is_valid and active.trace_id == wanted):
        token = _pending_trace_id.set(wanted)
    try:
        with tracer.start_as_current_span(
            name,
            kind=trace.SpanKind.CLIENT if kind == "client" else trace.SpanKind.INTERNAL,
            attributes=attributes or {},
        ) as current:
            yield SpanHandle(current)
    finally:
        if token is not None:
            _pending_trace_id.reset(token)
