"""Parser externo que funciona como Anti-Corruption Layer do OCR."""

from __future__ import annotations

import base64
import binascii
import datetime
import hashlib
import logging
import os
import shutil
import tempfile
import uuid
from pathlib import Path
from types import TracebackType
from typing import Self

import httpx

from paperless_ocr_acl.client import AclClientError
from paperless_ocr_acl.client import OcrAclClient
from paperless_ocr_acl.config import AclConfigurationError
from paperless_ocr_acl.config import AclSettings
from paperless_ocr_acl.contracts import OcrOptions

logger = logging.getLogger("paperless.parsing.ocr_acl")

SUPPORTED_MIME_TYPES = {
    "application/pdf": ".pdf",
    "image/png": ".png",
    "image/jpeg": ".jpg",
    "image/tiff": ".tiff",
}


class AclDocumentParser:
    name = "Paperless OCR ACL PoC"
    version = "0.1.0"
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
    ) -> None:
        self._logging_group = logging_group
        self._transport = transport
        self._tempdir = Path(
            tempfile.mkdtemp(prefix="paperless-ocr-acl-", dir=_scratch_dir()),
        )
        self._text = ""
        self._archive_path: Path | None = None
        self._page_count: int | None = None
        self._warnings: list[str] = []
        self._context: object | None = None

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        shutil.rmtree(self._tempdir, ignore_errors=True)

    def configure(self, context: object) -> None:
        self._context = context

    def parse(
        self,
        document_path: Path,
        mime_type: str,
        *,
        produce_archive: bool = True,
    ) -> None:
        path = Path(document_path)
        if mime_type not in SUPPORTED_MIME_TYPES:
            raise _parse_error(f"MIME type não suportado pela ACL: {mime_type}")

        try:
            settings = AclSettings.from_env()
            if not settings.enabled:
                raise AclConfigurationError("Parser ACL está desativado.")

            request_id = str(uuid.uuid4())
            options = OcrOptions(
                request_id=request_id,
                filename=path.name,
                mime_type=mime_type,
                language=os.getenv("PAPERLESS_OCR_LANGUAGE", "eng"),
                produce_archive=produce_archive,
            )
            client = OcrAclClient(settings, transport=self._transport)
            try:
                result = client.process(path, options)
            finally:
                client.close()

            self._text = result.text
            self._page_count = result.page_count
            self._warnings = result.warnings

            if produce_archive and result.archive is not None:
                archive = _decode_artifact(
                    result.archive.content_base64,
                    expected_sha256=result.archive.sha256,
                    max_bytes=settings.max_response_bytes,
                )
                self._archive_path = self._tempdir / "archive.pdf"
                self._archive_path.write_bytes(archive)

            logger.info(
                "OCR ACL processou request_id=%s mime_type=%s warnings=%d",
                request_id,
                mime_type,
                len(self._warnings),
                extra={"group": self._logging_group},
            )
        except (AclClientError, AclConfigurationError, ValueError) as exc:
            logger.error(
                "Falha no parser OCR ACL: %s",
                exc,
                extra={"group": self._logging_group},
            )
            raise _parse_error(str(exc)) from exc

    def get_text(self) -> str:
        return self._text

    def get_date(self) -> datetime.datetime | None:
        return None

    def get_archive_path(self) -> Path | None:
        return self._archive_path

    def get_thumbnail(self, document_path: Path, mime_type: str) -> Path:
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
        return self._page_count

    def extract_metadata(
        self,
        document_path: Path,
        mime_type: str,
    ) -> list[dict[str, str]]:
        try:
            path = Path(document_path)
            return [
                {
                    "namespace": "urn:paperless-ocr-acl:poc",
                    "prefix": "ocr-acl",
                    "key": "InputSHA256",
                    "value": _sha256(path),
                },
                {
                    "namespace": "urn:paperless-ocr-acl:poc",
                    "prefix": "ocr-acl",
                    "key": "InputMimeType",
                    "value": mime_type,
                },
            ]
        except OSError as exc:
            logger.warning("Não foi possível extrair metadados locais: %s", exc)
            return []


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

