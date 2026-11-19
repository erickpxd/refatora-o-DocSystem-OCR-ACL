"""Distributed tracing with OpenTelemetry (optional, off unless configured).

Configuration is the standard OpenTelemetry environment, so the same variables
work for every service of the stack:

* ``OTEL_EXPORTER_OTLP_ENDPOINT`` (or ``OTEL_EXPORTER_OTLP_TRACES_ENDPOINT``):
  where spans go (OTLP over HTTP, e.g. ``http://jaeger:4318``). **Unset or blank
  means tracing is off**: no SDK is started, no span is created and requests pay
  nothing.
* ``OTEL_SERVICE_NAME`` (default ``search-service``).
* ``OTEL_TRACES_SAMPLER`` / ``OTEL_TRACES_SAMPLER_ARG`` (default
  ``parentbased_always_on``: the monolith's sampling decision, carried by
  ``traceparent``, is honoured).
* ``OTEL_SDK_DISABLED=true`` or ``OTEL_TRACES_EXPORTER=none`` force it off.
* ``OTEL_EXPORTER_OTLP_HEADERS`` and the other exporter variables are read by
  the exporter itself (and never logged here).

Spans
-----
* a ``SERVER`` span per HTTP request, named ``<METHOD> <route template>``, with
  ``http.request.method``, ``http.route``, ``http.response.status_code`` and
  ``search.request_id``; it continues the trace of an incoming ``traceparent``;
* a ``CLIENT`` span per repository operation (``sqlite <operation>``) with
  ``db.system``, ``db.operation`` and, where safe, ``search.document_id`` /
  ``search.batch_size``.

Attribute policy: identifiers and counts only. Never the query text, document
fields, headers or tokens. The path is not recorded (it can hold a document id);
the route template is.
"""

from __future__ import annotations

import functools
import os
import time
from collections.abc import Callable
from collections.abc import Coroutine
from collections.abc import Iterator
from contextlib import contextmanager
from typing import Any
from typing import ParamSpec
from typing import TypeVar
from urllib.parse import urlsplit

from opentelemetry import trace
from opentelemetry.sdk.resources import Resource
from opentelemetry.sdk.trace import SpanProcessor
from opentelemetry.sdk.trace import TracerProvider
from opentelemetry.sdk.trace.export import BatchSpanProcessor
from opentelemetry.sdk.trace.sampling import ALWAYS_ON
from opentelemetry.sdk.trace.sampling import ParentBased
from opentelemetry.trace import SpanKind
from opentelemetry.trace import Status
from opentelemetry.trace import StatusCode
from opentelemetry.trace.propagation.tracecontext import TraceContextTextMapPropagator
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from search_service.metrics import route_label

TRACER_NAME = "search_service"
DEFAULT_SERVICE_NAME = "search-service"
SAMPLERS = (
    "always_on",
    "always_off",
    "traceidratio",
    "parentbased_always_on",
    "parentbased_always_off",
    "parentbased_traceidratio",
)

# Probes and scrapes would drown the real traces.
UNTRACED_PATHS = frozenset({"/health", "/metrics"})

_propagator = TraceContextTextMapPropagator()
_provider: TracerProvider | None = None

P = ParamSpec("P")
R = TypeVar("R")


def _env(name: str) -> str:
    return os.getenv(name, "").strip()


def endpoint() -> str:
    return _env("OTEL_EXPORTER_OTLP_TRACES_ENDPOINT") or _env(
        "OTEL_EXPORTER_OTLP_ENDPOINT"
    )


def enabled() -> bool:
    """Tracing runs only with an endpoint and without an explicit off switch."""
    if _env("OTEL_SDK_DISABLED").lower() == "true":
        return False
    if _env("OTEL_TRACES_EXPORTER").lower() == "none":
        return False
    return bool(endpoint())


def safe_endpoint(url: str) -> str:
    """The endpoint without credentials, path or query, for the startup log."""
    parts = urlsplit(url)
    host = parts.hostname or ""
    port = f":{parts.port}" if parts.port else ""
    return f"{parts.scheme}://{host}{port}" if parts.scheme else host


def _validate() -> None:
    protocol = _env("OTEL_EXPORTER_OTLP_TRACES_PROTOCOL") or _env(
        "OTEL_EXPORTER_OTLP_PROTOCOL"
    )
    if protocol and protocol != "http/protobuf":
        raise ValueError(
            f"OTEL_EXPORTER_OTLP_PROTOCOL must be http/protobuf, got {protocol!r}"
        )
    sampler = _env("OTEL_TRACES_SAMPLER")
    if sampler and sampler not in SAMPLERS:
        raise ValueError(
            f"OTEL_TRACES_SAMPLER must be one of {', '.join(SAMPLERS)}, got {sampler!r}"
        )
    argument = _env("OTEL_TRACES_SAMPLER_ARG")
    if argument:
        try:
            ratio = float(argument)
        except ValueError:
            raise ValueError(
                f"OTEL_TRACES_SAMPLER_ARG must be a number, got {argument!r}"
            ) from None
        if not 0.0 <= ratio <= 1.0:
            raise ValueError(f"OTEL_TRACES_SAMPLER_ARG must be 0..1, got {ratio}")


def build_resource(version: str) -> Resource:
    attributes: dict[str, str] = {"service.version": version}
    named_by_env = _env("OTEL_SERVICE_NAME") or "service.name" in os.getenv(
        "OTEL_RESOURCE_ATTRIBUTES", ""
    )
    if not named_by_env:
        attributes["service.name"] = DEFAULT_SERVICE_NAME
    return Resource.create(attributes)


def build_provider(
    version: str, processor: SpanProcessor | None = None
) -> TracerProvider:
    """A provider using the OTel environment; ``processor`` replaces the exporter."""
    _validate()
    # A blank sampler variable would make the SDK warn; default it ourselves.
    sampler = None if _env("OTEL_TRACES_SAMPLER") else ParentBased(ALWAYS_ON)
    provider = TracerProvider(resource=build_resource(version), sampler=sampler)
    if processor is None:
        # Imported here so a service that never traces never loads the exporter.
        from opentelemetry.exporter.otlp.proto.http.trace_exporter import (
            OTLPSpanExporter,
        )

        processor = BatchSpanProcessor(OTLPSpanExporter())
    provider.add_span_processor(processor)
    return provider


def configure(version: str) -> bool:
    """Starts tracing when the environment asks for it. Returns whether it did."""
    global _provider
    if not enabled():
        _provider = None
        return False
    _provider = build_provider(version)
    return True


def use_provider(provider: TracerProvider | None) -> None:
    """Installs (or removes) a provider; for tests and embedding."""
    global _provider
    _provider = provider


def is_enabled() -> bool:
    return _provider is not None


def flush() -> None:
    if _provider is not None:
        _provider.force_flush()


def summary() -> dict[str, Any]:
    """Safe-to-log view of the configuration (no credentials, no headers)."""
    on = enabled()
    return {
        "enabled": on,
        "endpoint": safe_endpoint(endpoint()) if on else None,
        "service_name": _env("OTEL_SERVICE_NAME") or DEFAULT_SERVICE_NAME,
        "sampler": _env("OTEL_TRACES_SAMPLER") or "parentbased_always_on",
    }


def get_tracer() -> trace.Tracer:
    if _provider is None:
        return trace.NoOpTracer()
    return _provider.get_tracer(TRACER_NAME)


# -- repository spans -------------------------------------------------------


@contextmanager
def db_span(
    operation: str, attributes: dict[str, Any] | None = None
) -> Iterator[trace.Span]:
    """A CLIENT span around one storage operation (a no-op when tracing is off)."""
    if _provider is None:
        yield trace.INVALID_SPAN
        return
    with get_tracer().start_as_current_span(
        f"sqlite {operation}",
        kind=SpanKind.CLIENT,
        attributes={
            "db.system": "sqlite",
            "db.operation": operation,
            **(attributes or {}),
        },
    ) as span:
        yield span


def traced_db(
    operation: str, describe: Callable[..., dict[str, Any]] | None = None
) -> Callable[
    [Callable[P, Coroutine[Any, Any, R]]], Callable[P, Coroutine[Any, Any, R]]
]:
    """Wraps an async repository method in a ``db_span``.

    ``describe`` receives the call's arguments and returns the (safe) attributes.
    """

    def decorator(
        function: Callable[P, Coroutine[Any, Any, R]],
    ) -> Callable[P, Coroutine[Any, Any, R]]:
        @functools.wraps(function)
        async def wrapper(*args: P.args, **kwargs: P.kwargs) -> R:
            if _provider is None:
                return await function(*args, **kwargs)
            attributes = describe(*args, **kwargs) if describe else None
            with db_span(operation, attributes):
                return await function(*args, **kwargs)

        return wrapper

    return decorator


# -- HTTP server span -------------------------------------------------------


class TracingMiddleware:
    """One SERVER span per request, continuing an incoming ``traceparent``."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or _provider is None
            or scope["path"] in UNTRACED_PATHS
        ):
            await self.app(scope, receive, send)
            return

        carrier = {
            key.decode("latin-1").lower(): value.decode("latin-1")
            for key, value in scope["headers"]
            if key in (b"traceparent", b"tracestate")
        }
        parent = _propagator.extract(carrier)
        method = scope["method"]
        status = 500
        started = time.monotonic()

        async def send_and_track(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        with get_tracer().start_as_current_span(
            f"HTTP {method}",
            context=parent,
            kind=SpanKind.SERVER,
            attributes={"http.request.method": method},
            record_exception=False,
            set_status_on_exception=False,
        ) as span:
            try:
                await self.app(scope, receive, send_and_track)
            except Exception as error:
                span.record_exception(error)
                raise
            finally:
                route = route_label(scope)
                span.update_name(f"{method} {route}")
                span.set_attribute("http.route", route)
                span.set_attribute("http.response.status_code", status)
                span.set_attribute(
                    "search.duration_ms", round((time.monotonic() - started) * 1000, 2)
                )
                if status >= 500:
                    span.set_status(Status(StatusCode.ERROR))


def current_span() -> trace.Span:
    return trace.get_current_span()
