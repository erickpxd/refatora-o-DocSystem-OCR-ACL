"""Aplicação FastAPI para o Search Service (Fase 2)."""

from __future__ import annotations

from fastapi import FastAPI
from fastapi.responses import JSONResponse
from search_service.interfaces.routes import router
from search_service.interfaces.routes import repo

app = FastAPI(
    title="Search Service",
    version="1.1.0",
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


app.include_router(router)
