"""Request body cap enforced while the body streams in (before it is spooled).

Starlette parses a multipart body completely, spooling it to a temporary file,
before a route runs, so a size check inside the route only fires after an
oversized upload already reached disk. This ASGI middleware sits in front of the
route and cuts the request off earlier:

* a ``Content-Length`` above the cap is answered ``413`` at once, without
  reading a byte of the body;
* without it (chunked uploads) or with a lying one, the bytes are counted as the
  server delivers them, and the moment the cap is crossed the request is
  answered ``413`` and the rest of the body is not read.

The cap is ``max_upload_bytes`` plus a fixed allowance for the multipart framing
and the ``options`` part (:data:`MULTIPART_OVERHEAD_BYTES`), so a document of
exactly the limit still fits. The route keeps the exact check on the file part.
Bodies that pass are therefore at most ``max_upload_bytes + 64 KiB`` on disk.

It is written as plain ASGI (not ``BaseHTTPMiddleware``) because it has to wrap
``receive``. FastAPI turns any exception raised while parsing the body into a
generic 400, so the middleware answers by itself and then discards whatever the
application tries to send afterwards.
"""

from __future__ import annotations

import logging

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from ocr_service.schemas import CONTRACT_VERSION

logger = logging.getLogger("ocr_service")

# Room for the multipart boundaries, part headers and the (small) options JSON.
MULTIPART_OVERHEAD_BYTES = 64 * 1024
MAX_REQUEST_ID_CHARS = 128
BODY_METHODS = frozenset({"POST", "PUT", "PATCH"})


class BodyLimitMiddleware:
    def __init__(self, app: ASGIApp, max_upload_bytes: int) -> None:
        self.app = app
        self.max_upload_bytes = max_upload_bytes
        self.max_body_bytes = max_upload_bytes + MULTIPART_OVERHEAD_BYTES

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] != "http" or scope["method"] not in BODY_METHODS:
            await self.app(scope, receive, send)
            return

        headers = Headers(scope=scope)
        declared = headers.get("content-length", "")
        if declared.isdigit() and int(declared) > self.max_body_bytes:
            await self._reject(scope, send, headers, f"declared {declared} bytes")
            return

        received = 0
        rejected = False

        async def counting_receive() -> Message:
            nonlocal received, rejected
            if rejected:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > self.max_body_bytes:
                    rejected = True
                    await self._reject(scope, send, headers, f"streamed over {received} bytes")
                    # Make the application stop reading.
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            # After our 413 the application may still try to answer (its own
            # 400 for the interrupted body): drop it, the client has its answer.
            if not rejected:
                await send(message)

        await self.app(scope, counting_receive, guarded_send)

    async def _reject(self, scope: Scope, send: Send, headers: Headers, why: str) -> None:
        request_id = headers.get("x-request-id", "")[:MAX_REQUEST_ID_CHARS] or "unknown"
        logger.error(
            f"ocr.request.failed: payload_too_large - body {why}, cap {self.max_body_bytes}",
            extra={
                "trace_id": request_id,
                "document_type": None,
                "latency_ms": 0,
                "http_status": 413,
                "error_code": "payload_too_large",
            },
        )
        response = JSONResponse(
            status_code=413,
            media_type="application/problem+json",
            # The unread body makes the connection unusable for a next request.
            headers={"Connection": "close"},
            content={
                "schema_version": CONTRACT_VERSION,
                "request_id": request_id,
                "error": {
                    "code": "payload_too_large",
                    "message": (
                        f"Corpo da requisição excede o limite de {self.max_upload_bytes} bytes "
                        "do documento."
                    ),
                    "retryable": False,
                },
            },
        )

        async def no_receive() -> Message:  # the response never reads the request
            return {"type": "http.disconnect"}

        await response(scope, no_receive, send)
