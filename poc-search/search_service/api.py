"""Search Service — API REST (implementa o contrato openapi/search-api.yaml)."""
import json
import logging
from datetime import date
from pathlib import Path
from typing import List, Literal, Optional

import yaml
from fastapi import Body, FastAPI, Header, HTTPException, Query
from fastapi.responses import JSONResponse

from . import config
from .backends.base import SearchQuery
from .service import Indexer, SearchService, make_backend, reconcile

logging.basicConfig(level=logging.INFO)

app = FastAPI(title="Paperless Search Service (PoC)", version="0.1.0")
_backend = make_backend()
_backend.setup()
service = SearchService(_backend)
indexer = Indexer(_backend)

SPEC = Path(__file__).resolve().parent.parent / "openapi" / "search-api.yaml"


@app.get("/openapi-contract.json", include_in_schema=False)
def contract():
    """Expõe o contrato API-first (fonte da verdade) — o Swagger UI em /docs usa o gerado."""
    return JSONResponse(yaml.safe_load(SPEC.read_text(encoding="utf-8")))


@app.get("/health")
def health():
    return {"status": "ok", "backend": _backend.name, "embedder": service.embedder.name}


@app.get("/api/v1/search")
def search(
    q: str = Query("", max_length=512),
    mode: Literal["fulltext", "semantic", "hybrid"] = "hybrid",
    tags: List[str] = Query(default=[]),
    correspondent: Optional[str] = None,
    document_type: Optional[str] = None,
    created_from: Optional[date] = None,
    created_to: Optional[date] = None,
    page: int = Query(1, ge=1),
    page_size: int = Query(10, ge=1, le=100),
    x_user_id: Optional[int] = Header(None),
):
    if created_from and created_to and created_from > created_to:
        raise HTTPException(400, "created_from deve ser <= created_to")
    sq = SearchQuery(q=q.strip(), mode=mode, tags=tags, correspondent=correspondent,
                     document_type=document_type,
                     created_from=created_from.isoformat() if created_from else None,
                     created_to=created_to.isoformat() if created_to else None,
                     user_id=x_user_id, page=page, page_size=page_size)
    return service.search(sq)


@app.get("/api/v1/suggest")
def suggest(q: str = Query(..., min_length=1, max_length=100), limit: int = Query(5, ge=1, le=20),
            x_user_id: Optional[int] = Header(None)):
    return service.suggest(q, x_user_id, limit)


@app.post("/internal/v1/events", status_code=202)
def ingest_events(events: List[dict] = Body(...)):
    """Endpoint interno (rede privada do compose) — simula o consumidor do broker."""
    for ev in events:
        if ev.get("type") not in ("document.created", "document.updated", "document.deleted"):
            raise HTTPException(400, f"tipo de evento inválido: {ev.get('type')}")
    return indexer.handle(events)


@app.post("/internal/v1/reconcile")
def run_reconcile():
    docs = json.loads(Path(config.DATASET_PATH).read_text(encoding="utf-8"))
    return reconcile(docs, _backend, indexer)
