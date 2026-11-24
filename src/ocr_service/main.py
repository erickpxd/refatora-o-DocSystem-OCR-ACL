"""Aplicação FastAPI para o microsserviço de OCR real."""

from __future__ import annotations

import asyncio
import functools
import hashlib
import json
import time
import weakref
from typing import Annotated

from fastapi import FastAPI
from fastapi import File
from fastapi import Form
from fastapi import Header
from fastapi import Security
from fastapi import UploadFile
from fastapi.responses import JSONResponse
from fastapi.responses import Response
from fastapi.security import HTTPAuthorizationCredentials
from fastapi.security import HTTPBearer
from pydantic import ValidationError
from starlette.concurrency import run_in_threadpool

from ocr_service import metrics
from ocr_service.access import AccessLogMiddleware
from ocr_service.auth import AuthMiddleware
from ocr_service.config import Settings
from ocr_service.config import available_cpus
from ocr_service.engine import DocumentRejectedError
from ocr_service.engine import OcrEngine
from ocr_service.limits import BodyLimitMiddleware
from ocr_service.logging import setup_logging
from ocr_service.openapi import build_openapi
from ocr_service.ratelimit import IPRateLimitMiddleware
from ocr_service.ratelimit import RateLimitConfig
from ocr_service.ratelimit import TokenRateLimitMiddleware
from ocr_service.schemas import CONTRACT_VERSION
from ocr_service.schemas import ErrorEnvelope
from ocr_service.schemas import HealthResponse
from ocr_service.schemas import OcrOptions
from ocr_service.schemas import OcrResult
from ocr_service.tracing import TracingMiddleware
from ocr_service.tracing import setup_tracing

SUPPORTED_MIME_TYPES = {
    "application/pdf",
    "image/png",
    "image/jpeg",
    "image/tiff",
}

settings = Settings.from_env()
logger = setup_logging(settings.log_level)
if setup_tracing():
    logger.info("tracing: exporting spans over OTLP")
else:
    logger.info("tracing: off (no OTEL_EXPORTER_OTLP_ENDPOINT)")
if settings.rate_limit_enabled:
    logger.info(
        "rate limit: %d/%ds per token, %d/%ds per IP (per worker process)",
        settings.rate_limit_token_requests,
        settings.rate_limit_window_seconds,
        settings.rate_limit_ip_requests,
        settings.rate_limit_window_seconds,
    )
else:
    logger.warning("rate limit: disabled (OCR_RATE_LIMIT_ENABLED=false)")
logger.info(
    "ocr pages: %d at a time per document (OCR_PAGE_PARALLELISM), %d CPU(s) available",
    settings.page_parallelism,
    available_cpus(),
)
quality = settings.quality
logger.info(
    "ocr quality: pdf_render_dpi=%d target_dpi=%s grayscale=%s denoise=%s binarize=%s "
    "deskew=%s text_layout=%s psm=%s",
    quality.render_dpi,
    quality.target_dpi or "off",
    quality.grayscale,
    quality.denoise,
    quality.binarize,
    quality.deskew,
    quality.preserve_layout,
    quality.psm if quality.psm is not None else "default",
)
if settings.api_tokens:
    logger.info("auth: %d service token(s) accepted", len(settings.api_tokens))
else:
    logger.error("auth: OCR_SERVICE_TOKEN is not set; every protected request will get 503")
engine = OcrEngine(
    timeout_seconds=settings.tesseract_timeout_seconds,
    max_pages=settings.max_pages,
    quality=settings.quality,
    page_parallelism=settings.page_parallelism,
)

PROCESS_RESPONSES: dict[int | str, dict[str, object]] = {
    status: {"model": ErrorEnvelope} for status in (400, 401, 413, 415, 422, 500, 503)
}

app = FastAPI(
    title="OCR Modernization Service",
    version="1.1.0",
    description=(
        "Microsserviço de OCR real com Tesseract (por/eng), Poppler e contratos compatíveis."
    ),
    # One documentation UI, and it is the open one (/docs). ReDoc was served but not listed
    # among the open paths, so it answered 401 next to an open /docs; and the OAuth redirect
    # of Swagger UI is pointless without OAuth. Both are off: 404 instead of a confusing 401.
    redoc_url=None,
    swagger_ui_oauth2_redirect_url=None,
)

# Added first = inner. Request path: metrics -> access log / request id -> tracing
# (the server span, after the id is resolved) -> per-IP limit (counts anonymous floods
# and token guessing) -> authentication -> per-token limit -> body cap -> route.
rate_limit = RateLimitConfig.from_settings(settings)
app.add_middleware(BodyLimitMiddleware, max_upload_bytes=settings.max_upload_bytes)
app.add_middleware(TokenRateLimitMiddleware, config=rate_limit)
app.add_middleware(AuthMiddleware, settings=settings)
app.add_middleware(IPRateLimitMiddleware, config=rate_limit)
app.add_middleware(TracingMiddleware)
# Outermost: resolves the request id for every layer below and logs every request,
# including the ones refused before they reach a route.
app.add_middleware(AccessLogMiddleware)
app.add_middleware(metrics.MetricsMiddleware)
bearer_scheme = HTTPBearer(auto_error=False, scheme_name="bearerAuth")


def _media_type(value: str | None) -> str:
    """Media type without parameters, lowercased (``Image/PNG; x=y`` -> ``image/png``)."""
    return (value or "").split(";", 1)[0].strip().lower()


def _problem_response(
    status_code: int,
    request_id: str,
    code: str,
    message: str,
    *,
    retryable: bool = False,
    document_type: str | None = None,
    latency_ms: int = 0,
) -> JSONResponse:
    logger.error(
        f"ocr.request.failed: {code} - {message}",
        extra={
            "trace_id": request_id,
            "document_type": document_type,
            "latency_ms": latency_ms,
            "http_status": status_code,
            "error_code": code,
        },
    )
    return JSONResponse(
        status_code=status_code,
        media_type="application/problem+json",
        content={
            "schema_version": CONTRACT_VERSION,
            "request_id": request_id,
            "error": {
                "code": code,
                "message": message,
                "retryable": retryable,
            },
        },
    )


_slot_tables: weakref.WeakKeyDictionary[asyncio.AbstractEventLoop, asyncio.Semaphore] = (
    weakref.WeakKeyDictionary()
)


def _ocr_slots() -> asyncio.Semaphore:
    """Documents this worker process may recognise at the same time (OCR_WORKER_CONCURRENCY).

    One per process by default: CPU is the scarce resource, the workers are the concurrency,
    and a request that waits here waits in memory, not in the engine. One semaphore per event
    loop (a worker has one; the test client creates several).
    """
    loop = asyncio.get_running_loop()
    if loop not in _slot_tables:
        _slot_tables[loop] = asyncio.Semaphore(settings.worker_concurrency)
    return _slot_tables[loop]


@app.get("/health", response_model=HealthResponse, operation_id="health")
@app.get(
    "/api/v1/ocr/health",
    response_model=HealthResponse,
    operation_id="ocrHealth",
)
def health_check() -> dict[str, object]:
    tess_health = engine.check_health()
    status = "ok" if tess_health.get("available") else "degraded"
    return {
        "status": status,
        "service": "ocr-service",
        "contract_version": CONTRACT_VERSION,
        "engine": tess_health,
    }


@app.get("/metrics", include_in_schema=False)
def prometheus_metrics() -> Response:
    """Prometheus text exposition. Not part of the OCR contract, hence not in the spec."""
    metrics.set_engine_available(bool(engine.check_health().get("available")))
    return Response(metrics.render(), media_type=metrics.CONTENT_TYPE_LATEST)


@app.post(
    "/v1/ocr",
    response_model=OcrResult,
    operation_id="processDocument",
    responses=PROCESS_RESPONSES,
)
@app.post(
    "/api/v1/ocr/process",
    response_model=OcrResult,
    operation_id="processDocumentApiV1",
    responses=PROCESS_RESPONSES,
)
async def process_document(
    file: UploadFile = File(...),
    options: str = Form(...),
    x_contract_version: Annotated[str | None, Header()] = None,
    x_request_id: Annotated[str | None, Header()] = None,
    _credentials: Annotated[HTTPAuthorizationCredentials | None, Security(bearer_scheme)] = None,
) -> JSONResponse:
    started = time.perf_counter()
    request_id = x_request_id or "unknown"

    if x_contract_version != CONTRACT_VERSION:
        latency = max(0, round((time.perf_counter() - started) * 1000))
        return _problem_response(
            400,
            request_id,
            "unsupported_contract_version",
            f"Versão de contrato '{x_contract_version}' não suportada. "
            f"Esperado '{CONTRACT_VERSION}'.",
            latency_ms=latency,
        )

    try:
        raw_options = json.loads(options)
        parsed_options = OcrOptions.model_validate(raw_options)
    except (json.JSONDecodeError, ValidationError) as exc:
        latency = max(0, round((time.perf_counter() - started) * 1000))
        return _problem_response(
            422,
            request_id,
            "invalid_options",
            f"Payload de opções inválido: {exc}",
            latency_ms=latency,
        )

    if parsed_options.request_id != request_id:
        latency = max(0, round((time.perf_counter() - started) * 1000))
        return _problem_response(
            400,
            request_id,
            "request_id_mismatch",
            "request_id divergente entre cabeçalho X-Request-ID e corpo da requisição.",
            latency_ms=latency,
        )

    mime_type = parsed_options.mime_type
    declared_type = _media_type(file.content_type)
    if declared_type != _media_type(mime_type):
        latency = max(0, round((time.perf_counter() - started) * 1000))
        return _problem_response(
            400,
            request_id,
            "mime_type_mismatch",
            f"Content-Type da parte 'file' ('{declared_type or 'ausente'}') diverge de "
            f"options.mime_type ('{mime_type}').",
            document_type=mime_type,
            latency_ms=latency,
        )
    if mime_type not in SUPPORTED_MIME_TYPES:
        latency = max(0, round((time.perf_counter() - started) * 1000))
        return _problem_response(
            415,
            request_id,
            "unsupported_mime_type",
            f"Tipo MIME '{mime_type}' não suportado pelo serviço OCR.",
            document_type=mime_type,
            latency_ms=latency,
        )

    max_bytes = settings.max_upload_bytes
    content = await file.read(max_bytes + 1)
    if len(content) > max_bytes:
        latency = max(0, round((time.perf_counter() - started) * 1000))
        return _problem_response(
            413,
            request_id,
            "payload_too_large",
            f"Documento excedeu o limite máximo de {max_bytes} bytes.",
            document_type=mime_type,
            latency_ms=latency,
        )

    if not content:
        latency = max(0, round((time.perf_counter() - started) * 1000))
        return _problem_response(
            400,
            request_id,
            "empty_document",
            "O arquivo enviado está vazio.",
            document_type=mime_type,
            latency_ms=latency,
        )

    input_sha256 = hashlib.sha256(content).hexdigest()

    engine_started = time.perf_counter()
    try:
        async with _ocr_slots():
            # The engine is CPU work and blocking: in a thread, so this worker's event loop
            # keeps answering health checks, metrics and refusals while it recognises text.
            engine_started = time.perf_counter()  # the OCR time excludes the wait for a slot
            proc_result = await run_in_threadpool(
                functools.partial(
                    engine.process,
                    content=content,
                    mime_type=mime_type,
                    language=parsed_options.language,
                    produce_archive=parsed_options.produce_archive,
                )
            )
    except DocumentRejectedError as exc:
        metrics.observe_engine(mime_type, "failed", time.perf_counter() - engine_started)
        metrics.record_engine_error(exc.code)
        latency = max(0, round((time.perf_counter() - started) * 1000))
        return _problem_response(
            422,
            request_id,
            exc.code,
            str(exc),
            retryable=False,
            document_type=mime_type,
            latency_ms=latency,
        )
    except Exception as exc:
        metrics.observe_engine(mime_type, "failed", time.perf_counter() - engine_started)
        metrics.record_engine_error("engine_error")
        latency = max(0, round((time.perf_counter() - started) * 1000))
        return _problem_response(
            500,
            request_id,
            "engine_error",
            f"Falha interna durante a execução do OCR: {exc}",
            retryable=True,
            document_type=mime_type,
            latency_ms=latency,
        )

    metrics.observe_engine(mime_type, "succeeded", time.perf_counter() - engine_started)
    metrics.record_processed(
        mime_type, proc_result.page_count, proc_result.metadata.mean_confidence
    )
    latency = max(0, round((time.perf_counter() - started) * 1000))
    proc_result.metadata.processing_ms = latency

    result = OcrResult(
        schema_version=CONTRACT_VERSION,
        request_id=request_id,
        status="succeeded",
        text=proc_result.text,
        page_count=proc_result.page_count,
        input_sha256=input_sha256,
        archive=proc_result.archive,
        warnings=proc_result.warnings,
        metadata=proc_result.metadata,
    )

    logger.info(
        "ocr.request.succeeded",
        extra={
            "trace_id": request_id,
            "document_type": mime_type,
            "latency_ms": latency,
            "http_status": 200,
            "error_code": None,
            "page_count": proc_result.page_count,
            "mean_confidence": proc_result.metadata.mean_confidence,
            "engine": proc_result.metadata.engine,
        },
    )

    return JSONResponse(status_code=200, content=result.model_dump())


app.openapi = lambda: build_openapi(app)  # type: ignore[method-assign]
