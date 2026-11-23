"""Request identity and the structured access log.

This is the outermost middleware, so it sees every HTTP request, including the
ones answered by an inner layer (``401`` from authentication, ``429`` from the
rate limit, ``413`` from the body cap) and the ones that never reach a route.

* **Request ID.** The caller's ``X-Request-ID`` is honored when it is a sane
  token (1-128 printable ASCII characters, no spaces). Otherwise (absent, empty,
  too long, with control characters) the server mints a UUID4. Either way the
  resolved value is written back into the request headers, so every inner layer
  and the route read the same id, and it is returned in the ``X-Request-ID``
  response header. ``unknown`` never reaches a log line or a response.
* **Access log.** One ``http.access`` event per request on the
  ``ocr_service.access`` logger, written when the response is complete (or the
  application failed): method, path, status, latency, request id, client address
  and a fingerprint of the presented Bearer credential. The query string is never
  logged (it can carry secrets) and neither is the credential itself.

It replaces uvicorn's own access log, which is plain text and does not know the
request id (see :func:`ocr_service.logging.setup_logging`).

Written as plain ASGI (not ``BaseHTTPMiddleware``) so it adds no per-request task
and does not interfere with the streamed body handling of the inner layers.
"""

from __future__ import annotations

import logging
import re
import time
import uuid

from starlette.datastructures import Headers
from starlette.datastructures import MutableHeaders
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from ocr_service.auth import token_fingerprint

access_logger = logging.getLogger("ocr_service.access")

REQUEST_ID_HEADER = "X-Request-ID"
MAX_REQUEST_ID_CHARS = 128
# Printable ASCII without spaces: safe in a header, a log line and a URL.
_REQUEST_ID = re.compile(rf"[\x21-\x7e]{{1,{MAX_REQUEST_ID_CHARS}}}")


def resolve_request_id(supplied: str | None) -> str:
    """The caller's id when it is acceptable, otherwise a fresh UUID4."""
    if supplied and _REQUEST_ID.fullmatch(supplied):
        return supplied
    return str(uuid.uuid4())


def _presented_token(headers: Headers) -> str | None:
    scheme, _, value = headers.get("authorization", "").strip().partition(" ")
    value = value.strip()
    return value if scheme.lower() == "bearer" and value else None


def _level_for(status: int) -> int:
    if status >= 500:
        return logging.ERROR
    if status >= 400:
        return logging.WARNING
    return logging.INFO


class AccessLogMiddleware:
    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return

        started = time.perf_counter()
        headers = Headers(scope=scope)
        request_id = resolve_request_id(headers.get("x-request-id"))
        # Inner layers read the id from the request headers: hand them the resolved one.
        scope = {
            **scope,
            "headers": [
                *((k, v) for k, v in scope["headers"] if k != b"x-request-id"),
                (b"x-request-id", request_id.encode("ascii")),
            ],
        }
        status = 500  # what the caller gets if the application dies before answering
        # Inner layers add fields the access event should carry (the trace id).
        log_context: dict[str, str] = {}
        scope["ocr_log_context"] = log_context

        async def send_with_id(message: Message) -> None:
            nonlocal status
            if message["type"] == "http.response.start":
                status = message["status"]
                message.setdefault("headers", [])
                MutableHeaders(scope=message)[REQUEST_ID_HEADER] = request_id
            await send(message)

        try:
            await self.app(scope, receive, send_with_id)
        finally:
            client = scope.get("client")
            access_logger.log(
                _level_for(status),
                "http.access",
                extra={
                    "trace_id": request_id,
                    "request_id": request_id,
                    "http_status": status,
                    "latency_ms": max(0, round((time.perf_counter() - started) * 1000)),
                    "method": scope["method"],
                    "path": scope["path"],
                    "client_ip": client[0] if client else None,
                    "token_fp": token_fingerprint(_presented_token(headers)),
                    **log_context,
                },
            )
