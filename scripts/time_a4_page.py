"""Times the OCR of one A4 page at 300 dpi (45 lines) under the quality settings.

    PYTHONPATH=src python scripts/time_a4_page.py

The corpus pages are small, so this is the script behind the cost table of ADR 0005.
Needs Tesseract (run it in the Docker image, see docs/ocr-quality.md). Best of three runs;
"prepare" is the preprocessing alone, "archive" adds the searchable PDF.
"""

from __future__ import annotations

import io
import sys
import time
from collections.abc import Callable
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "scripts"))

import make_fixtures  # noqa: E402
from ocr_service.engine import OcrEngine  # noqa: E402
from ocr_service.preprocess import QualityConfig  # noqa: E402
from ocr_service.preprocess import prepare  # noqa: E402

A4 = (2480, 3508)
CONFIGS = {
    "default": QualityConfig(),
    "deskew": QualityConfig(deskew=True),
    "denoise": QualityConfig(denoise=True),
    "binarize": QualityConfig(binarize=True),
    "layout": QualityConfig(preserve_layout=True),
    "recommended": QualityConfig(target_dpi=300, deskew=True, denoise=True, preserve_layout=True),
}


def best(function: Callable[[], object], runs: int = 3) -> float:
    times = []
    for _ in range(runs):
        started = time.perf_counter()
        function()
        times.append(time.perf_counter() - started)
    return min(times)


def png(image: Image.Image, dpi: int) -> bytes:
    out = io.BytesIO()
    image.save(out, "PNG", dpi=(dpi, dpi))
    return out.getvalue()


def main() -> None:
    lines = (make_fixtures.ENG * 9)[:45]
    page = make_fixtures.page(lines, A4)
    page = page.rotate(1.2, resample=Image.Resampling.BICUBIC, fillcolor=250)
    data = png(page, 300)
    print("A4, 300 dpi, 45 lines of text (seconds, best of 3)")
    for label, quality in CONFIGS.items():
        engine = OcrEngine(quality=quality)

        def process(archive: bool, engine: OcrEngine = engine) -> object:
            return engine.process(
                content=data, mime_type="image/png", language="eng", produce_archive=archive
            )

        prepare_only = best(lambda q=quality: prepare(Image.open(io.BytesIO(data)), q))
        print(
            f"  {label:12s} ocr {best(lambda: process(False)):5.2f}  "
            f"archive {best(lambda: process(True)):5.2f}  prepare {prepare_only:5.2f}"
        )
    low = page.resize((A4[0] // 2, A4[1] // 2))
    scanned = png(low, 150)
    for label, quality in (
        ("default", QualityConfig()),
        ("dpi 300", QualityConfig(target_dpi=300)),
    ):
        engine = OcrEngine(quality=quality)
        seconds = best(
            lambda e=engine: e.process(
                content=scanned, mime_type="image/png", language="eng", produce_archive=False
            )
        )
        print(f"  150 dpi A4, {label:8s} ocr {seconds:5.2f}")


if __name__ == "__main__":
    main()
