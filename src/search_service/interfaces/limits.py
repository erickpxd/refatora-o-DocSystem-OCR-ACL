"""Request body size limit for endpoints that accept large payloads."""

from __future__ import annotations

from collections.abc import Callable

from starlette.responses import JSONResponse
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send


class BodySizeLimitMiddleware:
    """Answers 413 once a request body to ``path`` exceeds the byte limit.

    FastAPI reads the whole body before it runs dependencies, so the limit has
    to live at the ASGI layer to stop an oversized upload early. A declared
    ``Content-Length`` over the limit is rejected before reading anything; for
    chunked bodies the bytes are counted as they arrive and the request is cut
    off as soon as the limit is crossed. The limit is read per request so it
    follows the environment. ``path=None`` guards every path (minus ``exclude``)
    and ``method=None`` every method.
    """

    def __init__(
        self,
        app: ASGIApp,
        path: str | None,
        max_bytes: Callable[[], int],
        method: str | None = "POST",
        exclude: tuple[str, ...] = (),
    ) -> None:
        self.app = app
        self.path = path
        self.max_bytes = max_bytes
        self.method = method
        self.exclude = exclude

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if (
            scope["type"] != "http"
            or (self.path is not None and scope["path"] != self.path)
            or scope["path"] in self.exclude
            or (self.method is not None and scope["method"] != self.method)
        ):
            await self.app(scope, receive, send)
            return

        limit = self.max_bytes()
        declared = dict(scope["headers"]).get(b"content-length", b"")
        if declared.isdigit() and int(declared) > limit:
            await self._reject(scope, receive, send, limit)
            return

        received = 0
        rejected = False

        async def limited_receive() -> Message:
            nonlocal received, rejected
            if rejected:
                return {"type": "http.disconnect"}
            message = await receive()
            if message["type"] == "http.request":
                received += len(message.get("body", b""))
                if received > limit:
                    rejected = True
                    await self._reject(scope, receive, send, limit)
                    return {"type": "http.disconnect"}
            return message

        async def guarded_send(message: Message) -> None:
            # After the 413 went out, drop whatever the aborted app tries to say.
            if not rejected:
                await send(message)

        try:
            await self.app(scope, limited_receive, guarded_send)
        except Exception:
            # The app was told the client went away after the 413 was sent;
            # whatever it raises in response is not an error worth surfacing.
            if not rejected:
                raise

    @staticmethod
    async def _reject(scope: Scope, receive: Receive, send: Send, limit: int) -> None:
        response = JSONResponse(
            status_code=413,
            content={
                "code": "payload_too_large",
                "message": f"O corpo da requisição excede {limit} bytes.",
            },
        )
        await response(scope, receive, send)


class QueryStringLimitMiddleware:
    """Answers 414 when the query string is longer than the byte limit.

    The raw query string is what a client controls on a GET, so it is cut off
    before routing, authentication and validation spend any time on it.
    """

    def __init__(self, app: ASGIApp, max_bytes: Callable[[], int]) -> None:
        self.app = app
        self.max_bytes = max_bytes

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http":
            limit = self.max_bytes()
            if len(scope.get("query_string", b"")) > limit:
                response = JSONResponse(
                    status_code=414,
                    content={
                        "code": "query_string_too_long",
                        "message": f"A query string excede {limit} bytes.",
                    },
                )
                await response(scope, receive, send)
                return
        await self.app(scope, receive, send)
