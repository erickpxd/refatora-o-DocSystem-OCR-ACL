"""Interop: the real ``OcrAclClient`` against the real OCR service over HTTP.

``test_contract.py`` exercises the ACL against ``httpx.MockTransport`` and the
OCR service's own tests use a monkeypatched engine, so neither proves that the
two sides work together. Here nothing about the transport is mocked: the ACL
client sends real HTTP requests to a running ``paperless-ocr-service`` (real
FastAPI app, real Tesseract engine). The only addition is a *pass-through*
transport that records what crossed the wire, so headers and content types can
be asserted without altering them.

The service is started by ``./poc/scripts/test-ocr-interop.sh`` (container or
local process) which exports the two variables below. Without them every test
here is skipped, so ``./poc/scripts/test-poc.sh`` stays independent of the
sibling repository.

    OCR_SERVICE_URL          base URL of the running service
    OCR_INTEROP_TOKEN        the Bearer token the service was started with
    OCR_INTEROP_MAX_UPLOAD_BYTES  (optional) its upload limit, default 15 MiB

The service must run with OCR_SERVICE_TIMEOUT_SECONDS=1 (the script does it): the
retryable-500 test relies on Tesseract timing out on a noisy image.
"""

from __future__ import annotations

import base64
import hashlib
import os
import struct
import time
import zlib
from dataclasses import dataclass, field
from pathlib import Path

import httpx
import pytest
from paperless_ocr_acl import client as acl_client
from paperless_ocr_acl.client import (
    AclAuthenticationError,
    AclResponseError,
    AclServiceUnavailableError,
    OcrAclClient,
)
from paperless_ocr_acl.config import AclSettings
from paperless_ocr_acl.contracts import ErrorEnvelope, OcrMetadata, OcrOptions

SERVICE_URL = os.getenv("OCR_SERVICE_URL", "").rstrip("/")
TOKEN = os.getenv("OCR_INTEROP_TOKEN", "")
MAX_UPLOAD_BYTES = int(os.getenv("OCR_INTEROP_MAX_UPLOAD_BYTES", str(15 * 1024 * 1024)))
MAX_ATTEMPTS = 3
BACKOFF_SECONDS = 0.01

pytestmark = pytest.mark.skipif(
    not (SERVICE_URL and TOKEN),
    reason=(
        "OCR_SERVICE_URL / OCR_INTEROP_TOKEN not set: run "
        "./poc/scripts/test-ocr-interop.sh to start the real service"
    ),
)

ENDPOINTS = ["/api/v1/ocr/process", "/v1/ocr"]


# -- a pass-through transport: real HTTP, but we get to look ----------------------


@dataclass
class Exchange:
    request: httpx.Request
    status: int
    headers: httpx.Headers
    body: bytes

    @property
    def media_type(self) -> str:
        return self.headers.get("content-type", "").split(";", 1)[0]


@dataclass
class RecordingTransport(httpx.BaseTransport):
    """Delegates every request to a real transport and remembers the exchange."""

    inner: httpx.BaseTransport = field(default_factory=httpx.HTTPTransport)
    exchanges: list[Exchange] = field(default_factory=list)

    def handle_request(self, request: httpx.Request) -> httpx.Response:
        response = self.inner.handle_request(request)
        response.read()
        self.exchanges.append(
            Exchange(request, response.status_code, response.headers, response.content),
        )
        return response


# -- documents -----------------------------------------------------------------------


def _png(width: int = 160, height: int = 48) -> bytes:
    """A valid, blank grayscale PNG (no imaging library needed)."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + b"\xff" * width for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows))
        + chunk(b"IEND", b"")
    )


def _pdf(pages: int, text: str | None = None) -> bytes:
    """A minimal PDF with ``pages`` pages; the first one carries ``text``."""
    objects: list[bytes] = [b"<< /Type /Catalog /Pages 2 0 R >>"]
    kids = " ".join(f"{3 + number} 0 R" for number in range(pages))
    objects.append(f"<< /Type /Pages /Kids [{kids}] /Count {pages} >>".encode())
    font_id = 3 + pages
    content_id = font_id + 1
    for number in range(pages):
        contents = f" /Contents {content_id} 0 R" if text and number == 0 else ""
        objects.append(
            (
                "<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
                f"/Resources << /Font << /F1 {font_id} 0 R >> >>{contents} >>"
            ).encode(),
        )
    objects.append(b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>")
    if text:
        stream = f"BT /F1 12 Tf 72 720 Td ({text}) Tj ET".encode()
        objects.append(
            b"<< /Length "
            + str(len(stream)).encode()
            + b" >>\nstream\n"
            + stream
            + b"\nendstream",
        )

    pdf = bytearray(b"%PDF-1.4\n")
    offsets = []
    for number, body in enumerate(objects, 1):
        offsets.append(len(pdf))
        pdf.extend(f"{number} 0 obj\n".encode() + body + b"\nendobj\n")
    xref = len(pdf)
    pdf.extend(f"xref\n0 {len(objects) + 1}\n0000000000 65535 f \n".encode())
    for offset in offsets:
        pdf.extend(f"{offset:010d} 00000 n \n".encode())
    pdf.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode(),
    )
    return bytes(pdf)


# -- the ACL, wired to the real service ---------------------------------------------


@dataclass
class Rig:
    monkeypatch: pytest.MonkeyPatch
    tmp_path: Path
    transport: RecordingTransport = field(default_factory=RecordingTransport)
    sleeps: list[float] = field(default_factory=list)

    def client(self, endpoint: str, *, token: str = TOKEN) -> OcrAclClient:
        self.monkeypatch.setenv("OCR_ACL_ENDPOINT", f"{SERVICE_URL}{endpoint}")
        self.monkeypatch.setenv("OCR_SERVICE_TOKEN", token)
        # Real OCR takes longer than the unit-test defaults of conftest.py.
        self.monkeypatch.setenv("OCR_ACL_TIMEOUT_SECONDS", "60")
        self.monkeypatch.setenv("OCR_ACL_CONNECT_TIMEOUT_SECONDS", "5")
        self.monkeypatch.setenv("OCR_ACL_MAX_RESPONSE_BYTES", "8388608")
        self.monkeypatch.setenv("OCR_ACL_MAX_ATTEMPTS", str(MAX_ATTEMPTS))
        self.monkeypatch.setenv("OCR_ACL_RETRY_BACKOFF_SECONDS", str(BACKOFF_SECONDS))
        return OcrAclClient(
            AclSettings.from_env(),
            transport=self.transport,
            sleep=self.sleeps.append,
        )

    def document(self, content: bytes, name: str) -> Path:
        path = self.tmp_path / name
        path.write_bytes(content)
        return path


@pytest.fixture
def rig(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Rig:
    return Rig(monkeypatch, tmp_path)


def _options(
    request_id: str,
    *,
    filename: str = "sample.png",
    mime_type: str = "image/png",
    produce_archive: bool = False,
) -> OcrOptions:
    return OcrOptions(
        request_id=request_id,
        filename=filename,
        mime_type=mime_type,
        language="eng",
        produce_archive=produce_archive,
    )


def _envelope(exchange: Exchange) -> ErrorEnvelope:
    return ErrorEnvelope.model_validate_json(exchange.body)


# -- success ------------------------------------------------------------------------


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_success_over_real_http(rig: Rig, endpoint: str) -> None:
    content = _png()
    document = rig.document(content, "sample.png")
    request_id = f"interop-ok-{endpoint.strip('/').replace('/', '-')}"
    client = rig.client(endpoint)
    try:
        result = client.process(document, _options(request_id))
    finally:
        client.close()

    # What the ACL put on the wire.
    assert len(rig.transport.exchanges) == 1
    exchange = rig.transport.exchanges[0]
    assert exchange.request.headers["authorization"] == f"Bearer {TOKEN}"
    assert exchange.request.headers["x-contract-version"] == "1.0"
    assert exchange.request.headers["x-request-id"] == request_id
    assert exchange.request.url.path == endpoint
    # What came back: JSON on success, never problem+json.
    assert exchange.status == 200
    assert exchange.media_type == "application/json"
    # The contract held end to end.
    assert result.request_id == request_id
    assert result.status == "succeeded"
    assert result.input_sha256 == hashlib.sha256(content).hexdigest()
    assert result.page_count == 1
    assert rig.sleeps == []


def test_metadata_extension_is_accepted_by_the_acl_contract(rig: Rig) -> None:
    document = rig.document(_png(), "sample.png")
    client = rig.client("/api/v1/ocr/process")
    try:
        result = client.process(document, _options("interop-metadata"))
    finally:
        client.close()

    assert isinstance(result.metadata, OcrMetadata)
    assert result.metadata.engine == "tesseract"
    assert result.metadata.pages and result.metadata.pages[0].source == "ocr"
    assert "metadata" in rig.transport.exchanges[0].body.decode()


def test_native_text_pdf_and_searchable_archive(rig: Rig) -> None:
    content = _pdf(1, "Interoperability contract between ACL and OCR")
    document = rig.document(content, "native.pdf")
    client = rig.client("/api/v1/ocr/process")
    try:
        result = client.process(
            document,
            _options(
                "interop-pdf",
                filename="native.pdf",
                mime_type="application/pdf",
                produce_archive=True,
            ),
        )
    finally:
        client.close()

    assert result.input_sha256 == hashlib.sha256(content).hexdigest()
    assert "Interoperability" in result.text
    assert result.metadata is not None
    assert result.metadata.pages[0].source == "text_layer"
    assert result.archive is not None
    archive = base64.b64decode(result.archive.content_base64)
    assert archive.startswith(b"%PDF")
    assert hashlib.sha256(archive).hexdigest() == result.archive.sha256


# -- negative cases: problem+json and retry classification --------------------------


def _assert_problem(
    exchange: Exchange, status: int, code: str, request_id: str
) -> None:
    assert exchange.status == status
    assert exchange.media_type == "application/problem+json"
    envelope = _envelope(exchange)
    assert envelope.error.code == code
    # The service echoes the caller's X-Request-ID in every error.
    assert envelope.request_id == request_id


@pytest.mark.parametrize("endpoint", ENDPOINTS)
def test_wrong_token_is_an_authentication_error_and_is_not_retried(
    rig: Rig, endpoint: str
) -> None:
    document = rig.document(_png(), "sample.png")
    client = rig.client(endpoint, token="not-the-token")
    with pytest.raises(AclAuthenticationError) as caught:
        client.process(document, _options("interop-401"))
    client.close()

    error = caught.value
    assert (error.http_status, error.error_code) == (401, "unauthorized")
    assert error.retryable is False
    assert error.attempts == 1
    assert len(rig.transport.exchanges) == 1
    _assert_problem(rig.transport.exchanges[0], 401, "unauthorized", "interop-401")


def test_contract_version_mismatch_is_a_non_retryable_400(rig: Rig) -> None:
    rig.monkeypatch.setattr(acl_client, "CONTRACT_VERSION", "9.9")
    document = rig.document(_png(), "sample.png")
    client = rig.client("/api/v1/ocr/process")
    with pytest.raises(AclResponseError) as caught:
        client.process(document, _options("interop-400"))
    client.close()

    error = caught.value
    assert error.http_status == 400
    assert error.error_code == "unsupported_contract_version"
    assert error.retryable is False
    assert error.attempts == 1
    assert rig.transport.exchanges[0].request.headers["x-contract-version"] == "9.9"
    _assert_problem(
        rig.transport.exchanges[0],
        400,
        "unsupported_contract_version",
        "interop-400",
    )


def test_oversized_payload_is_a_non_retryable_413(rig: Rig) -> None:
    document = rig.document(b"\x89" * (MAX_UPLOAD_BYTES + 1), "huge.png")
    client = rig.client("/api/v1/ocr/process")
    with pytest.raises(AclResponseError) as caught:
        client.process(document, _options("interop-413", filename="huge.png"))
    client.close()

    error = caught.value
    assert (error.http_status, error.error_code) == (413, "payload_too_large")
    assert error.retryable is False
    assert error.attempts == 1
    _assert_problem(rig.transport.exchanges[0], 413, "payload_too_large", "interop-413")


def test_far_oversized_payload_is_rejected_early_as_a_non_retryable_413(
    rig: Rig,
) -> None:
    # Well past the service's streaming cap (limit + 64 KiB of framing): the
    # service answers from Content-Length and closes the connection without
    # reading the body. The ACL must still read that answer as a 413, not see a
    # broken connection and retry.
    document = rig.document(b"\x89" * (MAX_UPLOAD_BYTES + 2 * 1024 * 1024), "huge.png")
    client = rig.client("/api/v1/ocr/process")
    started = time.monotonic()
    with pytest.raises(AclResponseError) as caught:
        client.process(document, _options("interop-413-early", filename="huge.png"))
    client.close()

    error = caught.value
    assert (error.http_status, error.error_code) == (413, "payload_too_large")
    assert error.retryable is False
    assert error.attempts == 1
    assert len(rig.transport.exchanges) == 1
    _assert_problem(
        rig.transport.exchanges[0], 413, "payload_too_large", "interop-413-early"
    )
    assert time.monotonic() - started < 10


def test_unsupported_mime_type_is_a_non_retryable_415(rig: Rig) -> None:
    document = rig.document(b"plain text", "notes.txt")
    client = rig.client("/api/v1/ocr/process")
    with pytest.raises(AclResponseError) as caught:
        client.process(
            document,
            _options("interop-415", filename="notes.txt", mime_type="text/plain"),
        )
    client.close()

    error = caught.value
    assert (error.http_status, error.error_code) == (415, "unsupported_mime_type")
    assert error.retryable is False
    assert error.attempts == 1
    _assert_problem(
        rig.transport.exchanges[0], 415, "unsupported_mime_type", "interop-415"
    )


def test_pdf_above_the_page_limit_is_a_non_retryable_422(rig: Rig) -> None:
    # 51 pages is one above the service's default limit. It is the document's
    # fault, so the same request would fail the same way: no retry.
    document = rig.document(_pdf(51), "too-many-pages.pdf")
    client = rig.client("/api/v1/ocr/process")
    with pytest.raises(AclResponseError) as caught:
        client.process(
            document,
            _options(
                "interop-422",
                filename="too-many-pages.pdf",
                mime_type="application/pdf",
            ),
        )
    client.close()

    error = caught.value
    assert (error.http_status, error.error_code) == (422, "too_many_pages")
    assert error.retryable is False
    assert error.attempts == 1
    assert rig.sleeps == []
    exchange = rig.transport.exchanges[0]
    _assert_problem(exchange, 422, "too_many_pages", "interop-422")
    assert _envelope(exchange).error.retryable is False


def test_corrupt_pdf_is_a_non_retryable_422(rig: Rig) -> None:
    document = rig.document(b"%PDF-1.4 this is not a pdf", "broken.pdf")
    client = rig.client("/api/v1/ocr/process")
    with pytest.raises(AclResponseError) as caught:
        client.process(
            document,
            _options(
                "interop-corrupt", filename="broken.pdf", mime_type="application/pdf"
            ),
        )
    client.close()

    error = caught.value
    assert (error.http_status, error.error_code) == (422, "invalid_document")
    assert error.retryable is False
    assert error.attempts == 1


def _noise_png(width: int = 3000, height: int = 2500) -> bytes:
    """Incompressible grayscale noise: valid, but slow for Tesseract to read."""

    def chunk(kind: bytes, data: bytes) -> bytes:
        body = kind + data
        return struct.pack(">I", len(data)) + body + struct.pack(">I", zlib.crc32(body))

    rows = b"".join(b"\x00" + os.urandom(width) for _ in range(height))
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", width, height, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(rows, 1))
        + chunk(b"IEND", b"")
    )


def test_engine_failure_is_a_retryable_500_and_is_retried(rig: Rig) -> None:
    # A genuine engine failure, nothing injected: test-ocr-interop.sh starts the
    # service with OCR_SERVICE_TIMEOUT_SECONDS=1 and Tesseract needs about 2 s
    # for this noise, so it hits its own timeout.
    document = rig.document(_noise_png(), "noise.png")
    client = rig.client("/api/v1/ocr/process")
    with pytest.raises(AclServiceUnavailableError) as caught:
        client.process(document, _options("interop-500", filename="noise.png"))
    client.close()

    error = caught.value
    assert (error.http_status, error.error_code) == (500, "engine_error")
    assert error.retryable is True
    assert error.attempts == MAX_ATTEMPTS
    assert len(rig.transport.exchanges) == MAX_ATTEMPTS
    for exchange in rig.transport.exchanges:
        _assert_problem(exchange, 500, "engine_error", "interop-500")
        assert _envelope(exchange).error.retryable is True
    # Exponential backoff between attempts, never after the last one.
    assert rig.sleeps == [BACKOFF_SECONDS, BACKOFF_SECONDS * 2]
