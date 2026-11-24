"""Smoke tests with nothing faked: the HTTP API, the real Tesseract and the real Poppler.

Every other test of the OCR path replaces the engine or Tesseract with a fake so it can run
anywhere and fast. These are the counterweight: a tiny document goes in over HTTP, comes out
read, and the answer is checked field by field. If Tesseract, a language pack or Poppler is
broken in the image, this is the file that fails. They need the Docker test image (Dockerfile.test)
and skip elsewhere.
"""

from __future__ import annotations

import base64
import hashlib
import io
import json
import os
from pathlib import Path

import pypdf

os.environ["OCR_SERVICE_TOKEN"] = "test-ocr-token"

from fastapi.testclient import TestClient

from documents import ocr_png
from documents import scanned_pdf
from documents import text_pdf
from ocr_service import main
from ocr_service.schemas import HealthResponse
from ocr_service.schemas import OcrResult
from real_engine import needs_tesseract

pytestmark = needs_tesseract

CLIENT = TestClient(main.app)
PROCESS = "/api/v1/ocr/process"
FIXTURES = Path(__file__).parent / "fixtures" / "ocr"


def process(content: bytes, mime: str, *, language: str = "eng", archive: bool = True) -> OcrResult:
    request_id = "req-smoke"
    response = CLIENT.post(
        PROCESS,
        headers={
            "Authorization": "Bearer test-ocr-token",
            "X-Contract-Version": "1.0",
            "X-Request-ID": request_id,
        },
        files={
            "file": ("doc", content, mime),
            "options": (
                None,
                json.dumps(
                    {
                        "schema_version": "1.0",
                        "request_id": request_id,
                        "filename": "doc",
                        "mime_type": mime,
                        "language": language,
                        "produce_archive": archive,
                    }
                ),
            ),
        },
    )
    assert response.status_code == 200, response.text
    assert response.headers["x-request-id"] == request_id
    return OcrResult.model_validate(response.json())


def assert_metadata(result: OcrResult, *, pages: int, languages: list[str]) -> None:
    assert result.schema_version == "1.0" and result.status == "succeeded"
    assert result.page_count == pages
    metadata = result.metadata
    assert metadata is not None
    assert metadata.engine == "tesseract"
    assert metadata.engine_version and metadata.engine_version != "unknown"
    assert metadata.languages == languages
    assert metadata.mean_confidence is not None and 0 <= metadata.mean_confidence <= 100
    assert [p.page for p in metadata.pages] == list(range(1, pages + 1))
    assert metadata.processing_ms is not None and metadata.processing_ms >= 0


def test_the_health_endpoint_sees_a_working_engine_with_both_languages() -> None:
    response = CLIENT.get("/health")

    assert response.status_code == 200
    health = HealthResponse.model_validate(response.json())
    assert health.status == "ok"
    assert health.engine.available is True
    assert {"por", "eng"} <= set(health.engine.languages)


def test_a_tiny_png_is_read() -> None:
    content = ocr_png("HELLO OCR TEST")

    result = process(content, "image/png")

    assert "HELLO" in result.text.upper() and "TEST" in result.text.upper()
    assert result.input_sha256 == hashlib.sha256(content).hexdigest()
    assert_metadata(result, pages=1, languages=["eng"])
    assert result.metadata.pages[0].source == "ocr"  # type: ignore[union-attr]
    assert result.metadata.pages[0].word_count >= 3  # type: ignore[union-attr]


def test_a_scanned_pdf_goes_through_rendering_and_is_read() -> None:
    result = process(scanned_pdf("HELLO OCR TEST"), "application/pdf")

    assert "HELLO" in result.text.upper()
    assert_metadata(result, pages=1, languages=["eng"])
    assert result.metadata.pages[0].source == "ocr"  # type: ignore[union-attr]


def test_a_pdf_with_a_text_layer_is_read_without_ocr() -> None:
    result = process(
        text_pdf(["Digital text that needs no recognition at all."]), "application/pdf"
    )

    assert "needs no recognition" in result.text
    assert_metadata(result, pages=1, languages=["eng"])
    page = result.metadata.pages[0]  # type: ignore[union-attr]
    assert page.source == "text_layer" and page.mean_confidence == 100.0


def test_the_searchable_pdf_is_a_valid_pdf_that_matches_its_checksum() -> None:
    result = process(ocr_png("HELLO OCR TEST"), "image/png")

    assert result.archive is not None and result.archive.mime_type == "application/pdf"
    pdf = base64.b64decode(result.archive.content_base64)
    assert hashlib.sha256(pdf).hexdigest() == result.archive.sha256
    reader = pypdf.PdfReader(io.BytesIO(pdf))
    assert len(reader.pages) == 1
    assert "HELLO" in (reader.pages[0].extract_text() or "").upper()  # the text layer is real


def test_no_archive_is_returned_unless_it_is_asked_for() -> None:
    assert process(ocr_png(), "image/png", archive=False).archive is None


def test_portuguese_with_accents_is_read_in_portuguese() -> None:
    result = process((FIXTURES / "clean-por.png").read_bytes(), "image/png", language="por")

    assert "relatório" in result.text and "direção" in result.text
    assert_metadata(result, pages=1, languages=["por"])


def test_two_languages_at_once_are_both_reported() -> None:
    result = process(ocr_png("HELLO OCR TEST"), "image/png", language="por+eng")

    assert "HELLO" in result.text.upper()
    assert_metadata(result, pages=1, languages=["por", "eng"])
    assert result.warnings == []


def test_an_uninstalled_language_falls_back_to_portuguese_and_says_so() -> None:
    result = process(ocr_png("HELLO OCR TEST"), "image/png", language="klingon")

    assert_metadata(result, pages=1, languages=["por"])
    assert result.warnings == ["Idioma(s) 'klingon' não instalados; usando 'por'."]
    assert "HELLO" in result.text.upper()  # still read, with the fallback model


def test_a_multi_frame_tiff_is_read_page_by_page() -> None:
    result = process((FIXTURES / "multiframe.tiff").read_bytes(), "image/tiff", language="por+eng")

    assert_metadata(result, pages=3, languages=["por", "eng"])
    assert "quarterly report" in result.text and "relatório trimestral" in result.text
