"""Preprocessing steps and their configuration (Pillow only, no Tesseract needed)."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("OCR_SERVICE_TOKEN", "test-ocr-token")

from PIL import Image
from PIL import ImageDraw

from ocr_service import preprocess
from ocr_service.config import quality_from_env
from ocr_service.preprocess import QualityConfig
from ocr_service.preprocess import prepare


def text_lines(width: int = 700, height: int = 500, mode: str = "L") -> Image.Image:
    """White page with rows of dark 'words', like a paragraph seen from far away."""
    image = Image.new("L", (width, height), 255)
    draw = ImageDraw.Draw(image)
    for row in range(10):
        top = 40 + row * 40
        x = 40
        while x < width - 80:
            word = 20 + (x * 7 + row * 13) % 50
            draw.rectangle([x, top, x + word, top + 14], fill=20)
            x += word + 14
    return image.convert(mode)


# -- defaults are the old behaviour ---------------------------------------------------------


def test_the_default_configuration_changes_nothing() -> None:
    config = QualityConfig()

    assert (config.render_dpi, config.target_dpi) == (200, 0)
    assert not (config.grayscale or config.denoise or config.binarize or config.deskew)
    assert not config.preserve_layout
    assert config.psm is None and config.tesseract_config == ""
    assert not config.preprocessing


def test_prepare_with_the_defaults_hands_back_the_very_same_image() -> None:
    image = text_lines()

    prepared = prepare(image, QualityConfig())

    assert prepared.ocr is image and prepared.display is image
    assert prepared.steps == () and prepared.skew_degrees is None


# -- resolution -------------------------------------------------------------------------------


def test_a_declared_resolution_is_scaled_to_the_target() -> None:
    image = Image.new("L", (100, 50), 255)
    image.info["dpi"] = (100, 100)

    scaled = preprocess.scale_to_dpi(image, 300)

    assert scaled.size == (300, 150)
    assert scaled.info["dpi"] == (300, 300)


def test_an_image_close_to_the_target_or_without_a_declared_resolution_is_left_alone() -> None:
    declared = Image.new("L", (100, 50), 255)
    declared.info["dpi"] = (300, 300)
    undeclared = Image.new("L", (100, 50), 255)

    assert preprocess.scale_to_dpi(declared, 300) is declared
    assert preprocess.scale_to_dpi(undeclared, 300) is undeclared


def test_scaling_stops_at_the_pixel_cap(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(preprocess, "MAX_SCALED_PIXELS", 1000)
    image = Image.new("L", (100, 50), 255)
    image.info["dpi"] = (100, 100)

    assert preprocess.scale_to_dpi(image, 300) is image


def test_prepare_reports_the_dpi_step_and_keeps_colour() -> None:
    image = Image.new("RGB", (100, 50), (200, 30, 30))
    image.info["dpi"] = (150, 150)

    prepared = prepare(image, QualityConfig(target_dpi=300))

    assert prepared.steps == ("dpi",)
    assert prepared.display.size == (200, 100) and prepared.display.mode == "RGB"
    assert prepared.ocr is prepared.display


# -- binarize, grayscale, denoise -------------------------------------------------------------


def test_otsu_separates_ink_from_paper() -> None:
    image = Image.new("L", (100, 100), 230)
    ImageDraw.Draw(image).rectangle([10, 10, 60, 60], fill=40)

    assert 40 <= preprocess.otsu_threshold(image) < 230


def test_binarize_leaves_only_black_and_white() -> None:
    image = Image.new("L", (64, 64))
    image.putdata([(x * 4) % 256 for x in range(64 * 64)])

    assert set(preprocess.binarize(image).getdata()) <= {0, 255}


def test_binarize_and_grayscale_change_what_tesseract_reads_not_the_archive_image() -> None:
    image = Image.new("RGB", (80, 40), (250, 240, 200))
    ImageDraw.Draw(image).rectangle([10, 10, 50, 20], fill=(30, 30, 90))

    prepared = prepare(image, QualityConfig(binarize=True))

    assert prepared.display is image  # colours kept for the searchable PDF
    assert prepared.ocr.mode == "L" and set(prepared.ocr.getdata()) <= {0, 255}
    assert prepared.steps == ("grayscale", "binarize")


def test_denoise_removes_isolated_specks() -> None:
    image = Image.new("L", (40, 40), 255)
    image.putpixel((20, 20), 0)

    prepared = prepare(image, QualityConfig(denoise=True))

    assert prepared.ocr.getpixel((20, 20)) == 255
    assert prepared.steps == ("grayscale", "denoise")


@pytest.mark.parametrize("mode", ["RGBA", "P", "1", "CMYK", "LA", "I;16"])
def test_every_mode_ends_up_as_gray_or_rgb(mode: str) -> None:
    image = Image.new(mode, (20, 20))

    assert preprocess.normalize_mode(image).mode in {"L", "RGB"}


def test_transparent_pixels_become_white_not_black() -> None:
    image = Image.new("RGBA", (4, 4), (0, 0, 0, 0))

    assert preprocess.normalize_mode(image).getpixel((1, 1)) == (255, 255, 255)


# -- deskew -----------------------------------------------------------------------------------


@pytest.mark.parametrize("tilt", [-4.0, -1.5, 0.6, 2.0, 3.0, 6.0])
def test_the_skew_is_estimated_within_a_third_of_a_degree(tilt: float) -> None:
    tilted = text_lines().rotate(tilt, resample=Image.Resampling.BICUBIC, fillcolor=255)

    assert preprocess.estimate_skew(tilted) == pytest.approx(-tilt, abs=0.35)


def test_a_straight_page_and_a_blank_page_have_no_skew() -> None:
    assert preprocess.estimate_skew(text_lines()) == 0.0
    assert preprocess.estimate_skew(Image.new("L", (300, 300), 255)) == 0.0


def test_deskew_levels_the_page_and_grows_the_canvas() -> None:
    tilted = text_lines().rotate(3.0, resample=Image.Resampling.BICUBIC, fillcolor=255)

    prepared = prepare(tilted, QualityConfig(deskew=True))

    assert prepared.steps == ("deskew",)
    assert prepared.skew_degrees == pytest.approx(-3.0, abs=0.35)
    assert prepared.display.width > tilted.width and prepared.ocr is prepared.display
    assert abs(preprocess.estimate_skew(prepared.display)) <= 0.35


def test_deskew_on_a_straight_page_returns_the_same_image() -> None:
    image = text_lines()

    prepared = prepare(image, QualityConfig(deskew=True))

    assert prepared.display is image and prepared.steps == () and prepared.skew_degrees == 0.0


def test_rotating_a_colour_page_fills_with_white() -> None:
    page = Image.new("RGB", (100, 100), (255, 255, 255))

    assert preprocess.rotate(page, 20).getpixel((0, 0)) == (255, 255, 255)


# -- configuration from the environment ------------------------------------------------------

ENV = (
    "OCR_PDF_RENDER_DPI",
    "OCR_PREPROCESS_TARGET_DPI",
    "OCR_PREPROCESS_GRAYSCALE",
    "OCR_PREPROCESS_DENOISE",
    "OCR_PREPROCESS_BINARIZE",
    "OCR_PREPROCESS_DESKEW",
    "OCR_TEXT_LAYOUT",
    "OCR_TESSERACT_PSM",
)


@pytest.fixture
def env(monkeypatch: pytest.MonkeyPatch) -> pytest.MonkeyPatch:
    for name in ENV:
        monkeypatch.delenv(name, raising=False)
    return monkeypatch


def test_an_unset_environment_is_the_old_behaviour(env: pytest.MonkeyPatch) -> None:
    assert quality_from_env() == QualityConfig()


def test_every_flag_is_read(env: pytest.MonkeyPatch) -> None:
    for name, value in {
        "OCR_PDF_RENDER_DPI": "300",
        "OCR_PREPROCESS_TARGET_DPI": "300",
        "OCR_PREPROCESS_GRAYSCALE": "true",
        "OCR_PREPROCESS_DENOISE": "1",
        "OCR_PREPROCESS_BINARIZE": "yes",
        "OCR_PREPROCESS_DESKEW": "on",
        "OCR_TEXT_LAYOUT": "true",
        "OCR_TESSERACT_PSM": "6",
    }.items():
        env.setenv(name, value)

    assert quality_from_env() == QualityConfig(
        render_dpi=300,
        target_dpi=300,
        grayscale=True,
        denoise=True,
        binarize=True,
        deskew=True,
        preserve_layout=True,
        psm=6,
    )
    assert quality_from_env().tesseract_config == "--psm 6"


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("OCR_PDF_RENDER_DPI", "50"),
        ("OCR_PDF_RENDER_DPI", "0"),
        ("OCR_PREPROCESS_TARGET_DPI", "1200"),
        ("OCR_PREPROCESS_DESKEW", "maybe"),
        ("OCR_TESSERACT_PSM", "2"),
        ("OCR_TESSERACT_PSM", "99"),
    ],
)
def test_invalid_values_stop_the_service_at_startup(
    env: pytest.MonkeyPatch, name: str, value: str
) -> None:
    env.setenv(name, value)

    with pytest.raises(ValueError, match=name):
        quality_from_env()
