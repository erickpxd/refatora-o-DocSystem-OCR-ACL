"""Structured JSON logs and request/trace correlation.

Every log line the service writes is one JSON object with at least ``ts``,
``level``, ``logger``, ``message`` and ``service``; lines written while a request
is in flight also carry ``request_id`` and ``trace_id``, so they can be joined
with the monolith's ACL logs. Each HTTP request ends with an access line with
``method``, ``path``, ``status``, ``latency_ms`` and, on failure, ``error_code``.

Correlation
-----------
* ``X-Request-ID``: kept when it is 1 to 64 characters of ``[A-Za-z0-9._:-]``,
  otherwise replaced by a generated id. Always echoed in the response.
* ``traceparent`` (W3C Trace Context, version 00): its trace id is kept, the
  response carries a ``traceparent`` with the same trace id, a new span id for
  this service and the caller's flags. Absent or invalid, a trace id is
  generated.

What is never logged
--------------------
Headers (so no ``Authorization``), request or response bodies, document fields.
The query string is logged only at DEBUG, as parameter names with values cut to
64 characters. Secrets never reach a log line; see ``search_service.audit`` for
the fingerprint used to tell credentials apart.
"""

from __future__ import annotations

import json
import logging
import re
import secrets
import sys
import time
import uuid
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import UTC
from datetime import datetime
from typing import Any
from urllib.parse import parse_qsl

from opentelemetry import trace
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

SERVICE_NAME = "search-service"
REQUEST_ID_HEADER = "X-Request-ID"
TRACEPARENT_HEADER = "traceparent"
PROBLEM_TYPE_PREFIX = "urn:paperless-search:problem:"

_REQUEST_ID = re.compile(r"[A-Za-z0-9._:-]{1,64}")
_TRACEPARENT = re.compile(r"00-([0-9a-f]{32})-([0-9a-f]{16})-([0-9a-f]{2})")
_MAX_ERROR_BODY = 4096
_MAX_DEBUG_PARAMS = 20
_MAX_DEBUG_VALUE = 64

logger = logging.getLogger("search_service.request")
root_logger = logging.getLogger("search_service")


@dataclass(frozen=True, slots=True)
class RequestContext:
    request_id: str
    trace_id: str
    trace_flags: str
    parent_span_id: str | None

    def traceparent(self, span_id: str) -> str:
        return f"00-{self.trace_id}-{span_id}-{self.trace_flags}"


request_context: ContextVar[RequestContext | None] = ContextVar(
    "request_context", default=None
)


def build_context(headers: dict[bytes, bytes]) -> RequestContext:
    supplied = headers.get(b"x-request-id", b"").decode("latin-1")
    request_id = supplied if _REQUEST_ID.fullmatch(supplied) else uuid.uuid4().hex

    header = headers.get(b"traceparent", b"").decode("latin-1").strip().lower()
    match = _TRACEPARENT.fullmatch(header)
    if match and set(match[1]) != {"0"} and set(match[2]) != {"0"}:
        return RequestContext(request_id, match[1], match[3], match[2])
    return RequestContext(request_id, uuid.uuid4().hex, "01", None)


# -- JSON formatting ---------------------------------------------------------------


class JsonFormatter(logging.Formatter):
    """One JSON object per line.

    Structured data goes in ``extra={"fields": {...}}`` and is merged into the
    object. A record from the audit logger *is* its fields (plus the envelope).
    """

    def format(self, record: logging.LogRecord) -> str:
        entry: dict[str, Any] = {
            "ts": datetime.fromtimestamp(record.created, UTC).isoformat(
                timespec="milliseconds"
            ),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "service": SERVICE_NAME,
        }
        context = request_context.get()
        if context is not None:
            entry["request_id"] = context.request_id
            entry["trace_id"] = context.trace_id
        fields = getattr(record, "fields", None)
        if isinstance(fields, dict):
            for key, value in fields.items():
                entry.setdefault(key, value)
        if record.exc_info:
            entry["exception"] = self.formatException(record.exc_info)
        return json.dumps(entry, ensure_ascii=True, default=str)


_HANDLER_MARK = "_search_service_json"


def configure_logging(level: str = "INFO") -> None:
    """Routes the service's (and uvicorn's) logs to stdout as JSON. Idempotent."""
    handler = next(
        (h for h in root_logger.handlers if getattr(h, _HANDLER_MARK, False)), None
    )
    if handler is None:
        handler = logging.StreamHandler(sys.stdout)
        handler.setFormatter(JsonFormatter())
        setattr(handler, _HANDLER_MARK, True)
        root_logger.addHandler(handler)
    root_logger.setLevel(level)
    # Uvicorn's own lines (startup, errors) use the same format; its plain-text
    # access log is replaced by the richer request line below.
    for name in ("uvicorn", "uvicorn.error", "uvicorn.access"):
        uvicorn_logger = logging.getLogger(name)
        uvicorn_logger.handlers = [handler]
        uvicorn_logger.propagate = False
    logging.getLogger("uvicorn.access").setLevel(logging.WARNING)


# -- request middleware ----------------------------------------------------------------


def error_code_for(status: int, body: bytes) -> str:
    """A stable machine-readable code for a failed response."""
    if status == 422:
        return "validation_error"
    try:
        data = json.loads(body)
    except ValueError:
        return f"http_{status}"
    if isinstance(data, dict):
        code = data.get("code")
        if isinstance(code, str):
            return code
        problem = data.get("type")
        if isinstance(problem, str) and problem.startswith(PROBLEM_TYPE_PREFIX):
            return problem[len(PROBLEM_TYPE_PREFIX) :]
    return f"http_{status}"


def debug_query(query_string: bytes) -> dict[str, str]:
    """Query parameters for DEBUG logs, with values cut short."""
    pairs = parse_qsl(query_string.decode("latin-1"), keep_blank_values=True)
    return {
        name[:_MAX_DEBUG_VALUE]: value[:_MAX_DEBUG_VALUE]
        for name, value in pairs[:_MAX_DEBUG_PARAMS]
    }


def _level_for(status: int, path: str) -> int:
    if status >= 500:
        return logging.ERROR
    if status >= 400:
        return logging.WARNING
    return logging.DEBUG if path in ("/health", "/metrics") else logging.INFO


class RequestLoggingMiddleware:
    """Correlation ids, response headers and one access line per request."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        context = build_context(dict(scope["headers"]))
        # With tracing on, the server span (started by the tracing middleware just
        # outside this one) is the source of truth: logs, the audit event and the
        # response header then name the span the collector will show.
        span = trace.get_current_span()
        span_context = span.get_span_context()
        recording = span.is_recording() and span_context.is_valid
        if recording:
            context = RequestContext(
                context.request_id,
                trace.format_trace_id(span_context.trace_id),
                "01" if span_context.trace_flags.sampled else "00",
                context.parent_span_id,
            )
        token = request_context.set(context)
        started = time.monotonic()
        state: dict[str, Any] = {"status": 500, "started": False, "body": b""}
        span_id = (
            trace.format_span_id(span_context.span_id)
            if recording
            else secrets.token_hex(8)
        )
        if recording:
            span.set_attribute("search.request_id", context.request_id)

        async def send_correlated(message: Message) -> None:
            if message["type"] == "http.response.start":
                state["status"] = message["status"]
                state["started"] = True
                message["headers"] = [
                    *message.get("headers", []),
                    (REQUEST_ID_HEADER.lower().encode(), context.request_id.encode()),
                    (
                        TRACEPARENT_HEADER.encode(),
                        context.traceparent(span_id).encode(),
                    ),
                ]
            elif (
                message["type"] == "http.response.body"
                and state["status"] >= 400
                and len(state["body"]) < _MAX_ERROR_BODY
            ):
                state["body"] += message.get("body", b"")
            await send(message)

        try:
            if logger.isEnabledFor(logging.DEBUG):
                logger.debug(
                    "request received",
                    extra={
                        "fields": {
                            "method": scope["method"],
                            "path": scope["path"],
                            "query": debug_query(scope.get("query_string", b"")),
                        }
                    },
                )
            try:
                await self.app(scope, receive, send_correlated)
            except Exception as error:
                if recording:
                    span.record_exception(error)
                logger.exception(
                    "unhandled error while serving the request",
                    extra={"fields": {"error_code": "internal_error"}},
                )
                if state["started"]:
                    raise
                state["status"] = 500
                await self._internal_error(send_correlated)
            self._log_access(scope, state, started)
        finally:
            request_context.reset(token)

    @staticmethod
    async def _internal_error(send: Send) -> None:
        body = json.dumps(
            {"code": "internal_error", "message": "Erro interno do servidor."}
        ).encode()
        await send(
            {
                "type": "http.response.start",
                "status": 500,
                "headers": [
                    (b"content-type", b"application/json"),
                    (b"content-length", str(len(body)).encode()),
                ],
            }
        )
        await send({"type": "http.response.body", "body": body})

    @staticmethod
    def _log_access(scope: Scope, state: dict[str, Any], started: float) -> None:
        status = state["status"]
        client = scope.get("client")
        fields: dict[str, Any] = {
            "method": scope["method"],
            "path": scope["path"],
            "status": status,
            "latency_ms": round((time.monotonic() - started) * 1000, 2),
            "client_ip": str(client[0]) if client else None,
        }
        if status >= 400:
            fields["error_code"] = (
                "internal_error"
                if status == 500 and not state["body"]
                else error_code_for(status, state["body"])
            )
        logger.log(
            _level_for(status, scope["path"]),
            "request completed",
            extra={"fields": fields},
        )
