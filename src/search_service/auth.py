"""Service-to-service authentication with read and write scopes.

This extends the shared-secret model the monolith already uses between its
services; it is not an IAM of its own (no users, OIDC or JWT). A caller proves
it holds a secret, and the secret decides which scope it gets:

* ``SEARCH_SERVICE_READ_TOKEN``  -> ``search:read``  (query)
* ``SEARCH_SERVICE_WRITE_TOKEN`` -> ``search:write`` (index, bulk, events,
  reconcile, delete)
* ``SEARCH_SERVICE_TOKEN``       -> both scopes (the original single secret)

Every variable accepts a comma-separated list so a secret can be rotated with
both values accepted during the switch. Secret values are never logged and never
appear in a response.
"""

from __future__ import annotations

import hmac
import logging
from collections.abc import Iterable
from typing import Annotated

from fastapi import Depends
from fastapi import Request
from fastapi.responses import JSONResponse
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.security import HTTPBearer
from fastapi.security import SecurityScopes

from search_service import audit
from search_service.config import Settings

logger = logging.getLogger(__name__)

READ_SCOPE = "search:read"
WRITE_SCOPE = "search:write"
REALM = "search-service"
PROBLEM_MEDIA_TYPE = "application/problem+json"

# The scheme name appears in the OpenAPI document (components.securitySchemes).
bearer = HTTPBearer(
    auto_error=False,
    scheme_name="bearerAuth",
    description=(
        "Shared service secret, sent as `Authorization: Bearer <token>`. The "
        "secret decides the scope: `search:read` (query) or `search:write` "
        "(index, bulk, events, reconcile, delete). Each operation lists the scope "
        "it needs; `SEARCH_SERVICE_TOKEN` grants both."
    ),
)


class ServiceAuthError(Exception):
    """An authentication or authorization failure, rendered as problem+json."""

    def __init__(
        self,
        status_code: int,
        slug: str,
        title: str,
        detail: str,
        challenge: str | None = None,
    ) -> None:
        super().__init__(detail)
        self.status_code = status_code
        self.slug = slug
        self.title = title
        self.detail = detail
        self.challenge = challenge

    def response(self) -> JSONResponse:
        headers = {"WWW-Authenticate": self.challenge} if self.challenge else None
        return JSONResponse(
            status_code=self.status_code,
            content={
                "type": f"urn:paperless-search:problem:{self.slug}",
                "title": self.title,
                "status": self.status_code,
                "detail": self.detail,
            },
            media_type=PROBLEM_MEDIA_TYPE,
            headers=headers,
        )


async def service_auth_error_handler(
    _request: Request, error: Exception
) -> JSONResponse:
    assert isinstance(error, ServiceAuthError)
    return error.response()


def accepted_tokens(settings: Settings, scope: str) -> tuple[str, ...]:
    scoped = settings.read_tokens if scope == READ_SCOPE else settings.write_tokens
    return (*scoped, *settings.legacy_tokens)


def granted_scopes(settings: Settings, supplied: str) -> frozenset[str]:
    """Scopes the supplied secret unlocks.

    Every configured secret is compared, with no early exit, so the time taken
    does not reveal which one matched or how much of it was right.
    """
    candidate = supplied.encode()
    granted: set[str] = set()
    for scope in (READ_SCOPE, WRITE_SCOPE):
        for token in accepted_tokens(settings, scope):
            if hmac.compare_digest(candidate, token.encode()):
                granted.add(scope)
    return frozenset(granted)


def _challenge(**parameters: str) -> str:
    quoted = "".join(f', {key}="{value}"' for key, value in parameters.items())
    return f'Bearer realm="{REALM}"{quoted}'


def _check(
    settings: Settings, required: Iterable[str], supplied: str | None
) -> ServiceAuthError | None:
    required_scopes = sorted(set(required))
    for scope in required_scopes:
        if not accepted_tokens(settings, scope):
            logger.error(
                "no secret is configured for scope %s: set %s or SEARCH_SERVICE_TOKEN",
                scope,
                "SEARCH_SERVICE_READ_TOKEN"
                if scope == READ_SCOPE
                else "SEARCH_SERVICE_WRITE_TOKEN",
            )
            return ServiceAuthError(
                503,
                "token-not-configured",
                "Service token not configured",
                f"Search Service sem token configurado para o escopo {scope}.",
            )

    if not supplied:
        logger.warning("request denied: no bearer token (scope %s)", required_scopes)
        return ServiceAuthError(
            401,
            "token-missing",
            "Authentication required",
            "Token ausente ou inválido.",
            _challenge(),
        )

    granted = granted_scopes(settings, supplied)
    if not granted:
        logger.warning("request denied: unknown token (scope %s)", required_scopes)
        return ServiceAuthError(
            401,
            "token-invalid",
            "Invalid token",
            "Token ausente ou inválido.",
            _challenge(error="invalid_token"),
        )
    if not set(required_scopes) <= granted:
        needed = " ".join(required_scopes)
        logger.warning(
            "request denied: token lacks scope %s (it grants %s)",
            needed,
            sorted(granted),
        )
        return ServiceAuthError(
            403,
            "insufficient-scope",
            "Insufficient scope",
            f"Token sem permissão para este recurso (escopo exigido: {needed}).",
            _challenge(error="insufficient_scope", scope=needed),
        )
    return None


def require_service_token(
    security_scopes: SecurityScopes,
    credentials: Annotated[HTTPAuthorizationCredentials | None, Depends(bearer)],
) -> None:
    """Dependency: use as ``Security(require_service_token, scopes=[...])``."""
    supplied = credentials.credentials if credentials else None
    failure = _check(Settings.from_env(), security_scopes.scopes, supplied)
    if failure is not None:
        raise failure
    audit.note(authenticated=True)


def describe_token_policy(settings: Settings) -> str:
    """A secret-free summary for the startup log."""
    return (
        f"service tokens: read={len(settings.read_tokens)} "
        f"write={len(settings.write_tokens)} "
        f"shared(read+write)={len(settings.legacy_tokens)}"
    )
