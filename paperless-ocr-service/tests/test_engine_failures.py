"""How the engine fails: what is the document's fault, what the service's, what survives."""

from __future__ import annotations

import io
import os
import random
from typing import Any

import pytest

os.environ.setdefault("OCR_SERVICE_TOKEN", "test-ocr-token")

import pypdf
from pdf2image.exceptions import PDFPageCountError
from pdf2image.exceptions import PDFSyntaxError
from PIL import Image

from documents import blank_pdf
from documents import blank_png
from ocr_service import engine as engine_module
from ocr_service.engine import DocumentRejectedError
from ocr_service.engine import OcrEngine
from ocr_service.preprocess import QualityConfig

WORDS = {"text": ["olá", "mundo"], "conf": ["90", "80"]}


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(engine_module.pytesseract, "get_languages", lambda: ["por", "eng"])
    monkeypatch.setattr(engine_module.pytesseract, "image_to_data", lambda *_a, **_k: WORDS)
    monkeypatch.setattr(
        engine_module.pytesseract, "image_to_pdf_or_hocr", lambda *_a, **_k: blank_pdf(1)
    )
    monkeypatch.setattr(
        engine_module.tesseract, "text_and_pdf", lambda *_a, **_k: (WORDS, blank_pdf(1))
    )
    monkeypatch.setattr(
        engine_module,
        "convert_from_bytes",
        lambda content, **_k: (
            [Image.new("L", (20, 10))] * len(pypdf.PdfReader(io.BytesIO(content)).pages)
        ),
    )


def run(content: bytes, mime: str = "image/png", *, archive: bool = True, **engine_kwargs: Any):
    return OcrEngine(**engine_kwargs).process(
        content=content, mime_type=mime, language="por", produce_archive=archive
    )


def tiff_with_damage(damage: tuple[float, float]) -> bytes:
    """Three noisy deflate frames with a stretch of the file overwritten."""
    rng = random.Random(1)
    frames = [
        Image.frombytes("L", (64, 64), bytes(rng.randrange(256) for _ in range(4096)))
        for _ in range(3)
    ]
    out = io.BytesIO()
    frames[0].save(
        out, "TIFF", save_all=True, append_images=frames[1:], compression="tiff_adobe_deflate"
    )
    data = bytearray(out.getvalue())
    for index in range(int(len(data) * damage[0]), int(len(data) * damage[1])):
        data[index] = 0xFF
    return bytes(data)


# -- a damaged document is the document's fault -------------------------------------------------


@pytest.mark.filterwarnings("ignore")
@pytest.mark.parametrize("damage", [(0.5, 0.75), (0.6, 0.9)], ids=["bad directory", "bad tail"])
def test_a_tiff_that_cannot_be_opened_is_an_invalid_document_not_an_engine_error(
    fake: None, damage: tuple[float, float]
) -> None:
    """Pillow raised a bare TypeError ("Missing dimensions") here, which became a retryable 500."""
    with pytest.raises(DocumentRejectedError) as raised:
        run(tiff_with_damage(damage), "image/tiff")

    assert raised.value.code == "invalid_document"


@pytest.mark.filterwarnings("ignore")
def test_a_tiff_with_one_damaged_frame_is_rejected_when_that_frame_is_reached(fake: None) -> None:
    with pytest.raises(DocumentRejectedError) as raised:
        run(tiff_with_damage((0.45, 0.6)), "image/tiff", page_parallelism=1)

    assert raised.value.code == "invalid_document" and "Quadro 2" in str(raised.value)


@pytest.mark.parametrize("content", [b"", b"plainly not an image", b"\x89PNG\r\n\x1a\ntruncated"])
def test_bytes_that_are_not_an_image_are_an_invalid_document(fake: None, content: bytes) -> None:
    with pytest.raises(DocumentRejectedError) as raised:
        run(content)

    assert raised.value.code == "invalid_document"


def test_a_pdf_that_cannot_be_rendered_is_an_invalid_document(
    fake: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: Any, **_k: Any) -> list[Image.Image]:
        raise PDFSyntaxError("Syntax Error: Couldn't read xref table")

    monkeypatch.setattr(engine_module, "convert_from_bytes", broken)

    with pytest.raises(DocumentRejectedError) as raised:
        run(blank_pdf(1), "application/pdf")

    assert raised.value.code == "invalid_document" and "não pôde ser renderizado" in str(
        raised.value
    )


def test_a_pdf_whose_page_count_cannot_be_read_is_an_invalid_document(
    fake: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def broken(*_a: Any, **_k: Any) -> list[Image.Image]:
        raise PDFPageCountError("Unable to get page count")

    monkeypatch.setattr(engine_module, "convert_from_bytes", broken)

    with pytest.raises(DocumentRejectedError):
        run(blank_pdf(1), "application/pdf")


@pytest.mark.parametrize("content", [b"%PDF-1.4 truncated", b"garbage"])
def test_a_pdf_that_cannot_be_parsed_is_an_invalid_document(fake: None, content: bytes) -> None:
    with pytest.raises(DocumentRejectedError) as raised:
        run(content, "application/pdf")

    assert raised.value.code == "invalid_document"


def test_a_pdf_without_pages_is_an_invalid_document(fake: None) -> None:
    with pytest.raises(DocumentRejectedError) as raised:
        run(blank_pdf(0), "application/pdf")

    assert raised.value.code == "invalid_document"
    assert "não contém páginas" in str(raised.value)


def test_running_out_of_memory_is_not_blamed_on_the_document(
    fake: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    def boom(*_a: Any, **_k: Any) -> Image.Image:
        raise MemoryError

    monkeypatch.setattr(engine_module.Image, "open", boom)

    with pytest.raises(MemoryError):
        run(blank_png())


# -- the page limit, at its boundary ------------------------------------------------------------


@pytest.mark.parametrize(("pages", "accepted"), [(49, True), (50, True), (51, False)])
def test_the_default_page_limit_is_fifty_and_inclusive(
    fake: None, pages: int, accepted: bool
) -> None:
    engine = OcrEngine()  # max_pages defaults to 50
    assert engine._max_pages == 50

    if accepted:
        assert (
            engine.process(
                content=blank_pdf(pages),
                mime_type="application/pdf",
                language="por",
                produce_archive=False,
            ).page_count
            == pages
        )
    else:
        with pytest.raises(DocumentRejectedError) as raised:
            engine.process(
                content=blank_pdf(pages),
                mime_type="application/pdf",
                language="por",
                produce_archive=False,
            )
        assert raised.value.code == "too_many_pages"


# -- what the engine reports about itself -------------------------------------------------------


def test_health_reports_the_languages_when_tesseract_answers(fake: None) -> None:
    health = OcrEngine().check_health()

    assert health["available"] is True and health["languages"] == ["por", "eng"]


def test_health_reports_the_error_when_tesseract_does_not_answer(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken() -> list[str]:
        raise RuntimeError("tesseract is not installed")

    monkeypatch.setattr(engine_module.pytesseract, "get_languages", broken)

    health = OcrEngine().check_health()

    assert health == {"available": False, "error": "tesseract is not installed", "languages": []}


def test_an_unreadable_tesseract_version_is_reported_as_unknown(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken() -> str:
        raise RuntimeError("no tesseract")

    monkeypatch.setattr(engine_module.pytesseract, "get_tesseract_version", broken)

    assert OcrEngine()._version == "unknown"


def test_a_mime_type_the_engine_does_not_know_is_a_bug_of_the_caller_not_a_rejection(
    fake: None,
) -> None:
    """The API checks the allow-list first; this is the engine's own last line of defence."""
    with pytest.raises(ValueError, match="text/plain"):
        run(b"hello", "text/plain")


def test_confidence_values_that_are_not_numbers_are_ignored(
    fake: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        engine_module.pytesseract,
        "image_to_data",
        lambda *_a, **_k: {"text": ["a", "b", "c"], "conf": ["abc", "-1", "70"]},
    )

    result = run(blank_png(), archive=False)

    assert result.text == "a b c" and result.metadata.mean_confidence == 70.0


# -- the searchable PDF is optional, the text is not --------------------------------------------


def test_a_layer_that_is_not_a_pdf_costs_the_archive_not_the_text(
    fake: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(
        engine_module.tesseract, "text_and_pdf", lambda *_a, **_k: (WORDS, b"this is not a PDF")
    )

    result = run(blank_pdf(2), "application/pdf")

    assert result.text.startswith("olá mundo") and result.archive is None
    assert len([w for w in result.warnings if "camada pesquisável" in w]) == 2


def test_a_failing_archive_with_denoise_keeps_the_text(
    fake: None, monkeypatch: pytest.MonkeyPatch
) -> None:
    """With denoise the text and the PDF come from different images: the PDF run can fail alone."""

    def boom(*_a: Any, **_k: Any) -> bytes:
        raise RuntimeError("pdf renderer crashed")

    monkeypatch.setattr(engine_module.pytesseract, "image_to_pdf_or_hocr", boom)

    result = run(blank_png(), quality=QualityConfig(denoise=True))

    assert result.text == "olá mundo" and result.archive is None
    assert any("pdf renderer crashed" in w for w in result.warnings)
