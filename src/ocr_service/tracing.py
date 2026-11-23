"""Distributed tracing with OpenTelemetry, off unless an endpoint is configured.

Configuration is the standard OpenTelemetry environment, nothing service specific:

* ``OTEL_EXPORTER_OTLP_ENDPOINT`` (or ``OTEL_EXPORTER_OTLP_TRACES_ENDPOINT``):
  where to send spans, OTLP over HTTP (``http://jaeger:4318``). **Unset means
  no-op**: no provider is installed, nothing is exported and the spans below cost
  a few attribute lookups. This keeps a plain local Compose run free of a collector.
* ``OTEL_SERVICE_NAME``: defaults to ``ocr-service``.
* ``OTEL_TRACES_SAMPLER`` / ``OTEL_TRACES_SAMPLER_ARG``, ``OTEL_RESOURCE_ATTRIBUTES``,
  ``OTEL_EXPORTER_OTLP_HEADERS`` and ``OTEL_SDK_DISABLED=true`` work as documented upstream.

:class:`TracingMiddleware` starts the server span of every request. When the caller
sent a W3C ``traceparent`` (and ``tracestate``) the span continues that trace, so
the monolith's trace shows the OCR work as a child; otherwise it starts a new one.
The span carries the request id (``ocr.request_id``), the same value as the
``X-Request-ID`` header and the ``request_id`` of every log line, so a trace and
the logs of one request find each other. The engine adds the child spans
(parse, render, Tesseract per page, archive) with :data:`tracer`.

Health checks and ``/metrics`` are not traced (they would dominate the traces).
Spans never carry the document, its name, the Authorization header or the query
string.
"""

from __future__ import annotations

import os

from opentelemetry import propagate
from opentelemetry import trace
from opentelemetry.exporter.otlp.proto.http.trace_exporter import OTLPSpanExporter
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.trace import SpanKind
from opentelemetry.trace import Status
from opentelemetry.trace import StatusCode
from starlette.datastructures import Headers
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from ocr_service.metrics import route_label

SERVICE_NAME = "ocr-service"
UNKNOWN_SERVICE = "unknown_service"
INSTRUMENTATION_NAME = "ocr_service"

# Probes and scrapes run every few seconds and say nothing about OCR: no spans for them.
UNTRACED_PATHS = frozenset({"/health", "/api/v1/ocr/health", "/metrics"})

# Resolved lazily against whatever provider is installed (or none: a no-op).
tracer = trace.get_tracer(INSTRUMENTATION_NAME)


def _endpoint_configured() -> bool:
    return bool(
        os.getenv("OTEL_EXPORTER_OTLP_ENDPOINT") or os.getenv("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT")
    )


def build_provider() -> TracerProvider | None:
    """The configured provider, or None when tracing is off."""
    if os.getenv("OTEL_SDK_DISABLED", "").strip().lower() == "true":
        return None
    if not _endpoint_configured():
        return None
    resource = Resource.create({})  # environment: OTEL_SERVICE_NAME, OTEL_RESOURCE_ATTRIBUTES
    if resource.attributes.get("service.name") == UNKNOWN_SERVICE:
        resource = resource.merge(Resource({"service.name": SERVICE_NAME}))
    provider = TracerProvider(resource=resource)
    provider.add_span_processor(BatchSpanProcessor(OTLPSpanExporter()))
    return provider


def setup_tracing() -> bool:
    """Installs the global provider when configured; returns whether it did."""
    provider = build_provider()
    if provider is None:
        return False
    trace.set_tracer_provider(provider)
    return True


class TracingMiddleware:
    """Server span per HTTP request, continuing the caller's ``traceparent``."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["path"] in UNTRACED_PATHS:
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        method = scope["method"]
        route = route_label(scope)
        name = method if route == "unmatched" else f"{method} {route}"
        request_id = headers.get("x-request-id", "")
        parent = propagate.extract(headers)

        with tracer.start_as_current_span(
            name,
            context=parent,
            kind=SpanKind.SERVER,
            attributes={
                "http.request.method": method,
                "url.path": scope["path"],
                "http.route": route,
                "ocr.request_id": request_id,
            },
        ) as span:
            context = span.get_span_context()
            log_context = scope.get("ocr_log_context")
            if log_context is not None and context.is_valid:
                log_context["otel_trace_id"] = trace.format_trace_id(context.trace_id)

            async def send_with_status(message: Message) -> None:
                if message["type"] == "http.response.start":
                    status = message["status"]
                    span.set_attribute("http.response.status_code", status)
                    span.set_attribute("ocr.outcome", "succeeded" if status < 400 else "failed")
                    if status >= 500:
                        span.set_status(Status(StatusCode.ERROR))
                await send(message)

            await self.app(scope, receive, send_with_status)
