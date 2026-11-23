"""The quality corpus with the real Tesseract: what each setting buys, and the searchable PDF.

These pin the claims of docs/ocr-quality.md (``scripts/benchmark_ocr.py`` prints the full
table). They need Tesseract with ``por`` and ``eng`` and Poppler, as the Docker image has;
elsewhere they are skipped.
"""

from __future__ import annotations

import base64
import difflib
import io
import json
import os
import re
import shutil
from functools import cache
from pathlib import Path

import pytest

os.environ.setdefault("OCR_SERVICE_TOKEN", "test-ocr-token")

import pypdf
import pytesseract

import pdf_alignment
from ocr_service.engine import OcrEngine
from ocr_service.engine import ProcessingResult
from ocr_service.preprocess import QualityConfig

FIXTURES = Path(__file__).parent / "fixtures" / "ocr"
EXPECTED = json.loads((FIXTURES / "expected.json").read_text(encoding="utf-8"))
MIME = {".png": "image/png", ".jpg": "image/jpeg", ".tiff": "image/tiff", ".pdf": "application/pdf"}


def _tesseract_ready() -> bool:
    if not (shutil.which("tesseract") and shutil.which("pdftotext") and shutil.which("pdftoppm")):
        return False
    try:
        return {"por", "eng"} <= set(pytesseract.get_languages())
    except Exception:
        return False


pytestmark = pytest.mark.skipif(
    not _tesseract_ready(), reason="needs Tesseract (por, eng) and Poppler"
)


DEFAULTS = QualityConfig()


def words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


def similarity(name: str, text: str) -> float:
    matcher = difflib.SequenceMatcher(None, words(EXPECTED[name]["text"]), words(text))
    return 100 * matcher.ratio()


@cache
def read(name: str, quality: QualityConfig = DEFAULTS, archive: bool = False):
    result = OcrEngine(quality=quality).process(
        content=(FIXTURES / name).read_bytes(),
        mime_type=MIME[Path(name).suffix],
        language=EXPECTED[name]["language"],
        produce_archive=archive,
    )
    assert isinstance(result, ProcessingResult)
    return result


def sim(name: str, **quality: object) -> float:
    return similarity(name, read(name, QualityConfig(**quality)).text)  # type: ignore[arg-type]


# -- the controls: nothing is worse than before -----------------------------------------------


@pytest.mark.parametrize("name", ["clean-eng.png", "clean-por.png"])
def test_clean_pages_are_read_perfectly_with_the_defaults(name: str) -> None:
    assert sim(name) >= 98


@pytest.mark.parametrize("name", ["clean-eng.png", "clean-por.png"])
def test_the_recommended_settings_do_not_hurt_a_clean_page(name: str) -> None:
    recommended = {"target_dpi": 300, "deskew": True, "denoise": True}

    assert sim(name, **recommended) >= sim(name) - 1


def test_the_default_engine_and_an_explicit_default_configuration_agree() -> None:
    plain = OcrEngine().process(
        content=(FIXTURES / "clean-eng.png").read_bytes(),
        mime_type="image/png",
        language="eng",
        produce_archive=False,
    )

    assert plain.text == read("clean-eng.png").text


# -- each defect and the setting that fixes it ------------------------------------------------


def test_a_skewed_scan_is_unreadable_without_deskew_and_perfect_with_it() -> None:
    assert sim("skewed-eng.png") <= 20
    assert sim("skewed-eng.png", deskew=True) >= 97


def test_a_low_resolution_scan_gains_from_dpi_normalization() -> None:
    assert sim("lowres-por.png", target_dpi=300) >= 97
    assert sim("lowres-por.png", target_dpi=300) - sim("lowres-por.png") >= 5


def test_denoising_after_scaling_does_not_wreck_a_low_resolution_scan() -> None:
    """Denoise alone shreds 75 dpi strokes; scaled to 300 dpi first it is harmless."""
    assert sim("lowres-por.png", denoise=True) <= 50
    assert sim("lowres-por.png", target_dpi=300, denoise=True) >= 97


def test_a_noisy_jpeg_needs_denoising() -> None:
    assert sim("noisy-eng.jpg", denoise=True) >= 95
    assert sim("noisy-eng.jpg", denoise=True) - sim("noisy-eng.jpg") >= 30


def test_columns_are_read_one_after_the_other_in_layout_mode() -> None:
    plain = read("multicolumn-eng.png").text
    laid_out = read("multicolumn-eng.png", QualityConfig(preserve_layout=True)).text

    assert similarity("multicolumn-eng.png", plain) <= 70  # rows read across the gutter
    assert similarity("multicolumn-eng.png", laid_out) >= 97
    flat = " ".join(laid_out.split())
    assert "Each invoice is scanned and matched with its" in flat
    assert "Signed contracts are kept for ten years" in flat
    assert laid_out.index("Invoice processing") < laid_out.index("Archive retention")


def test_layout_mode_keeps_the_lines_of_a_paragraph() -> None:
    text = read("clean-eng.png", QualityConfig(preserve_layout=True)).text

    assert len(text.splitlines()) == 5 and "\n\n" not in text


def test_every_frame_of_a_tiff_is_read() -> None:
    result = read("multiframe.tiff")

    assert result.page_count == 3 and [p.page for p in result.metadata.pages] == [1, 2, 3]
    assert similarity("multiframe.tiff", result.text) >= 97
    assert "quarterly report" in result.text and "relatório trimestral" in result.text


def test_a_pdf_with_a_text_layer_needs_no_ocr() -> None:
    result = read("native-text.pdf", archive=True)

    assert result.metadata.pages[0].source == "text_layer"
    assert result.metadata.mean_confidence == 100.0
    assert similarity("native-text.pdf", result.text) >= 98
    assert result.archive is not None
    assert (
        base64.b64decode(result.archive.content_base64)
        == (FIXTURES / "native-text.pdf").read_bytes()
    )


# -- the searchable PDF -----------------------------------------------------------------------

ARCHIVES = [
    ("clean-eng.png", QualityConfig(), 480.0),
    ("skewed-eng.png", QualityConfig(deskew=True), None),
    ("lowres-por.png", QualityConfig(target_dpi=300), 480.0),
]


def archive_pdf(name: str, quality: QualityConfig) -> bytes:
    result = read(name, quality, archive=True)
    assert result.archive is not None
    return base64.b64decode(result.archive.content_base64)


@pytest.mark.parametrize(("name", "quality", "width_pt"), ARCHIVES)
def test_the_text_layer_lies_on_the_printed_words(
    name: str, quality: QualityConfig, width_pt: float | None
) -> None:
    pdf = archive_pdf(name, quality)
    (words_on_page,) = pdf_alignment.pages_of_words(pdf)
    rows = pdf_alignment.lines(words_on_page)
    image = pdf_alignment.render(pdf, 1)

    aligned = pdf_alignment.coverage(image, rows)
    moved = pdf_alignment.coverage(image, rows, shift=(0, pdf_alignment.SHIFT_PT))

    assert len(words_on_page) >= 40
    assert aligned >= 0.93
    assert aligned - moved >= 0.25  # the check can tell a misplaced layer


@pytest.mark.parametrize(("name", "quality", "width_pt"), ARCHIVES)
def test_the_searchable_pdf_has_the_physical_size_of_the_scan(
    name: str, quality: QualityConfig, width_pt: float | None
) -> None:
    page = pypdf.PdfReader(io.BytesIO(archive_pdf(name, quality))).pages[0]

    if (
        width_pt is not None
    ):  # a 2000 px page at 300 dpi is 6.67 in, not the 28 in of a 70 dpi guess
        assert float(page.mediabox.width) == pytest.approx(width_pt, abs=1.5)
    assert float(page.mediabox.width) < 600


def test_a_multi_frame_tiff_becomes_one_searchable_pdf_with_a_layer_per_page() -> None:
    pdf = archive_pdf("multiframe.tiff", QualityConfig())
    pages = pdf_alignment.pages_of_words(pdf)

    assert len(pages) == 3
    for number, page_words in enumerate(pages, start=1):
        image = pdf_alignment.render(pdf, number)
        # The third frame is the skewed one: its baselines slope, so measure per word there.
        boxes = page_words if number == 3 else pdf_alignment.lines(page_words)
        floor = 0.75 if number == 3 else 0.93
        assert pdf_alignment.coverage(image, boxes) >= floor, number
    assert "quarterly" in " ".join(w.text for w in pages[0])
    assert "relatório" in " ".join(w.text for w in pages[1])
