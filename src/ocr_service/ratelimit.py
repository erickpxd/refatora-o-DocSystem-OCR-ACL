"""Fixed-window rate limiting of the OCR endpoints, per client IP and per token.

OCR is CPU-heavy: a runaway loop in the monolith or a leaked token could keep
every worker busy and starve legitimate documents. This is **defense in depth on
an internal network**: it limits the blast radius of such a caller. It is not a
substitute for TLS, network policy or the edge in front of the monolith.

Two budgets are counted per window, on ``POST`` to the process endpoints only
(health, ``/docs`` and ``/openapi.json`` are never counted and never limited, so
probes keep working under load):

* **per IP**, *before* authentication, so it also throttles token guessing and
  floods of malformed requests;
* **per token**, *after* authentication, so one credential cannot use more than
  its share from any number of addresses. The key is a digest of the secret; the
  secret itself is never stored or logged. During a rotation the old and the new
  secret are separate budgets.

A refusal is ``429`` with ``Retry-After`` (whole seconds until the window rolls
over) and the ``RateLimit-*`` headers, answered **without reading the request
body**, so shedding load does not cost the upload.

State lives in process memory: it resets on restart and **is per worker
process**. The image runs uvicorn with several workers, each with its own
counters, so the service-wide ceiling is up to ``workers x`` the configured
value. A fixed window also allows up to twice the limit across a window
boundary. ``X-Forwarded-For`` is deliberately not trusted (anyone could forge
it): behind a proxy every request shares the proxy's address and the per-token
budget is the one that tells callers apart.
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass

from starlette.datastructures import Headers
from starlette.responses import JSONResponse
from starlette.types import ASGIApp
from starlette.types import Message
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from ocr_service.auth import audit_logger
from ocr_service.auth import token_fingerprint
from ocr_service.config import Settings
from ocr_service.schemas import CONTRACT_VERSION

logger = logging.getLogger("ocr_service")

LIMITED_PATHS = frozenset({"/v1/ocr", "/api/v1/ocr/process"})
LIMITED_METHODS = frozenset({"POST"})
# Memory bound: distinct keys tracked at once. A flood of spoofed addresses or
# random tokens cannot grow the table beyond this.
MAX_TRACKED_KEYS = 10_000
MAX_REQUEST_ID_CHARS = 128


@dataclass(frozen=True, slots=True)
class RateLimitConfig:
    enabled: bool
    window_seconds: int
    token_requests: int
    ip_requests: int

    @classmethod
    def from_settings(cls, settings: Settings) -> RateLimitConfig:
        return cls(
            enabled=settings.rate_limit_enabled,
            window_seconds=settings.rate_limit_window_seconds,
            token_requests=settings.rate_limit_token_requests,
            ip_requests=settings.rate_limit_ip_requests,
        )


@dataclass(frozen=True, slots=True)
class Decision:
    allowed: bool
    limit: int
    remaining: int
    retry_after: int  # whole seconds until the window rolls over (>= 1)


class FixedWindowLimiter:
    def __init__(self, clock: Callable[[], float] = time.monotonic) -> None:
        self.clock = clock
        # key -> [window index, hits in that window]; insertion-ordered.
        self._windows: dict[str, list[int]] = {}

    def reset(self) -> None:
        self._windows.clear()

    def hit(self, key: str, limit: int, window_seconds: int) -> Decision:
        now = self.clock()
        index = int(now // window_seconds)
        entry = self._windows.get(key)
        if entry is None or entry[0] != index:
            self._make_room(index)
            entry = [index, 0]
            self._windows[key] = entry
        retry_after = max(1, math.ceil((index + 1) * window_seconds - now))
        if entry[1] >= limit:
            return Decision(False, limit, 0, retry_after)
        entry[1] += 1
        return Decision(True, limit, limit - entry[1], retry_after)

    def _make_room(self, current_index: int) -> None:
        if len(self._windows) < MAX_TRACKED_KEYS:
            return
        # Expired windows first, then the oldest keys if that was not enough.
        for key in [k for k, v in self._windows.items() if v[0] != current_index]:
            del self._windows[key]
        while len(self._windows) >= MAX_TRACKED_KEYS:
            del self._windows[next(iter(self._windows))]

    @property
    def tracked_keys(self) -> int:
        return len(self._windows)


limiter = FixedWindowLimiter()


def token_key(token: str) -> str:
    """Stable identity for a secret that does not reveal it."""
    return "token:" + hashlib.sha256(token.encode()).hexdigest()


def client_ip(scope: Scope) -> str:
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


def _is_limited(scope: Scope) -> bool:
    return (
        scope["type"] == "http"
        and scope["method"] in LIMITED_METHODS
        and scope["path"] in LIMITED_PATHS
    )


async def _refuse(
    scope: Scope,
    send: Send,
    decision: Decision,
    config: RateLimitConfig,
    *,
    subject: str,
    fingerprint: str | None,
) -> None:
    headers = Headers(scope=scope)
    request_id = headers.get("x-request-id", "")[:MAX_REQUEST_ID_CHARS] or "unknown"
    audit_logger.warning(
        "audit.rate_limited",
        extra={
            "trace_id": request_id,
            "request_id": request_id,
            "category": "rate_limit",
            "outcome": "rate_limited",
            "subject": subject,
            "http_status": 429,
            "error_code": "rate_limited",
            "client_ip": client_ip(scope),
            "method": scope["method"],
            "path": scope["path"],
            "token_fp": fingerprint,
            "limit": decision.limit,
            "window_seconds": config.window_seconds,
        },
    )
    response = JSONResponse(
        status_code=429,
        media_type="application/problem+json",
        headers={
            "Retry-After": str(decision.retry_after),
            "RateLimit-Limit": str(decision.limit),
            "RateLimit-Remaining": "0",
            "RateLimit-Reset": str(decision.retry_after),
            # The body was not read; the connection cannot be reused for a next request.
            "Connection": "close",
        },
        content={
            "schema_version": CONTRACT_VERSION,
            "request_id": request_id,
            "error": {
                "code": "rate_limited",
                "message": (
                    f"Limite de {decision.limit} requisições por {config.window_seconds}s "
                    f"excedido para este {subject}. Tente novamente em {decision.retry_after}s."
                ),
                "retryable": True,
            },
        },
    )

    async def no_receive() -> Message:  # the response never reads the request
        return {"type": "http.disconnect"}

    await response(scope, no_receive, send)


class IPRateLimitMiddleware:
    """Counts every POST to a process endpoint against its client IP.

    Placed *before* authentication, so anonymous floods and token guessing count.
    """

    def __init__(
        self,
        app: ASGIApp,
        config: RateLimitConfig,
        window_limiter: FixedWindowLimiter | None = None,
    ) -> None:
        self.app = app
        self.config = config
        self.limiter = window_limiter or limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.config.enabled and _is_limited(scope):
            decision = self.limiter.hit(
                f"ip:{client_ip(scope)}", self.config.ip_requests, self.config.window_seconds
            )
            if not decision.allowed:
                logger.warning("rate limit exceeded for client address %s", client_ip(scope))
                await _refuse(
                    scope, send, decision, self.config, subject="endereço", fingerprint=None
                )
                return
        await self.app(scope, receive, send)


class TokenRateLimitMiddleware:
    """Counts every authenticated POST to a process endpoint against its token.

    Placed *after* authentication: it only sees requests whose Bearer secret was
    accepted, so it never keys a table on attacker-chosen garbage.
    """

    def __init__(
        self,
        app: ASGIApp,
        config: RateLimitConfig,
        window_limiter: FixedWindowLimiter | None = None,
    ) -> None:
        self.app = app
        self.config = config
        self.limiter = window_limiter or limiter

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if self.config.enabled and _is_limited(scope):
            _scheme, _, value = Headers(scope=scope).get("authorization", "").strip().partition(" ")
            value = value.strip()
            if value:
                decision = self.limiter.hit(
                    token_key(value), self.config.token_requests, self.config.window_seconds
                )
                if not decision.allowed:
                    logger.warning("rate limit exceeded for a service token")
                    await _refuse(
                        scope,
                        send,
                        decision,
                        self.config,
                        subject="token",
                        fingerprint=token_fingerprint(value),
                    )
                    return
        await self.app(scope, receive, send)
