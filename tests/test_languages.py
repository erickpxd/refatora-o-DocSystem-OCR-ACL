"""Language selection: what is installed is used, what is not is reported, never ignored."""

from __future__ import annotations

import os

import pytest

os.environ.setdefault("OCR_SERVICE_TOKEN", "test-ocr-token")

from ocr_service import engine as engine_module
from ocr_service.engine import OcrEngine


@pytest.fixture
def installed(monkeypatch: pytest.MonkeyPatch):
    """Sets the languages the (fake) Tesseract reports as installed."""

    def set_languages(*names: str) -> None:
        monkeypatch.setattr(engine_module.pytesseract, "get_languages", lambda: list(names))

    set_languages("por", "eng", "osd")
    return set_languages


def choose(language: str) -> tuple[str, list[str]]:
    warnings: list[str] = []
    return OcrEngine()._validate_language(language, warnings), warnings


@pytest.mark.parametrize(
    ("asked", "used"),
    [
        ("por", "por"),
        ("eng", "eng"),
        ("por+eng", "por+eng"),
        ("por,eng", "por+eng"),
        (" por + eng ", "por+eng"),
        ("eng+por", "eng+por"),
    ],
)
def test_installed_languages_are_used_as_asked_without_a_warning(
    installed, asked: str, used: str
) -> None:
    assert choose(asked) == (used, [])


def test_an_unknown_language_falls_back_to_portuguese_with_a_warning(installed) -> None:
    used, warnings = choose("klingon")

    assert used == "por"
    assert warnings == ["Idioma(s) 'klingon' não instalados; usando 'por'."]


def test_an_empty_request_falls_back_with_a_warning(installed) -> None:
    used, warnings = choose("")

    assert used == "por" and len(warnings) == 1


def test_the_fallback_is_the_first_installed_language_when_portuguese_is_missing(
    installed,
) -> None:
    installed("deu", "eng", "osd")

    used, warnings = choose("klingon")

    assert used == "deu" and "usando 'deu'" in warnings[0]


def test_a_partly_unknown_request_keeps_the_known_part_and_says_what_was_dropped(
    installed,
) -> None:
    used, warnings = choose("por+klingon+eng")

    assert used == "por+eng"
    assert warnings == ["Idioma(s) 'klingon' não instalados; usando 'por+eng'."]


def test_the_orientation_model_is_not_a_language(installed) -> None:
    """`osd` shows up in Tesseract's list but `-l osd` cannot read text."""
    assert choose("osd")[0] == "por"
    used, warnings = choose("eng+osd")
    assert used == "eng" and "osd" in warnings[0]


def test_when_the_list_of_languages_cannot_be_read_the_defaults_apply(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def broken() -> list[str]:
        raise RuntimeError("tesseract not found")

    monkeypatch.setattr(engine_module.pytesseract, "get_languages", broken)

    assert choose("eng") == ("eng", [])
    assert choose("klingon")[0] == "por"


def test_with_nothing_installed_it_asks_for_english(installed) -> None:
    installed("osd")

    used, warnings = choose("por")

    assert used == "eng" and len(warnings) == 1


def test_the_warning_reaches_the_response(monkeypatch: pytest.MonkeyPatch, installed) -> None:
    """End to end through the engine: the caller sees that its language was not used."""
    from documents import blank_png

    monkeypatch.setattr(
        engine_module.pytesseract,
        "image_to_data",
        lambda *_a, **_k: {"text": ["ola"], "conf": ["90"]},
    )

    result = OcrEngine().process(
        content=blank_png(), mime_type="image/png", language="klingon", produce_archive=False
    )

    assert result.metadata.languages == ["por"]
    assert result.warnings == ["Idioma(s) 'klingon' não instalados; usando 'por'."]
