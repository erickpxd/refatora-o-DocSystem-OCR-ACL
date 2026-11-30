"""Parser externo que funciona como Anti-Corruption Layer do OCR.

Fluxo (Strangler Fig, Fase 1)::

    ConsumerPlugin -> ParserRegistry -> AclDocumentParser
                                          |-- OcrAclClient --HTTP--> ocr-service
                                          |                        | ou ocr-mock
                                          '-- (falha) --> RasterisedDocumentParser
                                                           (Tesseract legado)

Garantias:

* ``OCR_ACL_ENABLED=false``: ``score()`` devolve ``None`` e o registry escolhe o
  parser legado; nenhuma chamada HTTP é feita (rollback instantâneo).
* ``OCR_ACL_FALLBACK_ENABLED=true`` (padrão): qualquer falha da integração
  remota (indisponibilidade após as retentativas, timeout, token recusado,
  resposta fora do contrato, configuração inválida) gera um log JSON de erro e
  o documento é processado pelo Tesseract do monólito, dentro do mesmo
  parser. O upload nunca falha por causa do serviço novo.
"""

from __future__ import annotations

import base64
import binascii
import datetime
import hashlib
import logging
import os
import shutil
import tempfile
import time
import uuid
from collections.abc import Callable
from pathlib import Path
from types import TracebackType
from typing import Any, Final, Protocol, Self

import httpx

from paperless_ocr_acl import tracing
from paperless_ocr_acl.client import AclClientError, OcrAclClient
from paperless_ocr_acl.config import (
    AclConfigurationError,
    AclSettings,
    read_fallback_flag,
)
from paperless_ocr_acl.contracts import OcrOptions, OcrResult
from paperless_ocr_acl.observability import log_event

logger = logging.getLogger("paperless.parsing.ocr_acl")

SUPPORTED_MIME_TYPES = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/tiff": ".tiff",
}

OCR_SOURCE_REMOTE: Final = "ocr-service"
OCR_SOURCE_LEGACY: Final = "legacy-tesseract"
METADATA_NAMESPACE: Final = "urn:paperless-ocr-acl:poc"


class LegacyParser(Protocol):
    """Subconjunto do ``ParserProtocol`` usado durante o fallback."""

    def __enter__(self) -> Any: ...

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> Any: ...

    def configure(self, context: Any) -> None: ...

    def parse(
        self,
        document_path: Path,
        mime_type: str,
        *,
        produce_archive: bool = True,
    ) -> None: ...

    def get_text(self) -> str: ...

    def get_date(self) -> datetime.datetime | None: ...

    def get_archive_path(self) -> Path | None: ...

    def get_thumbnail(self, document_path: Path, mime_type: str) -> Path: ...

    def get_page_count(self, document_path: Path, mime_type: str) -> int | None: ...

    def extract_metadata(
        self,
        document_path: Path,
        mime_type: str,
    ) -> list[Any]: ...


LegacyParserFactory = Callable[[object | None], LegacyParser]


def default_legacy_parser_factory(logging_group: object | None) -> LegacyParser:
    """Instancia o parser Tesseract nativo do Paperless-ngx 3.2.1."""
    from paperless.parsers.tesseract import RasterisedDocumentParser

    return RasterisedDocumentParser(logging_group)


class AclDocumentParser:
    name = "Paperless OCR ACL"
    version = "0.2.0"
    author = "Jala University Capstone Team"
    url = "https://gitlab.com/jala-university1/cohort-3/PT.CSSD-365.GA.T2.26.M2/SC/winx/capstone-paperless-ngx"
    uses_remote_service = True

    @classmethod
    def supported_mime_types(cls) -> dict[str, str]:
        return SUPPORTED_MIME_TYPES.copy()

    @classmethod
    def score(
        cls,
        mime_type: str,
        filename: str,
        path: Path | None = None,
    ) -> int | None:
        settings = AclSettings.from_env(require_credentials=False)
        if not settings.enabled or mime_type not in SUPPORTED_MIME_TYPES:
            return None
        return 30

    @property
    def can_produce_archive(self) -> bool:
        return True

    @property
    def requires_pdf_rendition(self) -> bool:
        return False

    def __init__(
        self,
        logging_group: object | None = None,
        *,
        transport: httpx.BaseTransport | None = None,
        legacy_parser_factory: LegacyParserFactory | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ) -> None:
        self._logging_group = logging_group
        self._transport = transport
        self._legacy_parser_factory = (
            legacy_parser_factory or default_legacy_parser_factory
        )
        self._sleep = sleep
        self._tempdir = Path(
            tempfile.mkdtemp(prefix="paperless-ocr-acl-", dir=_scratch_dir()),
        )
        self._text = ""
        self._archive_path: Path | None = None
        self._page_count: int | None = None
        self._warnings: list[str] = []
        self._context: object | None = None
        self._delegate: LegacyParser | None = None
        self._ocr_source: str | None = None
        self._trace_id: str | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        if self._delegate is not None:
            self._delegate.__exit__(exc_type, exc_val, exc_tb)
        shutil.rmtree(self._tempdir, ignore_errors=True)

    def configure(self, context: object) -> None:
        self._context = context

    # ------------------------------------------------------------------
    # Parsing
    # ------------------------------------------------------------------

    def parse(
        self,
        document_path: Path,
        mime_type: str,
        *,
        produce_archive: bool = True,
    ) -> None:
        """Processa via serviço remoto; em falha, usa o Tesseract legado."""
        try:
            self._parse(document_path, mime_type, produce_archive=produce_archive)
        finally:
            # O worker Celery do Paperless roda 1 tarefa por processo-filho e o
            # filho sai sem executar `atexit`: sem este flush, os spans que o
            # exportador em lote ainda guarda seriam perdidos. No-op sem tracing.
            tracing.flush(timeout_millis=2000)

    def _parse(
        self,
        document_path: Path,
        mime_type: str,
        *,
        produce_archive: bool = True,
    ) -> None:
        path = Path(document_path)
        if mime_type not in SUPPORTED_MIME_TYPES:
            raise _parse_error(f"MIME type não suportado pela ACL: {mime_type}")

        trace_id = str(uuid.uuid4())
        self._trace_id = trace_id
        started = time.perf_counter()
        input_sha256 = _sha256(path)

        with tracing.span(
            "ocr.acl.process",
            trace_id=trace_id,
            attributes={"ocr.document_type": mime_type},
        ) as process_span:
            try:
                settings = AclSettings.from_env()
                if not settings.enabled:
                    raise AclConfigurationError("Parser ACL está desativado.")
                result = self._call_remote(path, mime_type, produce_archive, settings)
                self._materialize(result, produce_archive, settings)
            except (AclClientError, AclConfigurationError, ValueError) as exc:
                process_span.set_attribute("ocr.fallback", True)
                process_span.set_error(_error_code(exc))
                self._handle_remote_failure(
                    exc,
                    path=path,
                    mime_type=mime_type,
                    produce_archive=produce_archive,
                    started=started,
                    input_sha256=input_sha256,
                )
                process_span.set_attribute("ocr.source", self._ocr_source or "none")
                return

            self._ocr_source = OCR_SOURCE_REMOTE
            process_span.set_attribute("ocr.source", OCR_SOURCE_REMOTE)
            metadata = result.metadata
            log_event(
                logging.INFO,
                "acl.ocr.succeeded",
                trace_id=trace_id,
                document_type=mime_type,
                latency_ms=_elapsed_ms(started),
                http_status=200,
                error_code=None,
                ocr_source=OCR_SOURCE_REMOTE,
                input_sha256=input_sha256,
                page_count=result.page_count,
                mean_confidence=metadata.mean_confidence if metadata else None,
                engine=metadata.engine if metadata else None,
                warnings=result.warnings,
            )

    def _call_remote(
        self,
        path: Path,
        mime_type: str,
        produce_archive: bool,
        settings: AclSettings,
    ) -> OcrResult:
        options = OcrOptions(
            request_id=self._trace_id or str(uuid.uuid4()),
            filename=path.name,
            mime_type=mime_type,
            language=os.getenv("PAPERLESS_OCR_LANGUAGE", "eng"),
            produce_archive=produce_archive,
        )
        client = OcrAclClient(settings, transport=self._transport, sleep=self._sleep)
        try:
            return client.process(path, options)
        finally:
            client.close()

    def _materialize(
        self,
        result: OcrResult,
        produce_archive: bool,
        settings: AclSettings,
    ) -> None:
        archive_path: Path | None = None
        if produce_archive and result.archive is not None:
            archive = _decode_artifact(
                result.archive.content_base64,
                expected_sha256=result.archive.sha256,
                max_bytes=settings.max_response_bytes,
            )
            archive_path = self._tempdir / "archive.pdf"
            archive_path.write_bytes(archive)

        self._text = result.text
        self._page_count = result.page_count
        self._warnings = list(result.warnings)
        self._archive_path = archive_path

    def _handle_remote_failure(
        self,
        exc: Exception,
        *,
        path: Path,
        mime_type: str,
        produce_archive: bool,
        started: float,
        input_sha256: str,
    ) -> None:
        fallback_enabled = read_fallback_flag()
        log_event(
            logging.ERROR,
            "acl.ocr.fallback_triggered" if fallback_enabled else "acl.ocr.failed",
            trace_id=self._trace_id,
            document_type=mime_type,
            latency_ms=_elapsed_ms(started),
            http_status=getattr(exc, "http_status", None),
            error_code=_error_code(exc),
            attempts=getattr(exc, "attempts", None),
            fallback=fallback_enabled,
            input_sha256=input_sha256,
            error_message=str(exc),
        )
        logger.error(
            "Falha no parser OCR ACL (trace_id=%s): %s",
            self._trace_id,
            exc,
            extra={"group": self._logging_group},
        )
        if not fallback_enabled:
            raise _parse_error(str(exc)) from exc
        self._run_legacy_fallback(path, mime_type, produce_archive, input_sha256)

    def _run_legacy_fallback(
        self,
        path: Path,
        mime_type: str,
        produce_archive: bool,
        input_sha256: str,
    ) -> None:
        """Processa o documento com o parser Tesseract nativo do monólito.

        Exceções do parser legado são propagadas sem alteração: é exatamente o
        comportamento que o upload teria sem a ACL instalada.
        """
        self._text = ""
        self._archive_path = None
        self._page_count = None
        started = time.perf_counter()
        try:
            delegate = self._legacy_parser_factory(self._logging_group)
            delegate.__enter__()
            self._delegate = delegate
            if self._context is not None:
                delegate.configure(self._context)
            delegate.parse(path, mime_type, produce_archive=produce_archive)
        except Exception as legacy_exc:
            log_event(
                logging.ERROR,
                "acl.ocr.fallback_failed",
                trace_id=self._trace_id,
                document_type=mime_type,
                latency_ms=_elapsed_ms(started),
                http_status=None,
                error_code="legacy_parser_failed",
                input_sha256=input_sha256,
                error_message=str(legacy_exc),
            )
            raise

        self._ocr_source = OCR_SOURCE_LEGACY
        log_event(
            logging.WARNING,
            "acl.ocr.fallback_succeeded",
            trace_id=self._trace_id,
            document_type=mime_type,
            latency_ms=_elapsed_ms(started),
            http_status=None,
            error_code=None,
            ocr_source=OCR_SOURCE_LEGACY,
            input_sha256=input_sha256,
        )

    # ------------------------------------------------------------------
    # Result accessors (delegam ao parser legado após um fallback)
    # ------------------------------------------------------------------

    @property
    def ocr_source(self) -> str | None:
        """``ocr-service``, ``legacy-tesseract`` ou ``None`` antes do parse."""
        return self._ocr_source

    def get_text(self) -> str:
        if self._delegate is not None:
            return self._delegate.get_text()
        return self._text

    def get_date(self) -> datetime.datetime | None:
        if self._delegate is not None:
            return self._delegate.get_date()
        return None

    def get_archive_path(self) -> Path | None:
        if self._delegate is not None:
            return self._delegate.get_archive_path()
        return self._archive_path

    def get_thumbnail(self, document_path: Path, mime_type: str) -> Path:
        if self._delegate is not None:
            return self._delegate.get_thumbnail(document_path, mime_type)

        from documents.parsers import make_thumbnail_from_pdf

        return make_thumbnail_from_pdf(
            self._archive_path or Path(document_path),
            self._tempdir,
            self._logging_group,
        )

    def get_page_count(
        self,
        document_path: Path,
        mime_type: str,
    ) -> int | None:
        if self._delegate is not None:
            return self._delegate.get_page_count(document_path, mime_type)
        return self._page_count

    def extract_metadata(
        self,
        document_path: Path,
        mime_type: str,
    ) -> list[dict[str, str]]:
        entries: list[dict[str, str]] = []
        try:
            path = Path(document_path)
            entries = [
                _metadata_entry("InputSHA256", _sha256(path)),
                _metadata_entry("InputMimeType", mime_type),
            ]
        except OSError as exc:
            logger.warning("Não foi possível extrair metadados locais: %s", exc)
        if self._ocr_source is not None:
            entries.append(_metadata_entry("OcrSource", self._ocr_source))
        if self._delegate is not None:
            entries.extend(self._delegate.extract_metadata(document_path, mime_type))
        return entries


def _metadata_entry(key: str, value: str) -> dict[str, str]:
    return {
        "namespace": METADATA_NAMESPACE,
        "prefix": "ocr-acl",
        "key": key,
        "value": value,
    }


def _error_code(exc: Exception) -> str:
    if isinstance(exc, AclClientError):
        return exc.error_code
    if isinstance(exc, AclConfigurationError):
        return "acl_misconfigured"
    return "ocr_invalid_artifact"


def _elapsed_ms(started: float) -> int:
    return max(0, round((time.perf_counter() - started) * 1000))


def _scratch_dir() -> Path:
    configured = os.getenv("OCR_ACL_SCRATCH_DIR")
    if configured:
        path = Path(configured)
    else:
        from django.conf import settings as django_settings

        path = Path(django_settings.SCRATCH_DIR)
    path.mkdir(parents=True, exist_ok=True)
    return path


def _parse_error(message: str) -> Exception:
    try:
        from documents.parsers import ParseError
    except ImportError:
        return RuntimeError(message)
    return ParseError(message)


def _decode_artifact(
    content_base64: str,
    *,
    expected_sha256: str,
    max_bytes: int,
) -> bytes:
    try:
        content = base64.b64decode(content_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise ValueError("Artefato retornado não contém Base64 válido.") from exc
    if len(content) > max_bytes:
        raise ValueError("Artefato retornado excedeu o limite configurado.")
    if hashlib.sha256(content).hexdigest() != expected_sha256:
        raise ValueError("Checksum do artefato retornado é inválido.")
    return content


def _sha256(path: Path) -> str:
    digest = hashlib.sha256()
    with path.open("rb") as source:
        for chunk in iter(lambda: source.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()
