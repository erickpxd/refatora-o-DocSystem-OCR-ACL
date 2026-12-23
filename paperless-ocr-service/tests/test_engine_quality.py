"""What the engine hands Tesseract and how it assembles the answer (Tesseract faked)."""

from __future__ import annotations

import base64
import io
import os
import threading
from collections.abc import Callable
from typing import Any

import pytest

os.environ.setdefault("OCR_SERVICE_TOKEN", "test-ocr-token")

import pypdf
from PIL import Image
from PIL import ImageDraw

from documents import blank_pdf
from documents import blank_png
from documents import text_lines
from ocr_service import engine as engine_module
from ocr_service.engine import DocumentRejectedError
from ocr_service.engine import OcrEngine
from ocr_service.preprocess import QualityConfig

PDF_LAYER = blank_pdf(1)


class FakeTesseract:
    def __init__(self) -> None:
        self.data_calls: list[dict[str, Any]] = []
        self.pdf_calls: list[dict[str, Any]] = []
        self.single_calls: list[dict[str, Any]] = []  # one run that gives text and PDF
        self.single_error: Exception | None = None
        self.render_calls: list[dict[str, Any]] = []
        self.data: Callable[[Image.Image], dict[str, list[Any]]] = lambda image: {
            "text": ["olá", "mundo"],
            "conf": ["90", "80"],
        }


@pytest.fixture
def fake(monkeypatch: pytest.MonkeyPatch) -> FakeTesseract:
    tess = FakeTesseract()

    def image_to_data(image: Image.Image, **kwargs: Any) -> dict[str, list[Any]]:
        tess.data_calls.append({"image": image, **kwargs})
        return tess.data(image)

    def image_to_pdf(image: Image.Image, **kwargs: Any) -> bytes:
        tess.pdf_calls.append({"image": image, **kwargs})
        return PDF_LAYER

    def text_and_pdf(image: Image.Image, **kwargs: Any) -> tuple[dict[str, list[Any]], bytes]:
        tess.single_calls.append({"image": image, **kwargs})
        if tess.single_error is not None:
            raise tess.single_error
        return tess.data(image), PDF_LAYER

    def convert(content: bytes, **kwargs: Any) -> list[Image.Image]:
        tess.render_calls.append(kwargs)
        count = len(pypdf.PdfReader(io.BytesIO(content)).pages)
        return [text_lines().convert("L") for _ in range(count)]

    monkeypatch.setattr(engine_module.pytesseract, "get_languages", lambda: ["por", "eng"])
    monkeypatch.setattr(engine_module.pytesseract, "image_to_data", image_to_data)
    monkeypatch.setattr(engine_module.pytesseract, "image_to_pdf_or_hocr", image_to_pdf)
    monkeypatch.setattr(engine_module.tesseract, "text_and_pdf", text_and_pdf)
    monkeypatch.setattr(engine_module, "convert_from_bytes", convert)
    return tess


def engine(**kwargs: Any) -> OcrEngine:
    return OcrEngine(quality=QualityConfig(**kwargs.pop("quality", {})), **kwargs)


def tiff(sizes: list[tuple[int, int]]) -> bytes:
    frames = [Image.new("L", size, 255) for size in sizes]
    out = io.BytesIO()
    frames[0].save(out, "TIFF", save_all=True, append_images=frames[1:])
    return out.getvalue()


def run(eng: OcrEngine, content: bytes, mime: str = "image/png", archive: bool = False):
    return eng.process(content=content, mime_type=mime, language="por", produce_archive=archive)


# -- the defaults are the old behaviour -------------------------------------------------------


def test_with_the_defaults_tesseract_gets_the_decoded_pixels_and_no_extra_config(
    fake: FakeTesseract,
) -> None:
    png = blank_png(80, 40)

    result = run(engine(), png)

    (call,) = fake.data_calls
    assert list(call["image"].getdata()) == list(Image.open(io.BytesIO(png)).getdata())
    assert call["config"] == ""
    assert result.text == "olá mundo" and result.page_count == 1
    assert result.archive is None and not fake.single_calls and not fake.pdf_calls


def test_a_document_with_an_archive_is_recognised_once(fake: FakeTesseract) -> None:
    png = blank_png(80, 40)

    result = run(engine(), png, archive=True)

    (call,) = fake.single_calls
    assert list(call["image"].getdata()) == list(Image.open(io.BytesIO(png)).getdata())
    assert call["config"] == ""
    assert not fake.data_calls and not fake.pdf_calls  # no second Tesseract run
    assert result.text == "olá mundo" and result.page_count == 1
    assert base64.b64decode(result.archive.content_base64) == PDF_LAYER  # type: ignore[union-attr]


def test_pdf_pages_are_rendered_at_200_dpi_by_default(fake: FakeTesseract) -> None:
    run(engine(), blank_pdf(2), mime="application/pdf")

    assert fake.render_calls == [{"dpi": 200}]
    assert len(fake.data_calls) == 2


def test_the_render_dpi_and_the_page_segmentation_mode_are_configurable(
    fake: FakeTesseract,
) -> None:
    eng = engine(quality={"render_dpi": 300, "psm": 6})

    run(eng, blank_pdf(1), mime="application/pdf", archive=True)

    assert fake.render_calls == [{"dpi": 300}]
    assert fake.single_calls[0]["config"] == "--psm 6 --dpi 300"
    run(eng, blank_pdf(1), mime="application/pdf")
    assert fake.data_calls[0]["config"] == "--psm 6"


# -- page size of the searchable PDF -----------------------------------------------------------


def png_with_dpi(dpi: int | None, size: tuple[int, int] = (120, 60)) -> bytes:
    out = io.BytesIO()
    kwargs = {"dpi": (dpi, dpi)} if dpi else {}
    Image.new("L", size, 255).save(out, "PNG", **kwargs)
    return out.getvalue()


def test_the_declared_resolution_goes_to_the_run_that_builds_the_pdf(fake: FakeTesseract) -> None:
    run(engine(), png_with_dpi(300), archive=True)

    assert fake.single_calls[0]["config"] == "--dpi 300"


def test_text_only_requests_never_get_a_resolution_hint(fake: FakeTesseract) -> None:
    run(engine(), png_with_dpi(300))

    assert fake.data_calls[0]["config"] == ""  # what is recognised is not influenced


def test_an_image_without_a_resolution_is_left_to_tesseract(fake: FakeTesseract) -> None:
    run(engine(), png_with_dpi(None), archive=True)

    assert fake.single_calls[0]["config"] == ""


def test_a_junk_resolution_is_ignored(fake: FakeTesseract) -> None:
    run(engine(), png_with_dpi(1), archive=True)

    assert fake.single_calls[0]["config"] == ""


def test_rendered_pdf_pages_are_archived_at_the_render_resolution(fake: FakeTesseract) -> None:
    run(engine(), blank_pdf(2), mime="application/pdf", archive=True)

    assert [c["config"] for c in fake.single_calls] == ["--dpi 200", "--dpi 200"]


def test_deskew_and_scaling_keep_the_resolution_for_the_archive(fake: FakeTesseract) -> None:
    tilted = text_lines().rotate(4.0, fillcolor=255)
    out = io.BytesIO()
    tilted.save(out, "PNG", dpi=(150, 150))

    run(engine(quality={"deskew": True, "target_dpi": 300}), out.getvalue(), archive=True)

    assert fake.single_calls[0]["config"] == "--dpi 300"
    assert fake.single_calls[0]["image"].width > tilted.width * 2 - 50  # scaled and straightened


# -- layout -----------------------------------------------------------------------------------

TWO_COLUMNS = {
    "text": ["Left", "column", "line", "two", "Right", "column", "Another", "para"],
    "conf": ["90"] * 8,
    "block_num": [1, 1, 1, 1, 2, 2, 2, 2],
    "par_num": [1, 1, 1, 1, 1, 1, 2, 2],
    "line_num": [1, 1, 2, 2, 1, 1, 1, 1],
}


def test_the_default_text_is_one_line_of_single_spaces(fake: FakeTesseract) -> None:
    fake.data = lambda _image: TWO_COLUMNS

    assert run(engine(), blank_png()).text == "Left column line two Right column Another para"


def test_layout_mode_keeps_lines_paragraphs_and_blocks(fake: FakeTesseract) -> None:
    fake.data = lambda _image: TWO_COLUMNS

    text = run(engine(quality={"preserve_layout": True}), blank_png()).text

    assert text == "Left column\nline two\n\nRight column\n\nAnother para"


def test_layout_mode_ignores_empty_cells_and_survives_data_without_positions(
    fake: FakeTesseract,
) -> None:
    fake.data = lambda _image: {"text": ["", "a", " ", "b"], "conf": ["-1", "90", "-1", "80"]}

    assert run(engine(quality={"preserve_layout": True}), blank_png()).text == "a b"


def test_confidence_does_not_depend_on_the_layout_mode(fake: FakeTesseract) -> None:
    fake.data = lambda _image: TWO_COLUMNS

    plain = run(engine(), blank_png())
    layout = run(engine(quality={"preserve_layout": True}), blank_png())

    assert plain.metadata.mean_confidence == layout.metadata.mean_confidence == 90.0


# -- multi-frame TIFF -------------------------------------------------------------------------


def test_every_frame_of_a_tiff_is_read_in_order(fake: FakeTesseract) -> None:
    fake.data = lambda image: {"text": [f"w{image.width}"], "conf": ["70"]}

    result = run(engine(), tiff([(101, 40), (102, 40), (103, 40)]), mime="image/tiff")

    assert result.page_count == 3
    assert result.text == "w101\n\nw102\n\nw103"
    assert [p.page for p in result.metadata.pages] == [1, 2, 3]
    assert [c["image"].width for c in fake.data_calls] == [101, 102, 103]
    assert result.metadata.mean_confidence == 70.0


def test_a_multi_frame_tiff_gets_one_merged_searchable_pdf(fake: FakeTesseract) -> None:
    result = run(engine(), tiff([(50, 40)] * 3), mime="image/tiff", archive=True)

    assert result.archive is not None
    merged = pypdf.PdfReader(io.BytesIO(base64.b64decode(result.archive.content_base64)))
    assert len(merged.pages) == 3
    assert len(fake.single_calls) == 3 and not fake.data_calls


def test_a_single_frame_tiff_is_still_one_page_with_the_untouched_layer(
    fake: FakeTesseract,
) -> None:
    result = run(engine(), tiff([(50, 40)]), mime="image/tiff", archive=True)

    assert result.page_count == 1
    assert base64.b64decode(result.archive.content_base64) == PDF_LAYER  # type: ignore[union-attr]


def test_a_tiff_with_more_frames_than_the_page_limit_is_rejected(fake: FakeTesseract) -> None:
    with pytest.raises(DocumentRejectedError) as raised:
        run(OcrEngine(max_pages=2), tiff([(40, 40)] * 3), mime="image/tiff")

    assert raised.value.code == "too_many_pages"
    assert fake.data_calls == []  # rejected before any OCR work


def test_frames_with_different_modes_and_sizes_all_get_read(fake: FakeTesseract) -> None:
    first = Image.new("RGB", (60, 30), (255, 255, 255))
    second = Image.new("L", (90, 30), 255)
    out = io.BytesIO()
    first.save(out, "TIFF", save_all=True, append_images=[second])

    result = run(engine(), out.getvalue(), mime="image/tiff")

    assert result.page_count == 2
    assert [c["image"].size for c in fake.data_calls] == [(60, 30), (90, 30)]


# -- preprocessing is wired in ----------------------------------------------------------------


def test_deskew_and_binarize_reach_tesseract_but_the_archive_keeps_the_picture(
    fake: FakeTesseract,
) -> None:
    tilted = text_lines().convert("RGB").rotate(3.0, fillcolor=(255, 255, 255))
    out = io.BytesIO()
    tilted.save(out, "PNG")
    eng = engine(quality={"deskew": True, "binarize": True})

    run(eng, out.getvalue(), archive=True)

    # the text is read from the binarized copy and the PDF built from the colour picture:
    # two different images, so two runs
    read = fake.data_calls[0]["image"]
    archived = fake.pdf_calls[0]["image"]
    assert not fake.single_calls
    assert read.mode == "L" and set(read.getdata()) <= {0, 255}
    assert archived.mode == "RGB"  # colour kept for the searchable PDF
    assert archived.size == read.size  # same geometry: the text layer lines up
    assert archived.width > tilted.width  # and it was straightened


def test_geometric_steps_alone_still_use_one_run(fake: FakeTesseract) -> None:
    tilted = text_lines().rotate(3.0, fillcolor=255)
    out = io.BytesIO()
    tilted.save(out, "PNG")

    run(engine(quality={"deskew": True}), out.getvalue(), archive=True)

    assert len(fake.single_calls) == 1 and not fake.data_calls and not fake.pdf_calls


def test_every_page_of_a_scanned_pdf_is_preprocessed(fake: FakeTesseract) -> None:
    run(engine(quality={"binarize": True}), blank_pdf(3), mime="application/pdf", archive=True)

    assert [set(c["image"].getdata()) <= {0, 255} for c in fake.data_calls] == [True] * 3
    assert len(fake.pdf_calls) == 3  # denoise/binarize: the picture is a different image


# -- one run, and what happens when it fails ---------------------------------------------------


def test_a_failed_combined_run_keeps_the_text_and_drops_the_archive(fake: FakeTesseract) -> None:
    fake.single_error = RuntimeError("pdf renderer crashed")

    result = run(engine(), blank_png(), archive=True)

    assert result.text == "olá mundo" and result.archive is None
    assert any("pdf renderer crashed" in w for w in result.warnings)
    assert len(fake.data_calls) == 1  # the text was read again on its own


def test_a_failed_archive_on_one_page_does_not_stop_the_others(
    fake: FakeTesseract, monkeypatch: pytest.MonkeyPatch
) -> None:
    calls = {"n": 0}
    original = engine_module.tesseract.text_and_pdf

    def flaky(image: Image.Image, **kwargs: Any):
        calls["n"] += 1
        if calls["n"] == 2:
            raise RuntimeError("page 2 failed")
        return original(image, **kwargs)

    monkeypatch.setattr(engine_module.tesseract, "text_and_pdf", flaky)
    result = run(engine(), blank_pdf(3), mime="application/pdf", archive=True)

    assert result.page_count == 3 and [p.page for p in result.metadata.pages] == [1, 2, 3]
    assert len(result.warnings) == 1 and "pág 2" in result.warnings[0]
    merged = pypdf.PdfReader(io.BytesIO(base64.b64decode(result.archive.content_base64)))  # type: ignore[union-attr]
    assert len(merged.pages) == 2


# -- pages in parallel -------------------------------------------------------------------------


def test_pages_are_read_in_parallel_and_come_back_in_order(
    fake: FakeTesseract, monkeypatch: pytest.MonkeyPatch
) -> None:
    barrier = threading.Barrier(3, timeout=5)  # all three pages must be in flight together
    seen_threads: set[str] = set()

    def data(image: Image.Image) -> dict[str, list[Any]]:
        seen_threads.add(threading.current_thread().name)
        barrier.wait()
        return {"text": [f"w{image.width}"], "conf": ["70"]}

    fake.data = data
    monkeypatch.setattr(
        engine_module,
        "convert_from_bytes",
        lambda content, **_k: [Image.new("L", (100 + n, 10)) for n in range(3)],
    )

    result = run(engine(page_parallelism=3), blank_pdf(3), mime="application/pdf")

    assert result.text == "w100\n\nw101\n\nw102"
    assert [p.page for p in result.metadata.pages] == [1, 2, 3]
    assert len(seen_threads) == 3 and all(n.startswith("ocr-page") for n in seen_threads)


def test_parallel_pages_give_the_same_answer_as_sequential_ones(fake: FakeTesseract) -> None:
    fake.data = lambda image: {"text": ["a", "b"], "conf": ["90", "80"]}

    sequential = run(
        engine(page_parallelism=1), tiff([(50, 40)] * 6), mime="image/tiff", archive=True
    )
    parallel = run(
        engine(page_parallelism=4), tiff([(50, 40)] * 6), mime="image/tiff", archive=True
    )

    assert parallel.text == sequential.text
    assert parallel.metadata == sequential.metadata
    assert parallel.archive == sequential.archive


def test_a_failing_page_fails_the_document_and_stops_the_rest(
    fake: FakeTesseract, monkeypatch: pytest.MonkeyPatch
) -> None:
    started: list[int] = []

    def data(image: Image.Image) -> dict[str, list[Any]]:
        started.append(image.width)
        if image.width == 101:
            raise RuntimeError("tesseract died on page 2")
        return {"text": ["x"], "conf": ["90"]}

    fake.data = data
    monkeypatch.setattr(
        engine_module,
        "convert_from_bytes",
        lambda content, **_k: [Image.new("L", (100 + n, 10)) for n in range(40)],
    )

    with pytest.raises(RuntimeError, match="page 2"):
        run(engine(page_parallelism=2), blank_pdf(40), mime="application/pdf")

    assert len(started) < 40  # pages not yet started were cancelled


def test_the_trace_context_follows_a_page_into_its_thread(fake: FakeTesseract) -> None:
    from opentelemetry import context as otel_context

    marker = otel_context.create_key("page-test")
    seen: list[object] = []
    fake.data = lambda image: (
        seen.append(otel_context.get_value(marker)) or {"text": ["a"], "conf": ["9"]}
    )

    token = otel_context.attach(otel_context.set_value(marker, "request-1"))
    try:
        run(engine(page_parallelism=2), tiff([(50, 40)] * 3), mime="image/tiff")
    finally:
        otel_context.detach(token)

    assert seen == ["request-1"] * 3


def test_dpi_normalization_scales_an_image_that_declares_its_resolution(
    fake: FakeTesseract,
) -> None:
    image = Image.new("L", (100, 50), 255)
    ImageDraw.Draw(image).rectangle([5, 5, 40, 20], fill=0)
    out = io.BytesIO()
    image.save(out, "PNG", dpi=(100, 100))

    run(engine(quality={"target_dpi": 300}), out.getvalue())

    assert fake.data_calls[0]["image"].size == (300, 150)
