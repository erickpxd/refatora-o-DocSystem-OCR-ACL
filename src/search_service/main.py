"""Aplicação FastAPI para o Search Service (Fase 2)."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from typing import Any

from fastapi import FastAPI
from fastapi.openapi.utils import get_openapi
from fastapi.responses import JSONResponse
from fastapi.responses import Response
from fastapi.routing import APIRoute
from pydantic import BaseModel

from search_service import tracing
from search_service.audit import AuditMiddleware
from search_service.auth import PROBLEM_MEDIA_TYPE
from search_service.auth import ServiceAuthError
from search_service.auth import describe_token_policy
from search_service.auth import require_service_token
from search_service.auth import service_auth_error_handler
from search_service.config import Settings
from search_service.interfaces.limits import BodySizeLimitMiddleware
from search_service.interfaces.limits import QueryStringLimitMiddleware
from search_service.interfaces.routes import MAX_CONTENT_CHARS
from search_service.interfaces.routes import MAX_QUERY_CHARS
from search_service.interfaces.routes import MAX_QUERY_TERMS
from search_service.interfaces.routes import repo
from search_service.interfaces.routes import router
from search_service.metrics import CONTENT_TYPE as METRICS_CONTENT_TYPE
from search_service.metrics import MetricsMiddleware
from search_service.metrics import render as render_metrics
from search_service.observability import RequestLoggingMiddleware
from search_service.observability import configure_logging
from search_service.rate_limit import IPRateLimitMiddleware
from search_service.rate_limit import RateLimited
from search_service.rate_limit import rate_limited_handler

configure_logging(Settings.from_env().log_level)
logger = logging.getLogger(__name__)


def startup_summary(settings: Settings) -> dict[str, Any]:
    """The effective configuration, safe to log: counts and numbers, no secrets."""
    return {
        "version": app.version,
        "log_level": settings.log_level,
        "database_path": settings.database_path,
        "auth": {
            "enabled": bool(
                settings.legacy_tokens or settings.read_tokens or settings.write_tokens
            ),
            "read_tokens": len(settings.read_tokens),
            "write_tokens": len(settings.write_tokens),
            "shared_tokens": len(settings.legacy_tokens),
        },
        "limits": {
            "max_body_bytes": settings.max_body_bytes,
            "bulk_max_bytes": settings.bulk_max_bytes,
            "bulk_max_items": settings.bulk_max_items,
            "max_query_string_bytes": settings.max_query_string_bytes,
            "max_content_chars": MAX_CONTENT_CHARS,
            "max_query_chars": MAX_QUERY_CHARS,
            "max_query_terms": MAX_QUERY_TERMS,
        },
        "rate_limit": {
            "enabled": settings.rate_limit_enabled,
            "window_seconds": settings.rate_limit_window_seconds,
            "token_requests": settings.rate_limit_token_requests,
            "ip_requests": settings.rate_limit_ip_requests,
        },
        "tracing": tracing.summary(),
        "audit": {
            "enabled": settings.audit_enabled,
            "read_sample_rate": settings.audit_read_sample_rate,
            "max_document_ids": settings.audit_max_document_ids,
        },
    }


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    settings = Settings.from_env()
    logger.info("search service starting", extra={"fields": startup_summary(settings)})
    logger.info(describe_token_policy(settings))
    if settings.legacy_tokens and not (settings.read_tokens or settings.write_tokens):
        logger.warning(
            "only the shared SEARCH_SERVICE_TOKEN is set: it grants read and "
            "write; set SEARCH_SERVICE_READ_TOKEN and SEARCH_SERVICE_WRITE_TOKEN "
            "to separate them"
        )
    try:
        yield
    finally:
        tracing.flush()


VERSION = "1.8.0"
tracing.configure(VERSION)
app = FastAPI(
    lifespan=lifespan,
    title="Search Service",
    version=VERSION,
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


@app.get(
    "/metrics",
    response_model=None,
    response_class=Response,
    summary="Métricas Prometheus",
    description=(
        "Prometheus text exposition format: request counts and durations by route "
        "template, index operations by outcome, matches per query, the storage "
        "ping and process metrics. Unauthenticated, like /health: keep it on the "
        "internal network. SEARCH_METRICS_ENABLED=false turns it into a 404."
    ),
    responses={
        200: {
            "description": "Prometheus text format (version 0.0.4).",
            "content": {METRICS_CONTENT_TYPE: {"schema": {"type": "string"}}},
        },
        404: {
            "description": "Metrics are disabled (SEARCH_METRICS_ENABLED=false).",
            "content": {"application/json": {"schema": {"type": "object"}}},
        },
    },
)
async def metrics_endpoint() -> Response:
    if not Settings.from_env().metrics_enabled:
        return JSONResponse(
            status_code=404,
            content={"code": "metrics_disabled", "message": "Métricas desativadas."},
        )
    return Response(
        render_metrics(await repo.ping(), app.version),
        media_type=METRICS_CONTENT_TYPE,
    )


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
# Outermost: correlation ids, response headers and the access line.
app.add_middleware(RequestLoggingMiddleware)
# Outside the logging layer: starts the server span the logging layer reads.
app.add_middleware(tracing.TracingMiddleware)
# Outermost of all: it counts what every layer below answered, 500s included.
app.add_middleware(MetricsMiddleware)
app.include_router(router)
