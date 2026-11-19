"""Aplicação FastAPI para o Search Service (Fase 2)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from pydantic import BaseModel

from search_service.config import Settings
from search_service.interfaces.limits import BodySizeLimitMiddleware
from search_service.interfaces.routes import repo
from search_service.interfaces.routes import router

app = FastAPI(
    title="Search Service",
    version="1.7.0",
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


# Fail fast on invalid limit settings instead of on the first bulk request.
Settings.from_env()

app.add_middleware(
    BodySizeLimitMiddleware,
    path="/api/v1/search/index/bulk",
    max_bytes=lambda: Settings.from_env().bulk_max_bytes,
)
app.include_router(router)
