"""Fixed-window rate limiting per client IP and per service token.

Defense in depth for an internal network: it limits the blast radius of a leaked
token or a runaway loop in the monolith. It is **not** a substitute for TLS or
for the controls of the edge in front of the monolith.

Two budgets are counted per window:

* **per IP**, for every request to ``/api/v1/search/*``, before authentication,
  so it also throttles token guessing and floods of malformed requests;
* **per token**, after authentication, so one credential cannot use more than its
  share no matter how many addresses it comes from. The key is a digest of the
  secret; the secret itself is never stored or logged.

State lives in process memory: it resets on restart and is per replica, which
matches the single-instance SQLite deployment. A fixed window allows up to twice
the limit across a window boundary; the limits are sized with that in mind.
``X-Forwarded-For`` is deliberately not trusted (anyone could forge it), so
behind a proxy every request shares the proxy's address; the per-token budget is
the one that tells callers apart.
"""

from __future__ import annotations

import hashlib
import logging
import math
import time
from collections.abc import Callable
from dataclasses import dataclass
from typing import Annotated

from fastapi import Depends
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from starlette.requests import Request
from starlette.types import ASGIApp
from starlette.types import Receive
from starlette.types import Scope
from starlette.types import Send

from search_service.auth import bearer
from search_service.config import Settings

logger = logging.getLogger(__name__)

PROTECTED_PREFIX = "/api/v1/search/"
# Memory bound: distinct keys tracked at once. A flood of spoofed addresses or
# random tokens cannot grow the table beyond this.
MAX_TRACKED_KEYS = 10_000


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


class RateLimited(Exception):
    def __init__(self, subject: str, decision: Decision, window_seconds: int) -> None:
        super().__init__(subject)
        self.subject = subject
        self.decision = decision
        self.window_seconds = window_seconds

    def response(self) -> JSONResponse:
        decision = self.decision
        return JSONResponse(
            status_code=429,
            content={
                "code": "rate_limited",
                "message": (
                    f"Limite de {decision.limit} requisições por "
                    f"{self.window_seconds}s excedido para este {self.subject}. "
                    f"Tente novamente em {decision.retry_after}s."
                ),
            },
            headers={
                "Retry-After": str(decision.retry_after),
                "RateLimit-Limit": str(decision.limit),
                "RateLimit-Remaining": "0",
                "RateLimit-Reset": str(decision.retry_after),
            },
        )


async def rate_limited_handler(_request: Request, error: Exception) -> JSONResponse:
    assert isinstance(error, RateLimited)
    return error.response()


def token_key(token: str) -> str:
    """Stable identity for a secret that does not reveal it."""
    return "token:" + hashlib.sha256(token.encode()).hexdigest()


def client_ip(scope: Scope) -> str:
    client = scope.get("client")
    return str(client[0]) if client else "unknown"


class IPRateLimitMiddleware:
    """Counts every request to ``/api/v1/search/*`` against its client IP."""

    def __init__(self, app: ASGIApp) -> None:
        self.app = app

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        if scope["type"] == "http" and scope["path"].startswith(PROTECTED_PREFIX):
            settings = Settings.from_env()
            if settings.rate_limit_enabled:
                window = settings.rate_limit_window_seconds
                decision = limiter.hit(
                    f"ip:{client_ip(scope)}", settings.rate_limit_ip_requests, window
                )
                if not decision.allowed:
                    logger.warning(
                        "rate limit exceeded for client address %s", client_ip(scope)
                    )
                    await RateLimited("endereço", decision, window).response()(
                        scope, receive, send
                    )
                    return
        await self.app(scope, receive, send)


async def enforce_token_rate_limit(
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    """Dependency run after authentication: counts the request for its token."""
    settings = Settings.from_env()
    if not settings.rate_limit_enabled or credentials is None:
        return
    window = settings.rate_limit_window_seconds
    decision = limiter.hit(
        token_key(credentials.credentials), settings.rate_limit_token_requests, window
    )
    if not decision.allowed:
        logger.warning("rate limit exceeded for a service token")
        raise RateLimited("token", decision, window)
