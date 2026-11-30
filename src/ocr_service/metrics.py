"""Prometheus metrics: what the service does, with labels that stay few.

Exposed at ``GET /metrics`` (Prometheus text format, behind the service Bearer
token like every non-health path).

Cardinality is bounded by construction, never by trusting input:

* ``route`` is one of the app's own route paths, or ``unmatched``; a request for
  ``/anything/else`` does not create a series;
* ``method`` is one of the standard verbs, or ``OTHER``;
* ``mime_type`` is only labeled after the MIME allow-list check, so it is one of
  four values; ``error_code`` is one of the engine's few codes.

No request id, filename, document id, token or client address is ever a label.

With several uvicorn workers every process has its own memory, so a scrape would
see one worker at random. When ``PROMETHEUS_MULTIPROC_DIR`` is set (the image
sets it) the client library shares the values through files in that directory
and :func:`render` aggregates all workers. The variable must be set before this
module is imported.
"""

from __future__ import annotations

import os
import time

from prometheus_client import CONTENT_TYPE_LATEST
from prometheus_client import REGISTRY
from prometheus_client import CollectorRegistry
from prometheus_client import Counter
from prometheus_client import Gauge
from prometheus_client import Histogram
from prometheus_client import generate_latest
from prometheus_client import multiprocess
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

__all__ = [
    "CONTENT_TYPE_LATEST",
    "MetricsMiddleware",
    "observe_engine",
    "route_label",
    "record_engine_error",
    "record_processed",
    "render",
    "set_engine_available",
]

NAMESPACE = "ocr"
UNMATCHED_ROUTE = "unmatched"
KNOWN_METHODS = frozenset({"GET", "HEAD", "POST", "PUT", "PATCH", "DELETE", "OPTIONS"})

# Seconds. HTTP covers health probes up to a large multi-page PDF.
_HTTP_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 30, 60, 120)
_OCR_BUCKETS = (0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 30, 60, 120)
# Tesseract's mean confidence is 0-100.
_CONFIDENCE_BUCKETS = (10, 20, 30, 40, 50, 60, 70, 80, 85, 90, 95, 100)

HTTP_REQUESTS = Counter(
    "http_requests_total",
    "HTTP requests by method, route and status code.",
    ["method", "route", "status"],
    namespace=NAMESPACE,
)
HTTP_DURATION = Histogram(
    "http_request_duration_seconds",
    "HTTP request duration by method and route, as seen by the outermost middleware.",
    ["method", "route"],
    namespace=NAMESPACE,
    buckets=_HTTP_BUCKETS,
)
PROCESSING_DURATION = Histogram(
    "processing_duration_seconds",
    "Time spent in the OCR engine for one document.",
    ["mime_type", "outcome"],
    namespace=NAMESPACE,
    buckets=_OCR_BUCKETS,
)
PAGES_PROCESSED = Counter(
    "pages_processed_total",
    "Pages of successfully processed documents.",
    ["mime_type"],
    namespace=NAMESPACE,
)
MEAN_CONFIDENCE = Histogram(
    "mean_confidence",
    "Mean OCR confidence (0-100) of each successfully processed document.",
    ["mime_type"],
    namespace=NAMESPACE,
    buckets=_CONFIDENCE_BUCKETS,
)
ENGINE_ERRORS = Counter(
    "engine_errors_total",
    "Documents the OCR engine rejected or failed on, by error code.",
    ["error_code"],
    namespace=NAMESPACE,
)
ENGINE_AVAILABLE = Gauge(
    "engine_available",
    "1 when the Tesseract engine answered the last health check, 0 when it did not.",
    namespace=NAMESPACE,
    multiprocess_mode="livemostrecent",
)


def observe_engine(mime_type: str, outcome: str, seconds: float) -> None:
    PROCESSING_DURATION.labels(mime_type, outcome).observe(seconds)


def record_processed(mime_type: str, pages: int, mean_confidence: float | None) -> None:
    PAGES_PROCESSED.labels(mime_type).inc(pages)
    if mean_confidence is not None:
        MEAN_CONFIDENCE.labels(mime_type).observe(mean_confidence)


def record_engine_error(error_code: str) -> None:
    ENGINE_ERRORS.labels(error_code).inc()


def set_engine_available(available: bool) -> None:
    ENGINE_AVAILABLE.set(1 if available else 0)


def render() -> bytes:
    """The exposition text; all workers' values when running multi-process."""
    if os.environ.get("PROMETHEUS_MULTIPROC_DIR"):
        registry = CollectorRegistry()
        multiprocess.MultiProcessCollector(registry)  # type: ignore[no-untyped-call]
        return generate_latest(registry)
    return generate_latest(REGISTRY)


def route_label(scope: Scope) -> str:
    """The request path if it is one of the app's own routes, else ``unmatched``.

    Routing happens after authentication, so ``scope["route"]`` is not set yet for
    a ``401``: the path is matched against the app's routes instead. Whatever the
    caller sends outside them collapses into one value.
    """
    routes = getattr(scope.get("app"), "routes", ())
    return (
        scope["path"]
        if any(scope["path"] == getattr(r, "path", None) for r in routes)
        else (UNMATCHED_ROUTE)
    )


class MetricsMiddleware:
    """Counts every HTTP request and times it, outside every other layer."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        status = 500  # what the caller gets if the application dies before answering

        async def send_capturing_status(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_capturing_status)
        finally:
            method = scope["method"] if scope["method"] in KNOWN_METHODS else "OTHER"
            route = route_label(scope)
            HTTP_REQUESTS.labels(method, route, str(status)).inc()
            HTTP_DURATION.labels(method, route).observe(time.perf_counter() - started)
