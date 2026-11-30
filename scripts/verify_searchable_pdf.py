"""Draws a searchable PDF's text layer over its page, as evidence that they line up.

    python scripts/verify_searchable_pdf.py OUT_DIR

Needs Tesseract and Poppler (run it in the Docker image, see docs/ocr-quality.md). For a
few fixtures it builds the archive the service would return, renders it, draws the word
boxes of the text layer in red and prints how much of the page's ink they cover.
"""

from __future__ import annotations

import base64
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT / "src"), str(ROOT / "tests")]

import pdf_alignment  # noqa: E402
from ocr_service.engine import OcrEngine  # noqa: E402
from ocr_service.preprocess import QualityConfig  # noqa: E402

FIXTURES = ROOT / "tests" / "fixtures" / "ocr"
CASES = [
    ("clean-eng.png", "image/png", "eng", QualityConfig(), "clean-default"),
    ("skewed-eng.png", "image/png", "eng", QualityConfig(deskew=True), "skewed-deskew"),
    ("lowres-por.png", "image/png", "por", QualityConfig(target_dpi=300), "lowres-dpi300"),
    ("multiframe.tiff", "image/tiff", "por+eng", QualityConfig(), "multiframe-default"),
]


def main(out_dir: Path) -> None:
    out_dir.mkdir(parents=True, exist_ok=True)
    for name, mime, language, quality, label in CASES:
        result = OcrEngine(quality=quality).process(
            content=(FIXTURES / name).read_bytes(),
            mime_type=mime,
            language=language,
            produce_archive=True,
        )
        assert result.archive is not None
        pdf = base64.b64decode(result.archive.content_base64)
        (out_dir / f"{label}.pdf").write_bytes(pdf)
        for number, words in enumerate(pdf_alignment.pages_of_words(pdf), start=1):
            image = pdf_alignment.render(pdf, number)
            rows = pdf_alignment.lines(words)
            aligned = pdf_alignment.coverage(image, rows)
            shifted = pdf_alignment.coverage(image, rows, shift=(0, pdf_alignment.SHIFT_PT))
            suffix = f"-p{number}" if result.page_count > 1 else ""
            pdf_alignment.overlay(image, words).save(out_dir / f"{label}{suffix}.png")
            print(
                f"{label}{suffix}: {len(words)} words in {len(rows)} lines, ink covered "
                f"{aligned:.1%}, {shifted:.1%} when the layer is moved "
                f"{pdf_alignment.SHIFT_PT:g} pt down"
            )


if __name__ == "__main__":
    main(Path(sys.argv[1]))
