"""Middleware de Autenticação IAM (Bearer Token) e Contexto de Trace."""

from __future__ import annotations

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


class AuthMiddleware(BaseHTTPMiddleware):
    def __init__(self, app: ASGIApp, settings: Settings) -> None:
        super().__init__(app)
        self._settings = settings

    async def dispatch(self, request: Request, call_next: RequestResponseEndpoint) -> Response:
        # Endpoints abertos (health e openapi docs)
        path = request.url.path
        if path in {"/health", "/api/v1/ocr/health", "/docs", "/openapi.json"}:
            return await call_next(request)

        token = self._settings.api_token
        if not token:
            return JSONResponse(
                status_code=503,
                media_type="application/problem+json",
                content={
                    "schema_version": CONTRACT_VERSION,
                    "request_id": request.headers.get("x-request-id", "unknown"),
                    "error": {
                        "code": "service_misconfigured",
                        "message": "Token de autenticação do serviço não configurado.",
                        "retryable": False,
                    },
                },
            )

        auth_header = request.headers.get("authorization", "")
        expected = f"Bearer {token}"
        if not auth_header or not hmac.compare_digest(auth_header, expected):
            return JSONResponse(
                status_code=401,
                media_type="application/problem+json",
                content={
                    "schema_version": CONTRACT_VERSION,
                    "request_id": request.headers.get("x-request-id", "unknown"),
                    "error": {
                        "code": "unauthorized",
                        "message": "Token de autorização ausente ou inválido.",
                        "retryable": False,
                    },
                },
            )

        return await call_next(request)
