"""Aplicação FastAPI para o Search Service (Fase 2)."""

from __future__ import annotations

from fastapi import FastAPI
from search_service.interfaces.routes import router

app = FastAPI(
    title="Search Service",
    version="1.0.0",
    description="Microsserviço de Busca desacoplado do Paperless-ngx (Fase 2).",
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "service": "search-service"}


app.include_router(router)
