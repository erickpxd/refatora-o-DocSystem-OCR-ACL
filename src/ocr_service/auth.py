"""Service-to-service authentication: a shared Bearer secret, with an audit trail.

This extends the shared-secret model the monolith already uses between its
internal services (the same one the Search Service follows); it is not an IAM of
its own (no users, OIDC, JWT or token endpoint).

* ``OCR_SERVICE_TOKEN`` holds one secret, or a comma-separated list: **every
  listed secret is accepted**. That list is the dual-accept window of a rotation
  (see docs/token-rotation.md). The monolith always sends a single value.
* The comparison is constant-time and checks every configured secret without an
  early exit, so the time taken does not reveal which one matched.
* Fail closed: with no secret configured every protected request is a ``503``.
* Open paths (health, Swagger, OpenAPI) need no credential; there is one
  protected scope, "process documents", because the only caller is the ACL.

Refusals are answered as problem+json and written to the audit logger
(``ocr_service.audit``): see :func:`audit_denied`. Secret values are never logged
and never appear in a response.
"""

from __future__ import annotations

import hashlib
import hmac
import logging

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.middleware.base import RequestResponseEndpoint
from starlette.requests import Request
from starlette.responses import JSONResponse
from starlette.responses import Response
from starlette.types import ASGIApp

from ocr_service.config import Settings
from ocr_service.schemas import CONTRACT_VERSION

logger = logging.getLogger("ocr_service")
audit_logger = logging.getLogger("ocr_service.audit")
# Independent of OCR_SERVICE_LOG_LEVEL: raising it must not drop the evidence.
audit_logger.setLevel(logging.INFO)

REALM = "ocr-service"
OPEN_PATHS = frozenset({"/health", "/api/v1/ocr/health", "/docs", "/openapi.json"})
MAX_REQUEST_ID_CHARS = 128


def request_id_of(request: Request) -> str:
    """The caller's X-Request-ID, bounded; ``unknown`` when absent."""
    return request.headers.get("x-request-id", "")[:MAX_REQUEST_ID_CHARS] or "unknown"


def _challenge(error: str | None = None) -> str:
    """The RFC 6750 ``WWW-Authenticate`` value."""
    if error:
        return f'Bearer realm="{REALM}", error="{error}"'
    return f'Bearer realm="{REALM}"'


def _bearer_value(authorization: str) -> str | None:
    """The credential of a ``Bearer`` header, or None for anything else."""
    scheme, _, value = authorization.strip().partition(" ")
    value = value.strip()
    if scheme.lower() != "bearer" or not value:
        return None
    return value


def token_fingerprint(value: str | None) -> str | None:
    """Short non-reversible fingerprint of a presented secret (12 hex chars).

    It identifies a credential across events without revealing it; a wrong
    secret yields the fingerprint of the wrong value, never of a valid one.
    """
    if not value:
        return None
    return hashlib.sha256(value.encode()).hexdigest()[:12]


def accepts(settings: Settings, supplied: str) -> bool:
    """Constant-time check against every configured secret (no early exit)."""
    candidate = supplied.encode()
    matched = False
    for token in settings.api_tokens:
        if hmac.compare_digest(candidate, token.encode()):
            matched = True
    return matched


def audit_denied(
    request: Request,
    *,
    outcome: str,
    status: int,
    error_code: str,
    supplied: str | None = None,
) -> None:
    """One audit event for a refused request. Never carries a secret."""
    request_id = request_id_of(request)
    client = request.client
    audit_logger.log(
        logging.ERROR if status >= 500 else logging.WARNING,
        "audit.auth_denied",
        extra={
            "trace_id": request_id,
            "request_id": request_id,
            "category": "auth",
            "outcome": outcome,
            "http_status": status,
            "error_code": error_code,
            "client_ip": client.host if client else None,
            "method": request.method,
            "path": request.url.path,
            "token_fp": token_fingerprint(supplied),
        },
    )


def _problem(
    request: Request,
    status: int,
    code: str,
    message: str,
    challenge: str | None = None,
) -> JSONResponse:
    return JSONResponse(
        status_code=status,
        media_type="application/problem+json",
        headers={"WWW-Authenticate": challenge} if challenge else None,
        content={
            "schema_version": CONTRACT_VERSION,
            "request_id": request_id_of(request),
            "error": {"code": code, "message": message, "retryable": False},
        },
    )


class AuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        super().__init__(app)
        self._settings = settings

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Open endpoints (health and API docs).
        if request.url.path in OPEN_PATHS:
            return await call_next(request)

        if not self._settings.api_tokens:
            audit_denied(
                request,
                outcome="service_misconfigured",
                status=503,
                error_code="service_misconfigured",
            )
            # No challenge: retrying with other credentials cannot help.
            return _problem(
                request,
                503,
                "service_misconfigured",
                "Token de autenticação do serviço não configurado.",
            )

        supplied = _bearer_value(request.headers.get("authorization", ""))
        if supplied is None:
            audit_denied(request, outcome="missing_token", status=401, error_code="unauthorized")
            return _problem(
                request,
                401,
                "unauthorized",
                "Token de autorização ausente ou inválido.",
                _challenge(),
            )
        if not accepts(self._settings, supplied):
            audit_denied(
                request,
                outcome="invalid_token",
                status=401,
                error_code="unauthorized",
                supplied=supplied,
            )
            return _problem(
                request,
                401,
                "unauthorized",
                "Token de autorização ausente ou inválido.",
                _challenge("invalid_token"),
            )

        return await call_next(request)
