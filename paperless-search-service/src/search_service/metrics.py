"""Prometheus metrics for the search service.

Label policy: every label has a small, fixed set of values. Routes are labelled
with their *template* (``/api/v1/search/index/{document_id}``), never the raw
path; there is no ``q``, no ``document_id``, no token, tag or user label on any
series. Unknown paths share one ``unmatched`` route, so a scanner cannot create
new series.

Series
------
* ``search_http_requests_total{method,route,status}``
* ``search_http_request_duration_seconds{method,route}`` (histogram)
* ``search_index_operations_total{operation,outcome}``
* ``search_query_matches`` (histogram of ``total`` matches per query)
* ``search_storage_up`` (1 when the storage ping succeeds, measured on scrape)
* ``search_service_info{version}``
* process metrics (memory, open file descriptors, CPU) where the platform has
  them.
"""

from __future__ import annotations

import time
from typing import Final

from prometheus_client import CollectorRegistry
from prometheus_client import Counter
from prometheus_client import Gauge
from prometheus_client import Histogram
from prometheus_client import ProcessCollector
from prometheus_client import generate_latest
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from search_service.audit import action_for

CONTENT_TYPE: Final = "text/plain; version=0.0.4; charset=utf-8"
UNMATCHED: Final = "unmatched"

# Buckets tuned for a local SQLite/FTS5 service: most requests are a few ms.
DURATION_BUCKETS = (0.005, 0.01, 0.025, 0.05, 0.1, 0.25, 0.5, 1.0, 2.5, 5.0, 10.0)
MATCH_BUCKETS = (0, 1, 2, 5, 10, 25, 50, 100, 500, 1000, 10000)

# The only paths that get their own route label.
_ROUTE_BY_ACTION = {
    "index": "/api/v1/search/index",
    "bulk_index": "/api/v1/search/index/bulk",
    "change_event": "/api/v1/search/events",
    "delete": "/api/v1/search/index/{document_id}",
    "query": "/api/v1/search/query",
    "reconcile": "/api/v1/search/reconcile",
}
_FIXED_ROUTES = frozenset({"/health", "/metrics", "/openapi.json", "/docs"})

registry = CollectorRegistry(auto_describe=True)

requests_total = Counter(
    "search_http_requests_total",
    "HTTP requests by route template, method and status code.",
    ("method", "route", "status"),
    registry=registry,
)
request_duration = Histogram(
    "search_http_request_duration_seconds",
    "Time to serve an HTTP request, by route template and method.",
    ("method", "route"),
    buckets=DURATION_BUCKETS,
    registry=registry,
)
index_operations = Counter(
    "search_index_operations_total",
    "Index mutations by operation (index, bulk_item, change_event, delete) and "
    "outcome (success, failure, ignored, not_found).",
    ("operation", "outcome"),
    registry=registry,
)
query_matches = Histogram(
    "search_query_matches",
    "Number of matching documents per query (the response total).",
    buckets=MATCH_BUCKETS,
    registry=registry,
)
storage_up = Gauge(
    "search_storage_up",
    "1 when the last storage ping (taken on scrape) succeeded, else 0.",
    registry=registry,
)
service_info = Gauge(
    "search_service_info",
    "Constant 1, labelled with the service version.",
    ("version",),
    registry=registry,
)
ProcessCollector(registry=registry)


def operation(name: str, outcome: str, count: int = 1) -> None:
    """Counts index mutations; ``name`` and ``outcome`` come from fixed sets."""
    if count > 0:
        index_operations.labels(name, outcome).inc(count)


def route_label(scope: Scope) -> str:
    """The route template of a request, from a closed set of values."""
    route = scope.get("route")
    path_format = getattr(route, "path_format", None)
    if isinstance(path_format, str):
        return path_format
    path = str(scope["path"])
    if path in _FIXED_ROUTES:
        return path
    return _ROUTE_BY_ACTION.get(action_for(scope["method"], path), UNMATCHED)


class MetricsMiddleware:
    """Counts and times every HTTP request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.monotonic()
        status = 500

        async def send_and_track(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
            await send(message)

        try:
            await self.app(scope, receive, send_and_track)
        finally:
            method = scope["method"]
            route = route_label(scope)
            requests_total.labels(method, route, str(status)).inc()
            request_duration.labels(method, route).observe(time.monotonic() - started)


def render(storage_ok: bool, version: str) -> bytes:
    """The exposition text, with the on-demand gauges refreshed."""
    storage_up.set(1 if storage_ok else 0)
    service_info.labels(version).set(1)
    return generate_latest(registry)
