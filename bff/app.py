"""Paperless BFF: compose authorized metadata, search and asynchronous ingest."""

import asyncio
import hashlib
import json
import logging
import os
import re
import sqlite3
import ssl
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Annotated
from uuid import UUID, uuid4

import httpx
from fastapi import FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import FileResponse, JSONResponse, Response
from prometheus_client import CONTENT_TYPE_LATEST, generate_latest
from pydantic import (
    BaseModel,
    Field,
    PositiveInt,
    StrictInt,
    StrictStr,
    ValidationError,
)
from starlette.datastructures import UploadFile
from starlette.exceptions import HTTPException

from bff.receipts import Receipts
from bff.security import READ, SEARCH, WRITE, Access, ApiError
from bff.upstreams import TRACE, Telemetry, Upstreams, log

REQUEST_ID = re.compile(r"[A-Za-z0-9._-]{1,64}")
IDEMPOTENCY_KEY = re.compile(r"[A-Za-z0-9._-]{16,128}")
FILE_LIMIT = 25 * 1024 * 1024
MEDIA = {
    "application/pdf": (b"%PDF-",),
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/tiff": (b"II*\x00", b"MM\x00*"),
}
CONTRACT = Path(__file__).with_name("openapi.yaml")


class Document(BaseModel):
    id: Annotated[StrictInt, Field(gt=0)]
    title: StrictStr


class Detail(Document):
    content: StrictStr | None


class Documents(BaseModel):
    results: list[Document]


class Hit(BaseModel):
    document_id: StrictStr


class Hits(BaseModel):
    results: list[Hit]


def payload(request, upstreams, service, operation, parser, response):
    try:
        return parser(response.json())
    except (ValueError, TypeError, ValidationError):
        raise upstreams.invalid_payload(request, service, operation) from None


def check_paperless(response, *, hide_missing=False):
    status = response.status_code
    if status == 404 or (hide_missing and status == 403):
        raise ApiError(404, "document_not_found")
    if status == 403:
        raise ApiError(403, "paperless_permission_denied")
    if status != 200:
        raise ApiError(503 if status == 503 else 502, "paperless_unavailable")


def create_app(*, config=None, receipt_path=None, transport=None):
    metrics = Telemetry()
    upstreams = Upstreams(
        os.getenv("BFF_PAPERLESS_URL", "http://webserver:8000"),
        os.getenv("BFF_SEARCH_URL", "http://search-service:8002"),
        os.getenv("BFF_OCR_URL", "http://ocr-service:8001"),
        os.getenv("BFF_SEARCH_TOKEN", ""),
        metrics,
    )

    @asynccontextmanager
    async def lifespan(app):
        app.state.access = (
            Access(config)
            if config is not None
            else Access.from_file(
                os.getenv("BFF_IDENTITY_FILE", "/config/identity.json"),
            )
        )
        if not upstreams.search_token:
            raise RuntimeError(
                "BFF_SEARCH_TOKEN must contain only the Search read credential"
            )
        path = receipt_path or os.getenv("BFF_RECEIPTS_DB", "/data/receipts.sqlite3")
        app.state.receipts = Receipts(path)
        tls = ssl.create_default_context(cafile=os.getenv("BFF_UPSTREAM_CA") or None)
        if cert := os.getenv("BFF_UPSTREAM_CERT"):
            tls.load_cert_chain(cert, os.environ["BFF_UPSTREAM_KEY"])
        async with httpx.AsyncClient(
            transport=transport, verify=tls, trust_env=False
        ) as client:
            app.state.client = client
            yield

    app = FastAPI(
        title="Paperless BFF",
        lifespan=lifespan,
        openapi_url=None,
        docs_url=None,
        redoc_url=None,
    )

    @app.middleware("http")
    async def correlate(request, call_next):
        supplied = request.headers.get("X-Request-ID", "")
        request.state.request_id = (
            supplied if REQUEST_ID.fullmatch(supplied) else uuid4().hex
        )
        trace = TRACE.fullmatch(request.headers.get("traceparent", ""))
        request.state.trace_id = (
            trace[1]
            if trace and int(trace[1], 16) and int(trace[2], 16)
            else uuid4().hex
        )
        response = await call_next(request)
        response.headers["X-Request-ID"] = request.state.request_id
        response.headers["Cache-Control"] = "no-store"
        return response

    @app.exception_handler(ApiError)
    async def api_error(request, exc):
        headers = {"WWW-Authenticate": exc.challenge} if exc.challenge else None
        return JSONResponse(
            {
                "code": exc.code,
                "message": exc.code.replace("_", " "),
                "request_id": request.state.request_id,
            },
            status_code=exc.status,
            headers=headers,
        )

    @app.exception_handler(RequestValidationError)
    async def invalid_parameters(request, _exc):
        return await api_error(request, ApiError(400, "invalid_parameters"))

    @app.exception_handler(sqlite3.Error)
    async def receipts_unavailable(request, _exc):
        return await api_error(request, ApiError(503, "receipt_store_unavailable"))

    def identity(request, scope):
        return request.app.state.access.authenticate(
            request.headers.get("Authorization", ""), scope
        )

    @app.get("/openapi.yaml")
    async def openapi():
        return FileResponse(CONTRACT, media_type="application/yaml")

    @app.get("/healthz")
    async def live():
        return {"status": "ok"}

    @app.get("/readyz")
    async def ready(request: Request):
        async def probe(service, path, token=None):
            try:
                response = await upstreams.call(
                    request, service, "readiness", path, budget=0.5, token=token
                )
            except ApiError:
                return False
            return response.status_code == 200

        # This endpoint checks the authenticated API, not just Django's listening port.
        token = next(iter(request.app.state.access.tokens.values()))
        paperless, search, ocr, receipts = await asyncio.gather(
            probe("paperless", "/api/documents/?page_size=1", token),
            probe("search", "/health"),
            probe("ocr", "/api/v1/ocr/health"),
            asyncio.to_thread(request.app.state.receipts.ready),
        )
        if not paperless or not receipts:
            raise ApiError(503, "not_ready")
        return {"status": "ready", "degraded": not (search and ocr)}

    @app.get("/metrics")
    async def prometheus():
        return Response(
            generate_latest(metrics.registry), media_type=CONTENT_TYPE_LATEST
        )

    async def legacy(request, token, query, limit, reason):
        metrics.fallbacks.labels(reason).inc()
        log(
            "search_fallback",
            request_id=request.state.request_id,
            trace_id=request.state.trace_id,
            reason=reason,
        )
        response = await upstreams.call(
            request,
            "paperless",
            "legacy_search",
            "/api/documents/",
            budget=0.5,
            token=token,
            params={"text": query, "page_size": limit},
            headers={"X-Paperless-Search-Mode": "legacy"},
        )
        check_paperless(response)
        page = payload(
            request,
            upstreams,
            "paperless",
            "legacy_search",
            Documents.model_validate,
            response,
        )
        return {"items": page.results[:limit], "source": "legacy", "degraded": True}

    async def modern_search(request, token, q, limit):
        try:
            response = await upstreams.call(
                request,
                "search",
                "query",
                "/api/v1/search/query",
                budget=0.25,
                attempts=2,
                token=upstreams.search_token,
                params={"q": q, "limit": 100},
            )
        except ApiError as exc:
            return await legacy(request, token, q, limit, exc.code)
        if response.status_code in {429, 500, 502, 503, 504}:
            return await legacy(request, token, q, limit, "search_unavailable")
        if response.status_code in {400, 414, 422}:
            raise ApiError(400, "invalid_query")
        if response.status_code != 200:
            raise ApiError(502, "search_request_rejected")
        try:
            hits = payload(
                request, upstreams, "search", "query", Hits.model_validate, response
            )
        except ApiError:
            return await legacy(request, token, q, limit, "invalid_payload")
        ids = list(
            dict.fromkeys(
                int(hit.document_id)
                for hit in hits.results[:100]
                if re.fullmatch(r"[1-9][0-9]{0,17}", hit.document_id)
            )
        )
        if ids:
            hydrated = await upstreams.call(
                request,
                "paperless",
                "hydrate",
                "/api/documents/",
                budget=0.5,
                token=token,
                params={"id__in": ",".join(map(str, ids)), "page_size": len(ids)},
            )
            check_paperless(hydrated)
            page = payload(
                request,
                upstreams,
                "paperless",
                "hydrate",
                Documents.model_validate,
                hydrated,
            )
            visible = {item.id: item for item in page.results}
        else:
            # An empty result still requires a valid Paperless identity.
            authorized = await upstreams.call(
                request,
                "paperless",
                "hydrate",
                "/api/documents/",
                budget=0.5,
                token=token,
                params={"page_size": 1},
            )
            check_paperless(authorized)
            visible = {}
        return {
            "items": [visible[id_] for id_ in ids if id_ in visible][:limit],
            "source": "search",
            "degraded": False,
        }

    @app.get("/bff/search")
    async def search(request: Request, q: str, limit: int = 20):
        principal = identity(request, SEARCH)
        q = q.strip()
        if (
            not q
            or len(q) > 512
            or len(set(q.casefold().split())) > 32
            or not 1 <= limit <= 50
        ):
            raise ApiError(400, "invalid_query")
        try:
            async with asyncio.timeout(1.2):
                return await modern_search(request, principal.paperless_token, q, limit)
        except TimeoutError:
            raise ApiError(504, "deadline_exceeded") from None

    @app.get("/bff/documents/{id}")
    async def detail(request: Request, id: PositiveInt):
        principal = identity(request, READ)
        try:
            async with asyncio.timeout(0.8):
                response = await upstreams.call(
                    request,
                    "paperless",
                    "detail",
                    f"/api/documents/{id}/",
                    budget=0.35,
                    attempts=2,
                    token=principal.paperless_token,
                )
                check_paperless(response, hide_missing=True)
                document = payload(
                    request,
                    upstreams,
                    "paperless",
                    "detail",
                    Detail.model_validate,
                    response,
                )
                if document.id != id:
                    raise upstreams.invalid_payload(request, "paperless", "detail")
                return {
                    "id": id,
                    "title": document.title,
                    "text_available": bool(document.content),
                }
        except TimeoutError:
            raise ApiError(504, "deadline_exceeded") from None

    @app.post("/bff/upload", status_code=202)
    async def upload(request: Request):
        principal = identity(request, WRITE)
        key = request.headers.get("Idempotency-Key", "")
        if not IDEMPOTENCY_KEY.fullmatch(key):
            raise ApiError(400, "invalid_idempotency_key")
        data, filename, media, title = await read_upload(request)
        digest = hashlib.sha256(
            json.dumps([filename, media, title]).encode() + b"\x00" + data
        ).hexdigest()
        store = request.app.state.receipts
        task_id = await asyncio.to_thread(store.claim, principal.subject, key, digest)
        if task_id is None:
            try:
                response = await upstreams.call(
                    request,
                    "paperless",
                    "upload",
                    "/api/documents/post_document/",
                    budget=10,
                    method="POST",
                    token=principal.paperless_token,
                    files={"document": (filename, data, media)},
                    data={"title": title} if title else None,
                )
            except ApiError:
                raise ApiError(503, "upload_acceptance_unknown") from None
            if response.status_code in {400, 401, 403, 413, 415}:
                await asyncio.to_thread(store.reject, principal.subject, key)
                status = response.status_code if response.status_code != 401 else 502
                raise ApiError(status, "upload_rejected")
            if response.status_code != 200:
                raise ApiError(503, "upload_acceptance_unknown")
            try:
                task_id = str(UUID(response.json()))
            except (ValueError, TypeError, AttributeError):
                raise ApiError(503, "upload_acceptance_unknown") from None
            await asyncio.to_thread(store.complete, principal.subject, key, task_id)
            log(
                "upload_accepted",
                request_id=request.state.request_id,
                trace_id=request.state.trace_id,
                task_id=task_id,
            )
        return {"task_id": task_id, "status": "queued"}

    return app


async def read_upload(request):
    content_length = request.headers.get("content-length", "")
    if not re.fullmatch(r"[0-9]{1,12}", content_length):
        raise ApiError(411, "content_length_required")
    if int(content_length) > FILE_LIMIT + 64 * 1024:
        raise ApiError(413, "file_too_large")
    if (
        request.headers.get("content-type", "").split(";", 1)[0].lower()
        != "multipart/form-data"
    ):
        raise ApiError(415, "multipart_required")
    try:
        async with request.form(max_files=1, max_fields=1, max_part_size=512) as form:
            file = form.get("document")
            title = form.get("title", "")
            if (
                not isinstance(file, UploadFile)
                or not file.filename
                or set(form) - {"document", "title"}
                or not isinstance(title, str)
                or len(title) > 128
                or len(file.filename) > 255
            ):
                raise ApiError(400, "invalid_document")
            media = file.content_type
            data = await file.read(FILE_LIMIT + 1)
            filename = file.filename
    except HTTPException:
        raise ApiError(400, "invalid_multipart") from None
    if len(data) > FILE_LIMIT:
        raise ApiError(413, "file_too_large")
    if media not in MEDIA or not data.startswith(MEDIA[media]):
        raise ApiError(415, "invalid_document_type")
    return data, filename, media, title


logging.getLogger("httpx").setLevel(logging.WARNING)
logging.getLogger("bff").setLevel(logging.INFO)
app = create_app()
