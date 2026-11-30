"""Bounded upstream calls and telemetry using fixed-cardinality labels."""

import asyncio
import json
import logging
import random
import re
import secrets
import time
from datetime import UTC, datetime

import httpx
from prometheus_client import CollectorRegistry, Counter, Histogram

from bff.security import ApiError

LOGGER = logging.getLogger("bff")
LOGGER.setLevel(logging.INFO)
LOGGER.addHandler(logging.StreamHandler())
LOGGER.propagate = False
TRANSIENT = {502, 503, 504}
TRACE = re.compile(r"00-([a-f0-9]{32})-([a-f0-9]{16})-([a-f0-9]{2})")


def log(event, **fields):
    level = (
        logging.WARNING
        if fields.get("outcome", "ok") != "ok" or event == "search_fallback"
        else logging.INFO
    )
    LOGGER.log(
        level,
        json.dumps(
            {
                "timestamp": datetime.now(UTC).isoformat(timespec="milliseconds"),
                "service": "paperless-bff",
                "level": logging.getLevelName(level),
                "event": event,
                **fields,
            }
        ),
    )


class Telemetry:
    def __init__(self):
        self.registry = CollectorRegistry()
        self.latency = Histogram(
            "bff_upstream_duration_seconds",
            "Latency per upstream attempt",
            ["upstream", "operation"],
            registry=self.registry,
        )
        self.errors = Counter(
            "bff_upstream_errors_total",
            "Errors by upstream and outcome",
            ["upstream", "operation", "outcome"],
            registry=self.registry,
        )
        self.fallbacks = Counter(
            "bff_search_fallback_total",
            "Fallbacks to the legacy search engine",
            ["reason"],
            registry=self.registry,
        )


class Upstreams:
    def __init__(self, paperless, search, ocr, search_token, metrics):
        self.urls = {
            "paperless": paperless.rstrip("/"),
            "search": search.rstrip("/"),
            "ocr": ocr.rstrip("/"),
        }
        self.search_token = search_token
        self.metrics = metrics

    async def call(
        self,
        request,
        service,
        operation,
        path,
        *,
        budget,
        attempts=1,
        method="GET",
        token=None,
        headers=None,
        **kwargs,
    ):
        outgoing = {"X-Request-ID": request.state.request_id}
        incoming_trace = TRACE.fullmatch(request.headers.get("traceparent", ""))
        trace_id = request.state.trace_id
        flags = (
            incoming_trace[3]
            if incoming_trace and incoming_trace[1] == trace_id
            else "01"
        )
        if token:
            outgoing["Authorization"] = (
                "Token " if service == "paperless" else "Bearer "
            ) + token
        outgoing.update(headers or {})
        for attempt in range(1, attempts + 1):
            outgoing["traceparent"] = f"00-{trace_id}-{secrets.token_hex(8)}-{flags}"
            started = time.monotonic()
            status = None
            try:
                async with asyncio.timeout(budget):
                    response = await request.app.state.client.request(
                        method,
                        self.urls[service] + path,
                        headers=outgoing,
                        timeout=httpx.Timeout(
                            budget,
                            connect=min(budget, 0.08 if service == "search" else 0.25),
                        ),
                        **kwargs,
                    )
                status = response.status_code
                outcome = "ok" if 200 <= status < 300 else f"http_{status // 100}xx"
                retry = status in TRANSIENT
            except (TimeoutError, httpx.TimeoutException) as exc:
                outcome = (
                    "connect" if isinstance(exc, httpx.ConnectTimeout) else "timeout"
                )
                retry = outcome == "connect"
            except httpx.TransportError:
                outcome = "network"
                retry = True

            seconds = time.monotonic() - started
            self.metrics.latency.labels(service, operation).observe(seconds)
            if outcome != "ok":
                self.metrics.errors.labels(service, operation, outcome).inc()
            log(
                "upstream",
                request_id=request.state.request_id,
                trace_id=trace_id,
                upstream=service,
                operation=operation,
                attempt=attempt,
                status=status,
                outcome=outcome,
                duration_ms=round(seconds * 1000, 2),
            )
            if retry and attempt < attempts:
                await asyncio.sleep(
                    0.05 * 2 ** (attempt - 1) + random.uniform(0, 0.025)
                )
                continue
            if status is not None:
                return response
            raise ApiError(504 if outcome == "timeout" else 503, outcome)
        raise AssertionError("An upstream call needs at least one attempt")

    def invalid_payload(self, request, service, operation):
        self.metrics.errors.labels(service, operation, "invalid_payload").inc()
        log(
            "upstream_invalid_payload",
            request_id=request.state.request_id,
            trace_id=request.state.trace_id,
            upstream=service,
            operation=operation,
        )
        return ApiError(502, "invalid_upstream_payload")
