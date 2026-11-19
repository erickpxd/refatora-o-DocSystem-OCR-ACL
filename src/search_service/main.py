"""Aplicação FastAPI para o Search Service (Fase 2)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse

from search_service.config import Settings
from search_service.interfaces.limits import BodySizeLimitMiddleware
from search_service.interfaces.routes import repo
from search_service.interfaces.routes import router

app = FastAPI(
    title="Search Service",
    version="1.5.0",
    description="Microsserviço de Busca desacoplado do Paperless-ngx (Fase 2).",
)


@app.get("/health", response_model=None)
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
