"""Aplicação FastAPI para o Search Service (Fase 2)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.routing import APIRoute
from pydantic import BaseModel

from search_service.audit import AuditMiddleware
from search_service.audit import configure_logging
from search_service.auth import PROBLEM_MEDIA_TYPE
from search_service.auth import ServiceAuthError
from search_service.auth import describe_token_policy
from search_service.auth import require_service_token
from search_service.auth import service_auth_error_handler
from search_service.config import Settings
from search_service.interfaces.limits import BodySizeLimitMiddleware
from search_service.interfaces.limits import QueryStringLimitMiddleware
from search_service.interfaces.routes import repo
from search_service.interfaces.routes import router
from search_service.rate_limit import IPRateLimitMiddleware
from search_service.rate_limit import RateLimited
from search_service.rate_limit import rate_limited_handler

logger = logging.getLogger(__name__)


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = Settings.from_env()
    logger.info(describe_token_policy(settings))
    if settings.legacy_tokens and not (settings.read_tokens or settings.write_tokens):
        logger.warning(
            "only the shared SEARCH_SERVICE_TOKEN is set: it grants read and "
            "write; set SEARCH_SERVICE_READ_TOKEN and SEARCH_SERVICE_WRITE_TOKEN "
            "to separate them"
        )
    yield


app = FastAPI(
    lifespan=lifespan,
    title="Search Service",
    version="1.8.0",
    description="Microsserviço de Busca desacoplado do Paperless-ngx (Fase 2).",
    servers=[{"url": "http://search-service:8002"}],
)


class HealthResponse(BaseModel):
    status: str
    service: str
    storage: str


@app.get(
    "/health",
    response_model=None,
    summary="Healthcheck do serviço",
    description="Unauthenticated liveness and storage check used by the container.",
    responses={
        200: {"model": HealthResponse, "description": "Serviço operacional"},
        503: {"model": HealthResponse, "description": "Storage indisponível"},
    },
)
async def health() -> dict[str, str] | JSONResponse:
    if not await repo.ping():
        return JSONResponse(
            status_code=503,
            content={
                "status": "degraded",
                "service": "search-service",
                "storage": "unavailable",
            },
        )
    return {"status": "ok", "service": "search-service", "storage": "sqlite"}


def _document_scopes(schema: dict[str, Any]) -> None:
    """Lists each operation's required scope in its security requirement.

    FastAPI only records scopes for OAuth2 schemes, so for the bearer scheme they
    are read back from the very dependency that enforces them.
    """
    for route in app.routes:
        if not isinstance(route, APIRoute):
            continue
        scopes = [
            scope
            for dependency in route.dependant.dependencies
            if dependency.call is require_service_token
            for scope in dependency.security_scopes or []
        ]
        if not scopes:
            continue
        for method in route.methods:
            operation = schema["paths"][route.path_format][method.lower()]
            operation["security"] = [{"bearerAuth": scopes}]


def openapi() -> dict[str, Any]:
    """The OpenAPI document, with auth failures typed as problem+json only.

    FastAPI also lists the error model under ``application/json``, which the
    service never sends for 401/403/503.
    """
    if app.openapi_schema is None:
        schema = get_openapi(
            title=app.title,
            version=app.version,
            description=app.description,
            servers=app.servers,
            routes=app.routes,
        )
        for item in schema["paths"].values():
            for operation in item.values():
                for status in ("401", "403", "503"):
                    content = operation["responses"].get(status, {}).get("content", {})
                    if PROBLEM_MEDIA_TYPE in content:
                        content.pop("application/json", None)
        _document_scopes(schema)
        app.openapi_schema = schema
    return app.openapi_schema


app.openapi = openapi  # type: ignore[method-assign]

# Fail fast on invalid limit settings instead of on the first bulk request.
Settings.from_env()

app.add_exception_handler(ServiceAuthError, service_auth_error_handler)
app.add_exception_handler(RateLimited, rate_limited_handler)
# Middleware added last runs first: the rate limit, then the cheap query string
# check, then the body caps, all before authentication and validation.
BULK_PATH = "/api/v1/search/index/bulk"
app.add_middleware(
    BodySizeLimitMiddleware,
    path=None,
    method=None,
    exclude=(BULK_PATH,),
    max_bytes=lambda: Settings.from_env().max_body_bytes,
)
app.add_middleware(
    BodySizeLimitMiddleware,
    path=BULK_PATH,
    max_bytes=lambda: Settings.from_env().bulk_max_bytes,
)
app.add_middleware(
    QueryStringLimitMiddleware,
    max_bytes=lambda: Settings.from_env().max_query_string_bytes,
)
# Outermost: even oversized or malformed requests count against the address.
app.add_middleware(IPRateLimitMiddleware)
# Outside everything: it also records refusals made by the layers below.
app.add_middleware(AuditMiddleware)
configure_logging()
app.include_router(router)
